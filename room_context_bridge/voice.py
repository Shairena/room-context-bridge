"""Local Russian dictation. Input is mono 16 kHz signed 16-bit PCM, not a file."""
import asyncio
import json
import os
import subprocess
import sys
import time
from functools import cache
from importlib.util import find_spec
from pathlib import Path

MAX_BYTES = 60 * 16000 * 2


def model_dir(size):
    return Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge" / ("whisper-" + size)


def installed(size):
    return all(
        (model_dir(size) / name).is_file()
        for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
    )


def available():
    return bool(find_spec("faster_whisper")) and (installed("medium") or installed("small"))


@cache
def recognizer(gpu):
    from faster_whisper import WhisperModel

    return WhisperModel(str(model_dir("medium" if gpu else "small")),
                        device="cuda" if gpu else "cpu", compute_type="int8_float16" if gpu else "int8",
                        cpu_threads=4, local_files_only=True)


def transcribe(data, gpu=False):
    import numpy as np

    if not 6400 <= len(data) <= MAX_BYTES or len(data) % 2:
        raise ValueError
    audio = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
    segments, _ = recognizer(gpu).transcribe(
        audio, language="ru", beam_size=3, condition_on_previous_text=False,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def gpu_worker():
    # Keep CUDA libraries and native failures out of the web server process.
    dll_dir = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/lib/ollama/cuda_v12"
    if os.name == "nt" and (dll_dir / "cublas64_12.dll").is_file():
        os.environ["PATH"] = str(dll_dir) + os.pathsep + os.environ.get("PATH", "")
        dll_handle = os.add_dll_directory(str(dll_dir))
    import ctranslate2
    if "int8_float16" not in ctranslate2.get_supported_compute_types("cuda"):
        return
    while header := sys.stdin.buffer.read(4):
        size = int.from_bytes(header, "little")
        if len(header) != 4 or not 6400 <= size <= MAX_BYTES or size % 2:
            return
        data = sys.stdin.buffer.read(size)
        if len(data) != size:
            return
        print(json.dumps(transcribe(data, gpu=True)), flush=True)
        del data


class Dictation:
    """One warm GPU worker per launcher. Companion serializes dictation requests."""

    def __init__(self):
        self.worker = None
        self.retry_after = 0
        self.idle_seconds = 300
        self.timer = None

    def cancel_timer(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None

    def expire(self,proc):
        self.timer = None
        if proc is self.worker and proc.returncode is None:
            self.worker = None
            proc.stdin.close()
            asyncio.create_task(proc.wait())

    async def close(self):
        self.cancel_timer()
        proc, self.worker = self.worker, None
        if proc is not None:
            proc.stdin.close()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()

    async def _medium(self, data):
        if self.worker is None or self.worker.returncode is not None:
            self.worker = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        proc = self.worker
        proc.stdin.write(len(data).to_bytes(4, "little") + data)
        await proc.stdin.drain()
        text = json.loads(await proc.stdout.readline())
        if not isinstance(text, str):
            raise ValueError
        return text

    async def recognize(self, data):
        if not 6400 <= len(data) <= MAX_BYTES or len(data) % 2:
            raise ValueError
        if installed("medium") and time.monotonic() >= self.retry_after:
            try:
                async with asyncio.timeout(50):
                    self.cancel_timer()
                    text = await self._medium(data)
                    self.timer = asyncio.get_running_loop().call_later(self.idle_seconds,self.expire,self.worker)
                    return {"text":text,"engine":"medium_gpu"}
            except asyncio.CancelledError:
                await self.close()
                raise
            except (OSError, ValueError, RuntimeError):
                await self.close()
                if installed("small"):
                    self.retry_after = time.monotonic() + 60
        if not installed("small"):
            raise RuntimeError("no_local_recognizer")
        return {"text": await asyncio.to_thread(transcribe, data), "engine": "small_cpu"}


if __name__ == "__main__":
    gpu_worker()
