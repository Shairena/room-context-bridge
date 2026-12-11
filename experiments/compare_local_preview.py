"""Opt-in local-model comparison on a generated line chart, never a camera image."""

import argparse
import asyncio
import base64
import json
from io import BytesIO

import httpx2
from PIL import Image, ImageDraw

from room_context_bridge.phone_image import prepare_phone_image

_URL = "http://127.0.0.1:11434/api/chat"
_MODEL = "qwen3.5:2b"
_PROMPT = "Сколько отдельных вертикальных чёрных линий видно на белом фоне? Если не уверен, скажи об этом."


def _chart() -> bytes:
    image = Image.new("RGB", (2048, 1536), "white")
    draw = ImageDraw.Draw(image)
    for width, center in zip((2, 4, 8, 16, 32), (200, 500, 800, 1100, 1400)):
        left = center - width // 2
        draw.rectangle((left, 200, left + width - 1, 1336), fill="black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


async def _one(client: httpx2.AsyncClient, source: bytes, dimension: int) -> dict:
    _, jpeg = prepare_phone_image(source, "image/png", max_dimension=dimension, quality=70, include_edges=False)
    payload = {"model": _MODEL, "stream": False, "think": False,
               "messages": [{"role": "user", "content": _PROMPT,
                             "images": [base64.b64encode(jpeg).decode("ascii")]}],
               "options": {"temperature": 0, "num_predict": 64, "num_ctx": 2048}}
    async with asyncio.timeout(90):
        async with client.stream("POST", _URL, json=payload, headers={"Accept-Encoding": "identity"}) as response:
            if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("local_model_response_unavailable")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(chunk) > 65536 - len(body):
                    raise ValueError("local_model_response_too_large")
                body.extend(chunk)
    result = json.loads(body)
    message = result.get("message") if isinstance(result, dict) else None
    description = message.get("content") if isinstance(message, dict) else None
    if not isinstance(description, str) or not description.strip() or len(description) > 4096:
        raise ValueError("local_model_description_unavailable")
    row = {"max_dimension": dimension, "jpeg_bytes": len(jpeg), "description": description,
           "done": result.get("done") is True, "done_reason": result.get("done_reason")}
    for key in ("prompt_eval_count", "eval_count", "load_duration", "prompt_eval_duration", "eval_duration"):
        value = result.get(key)
        if type(value) is int and 0 <= value <= 10**12:
            row[key] = value
    return row


async def run() -> dict:
    source = _chart()
    async with httpx2.AsyncClient(timeout=90, trust_env=False, follow_redirects=False) as client:
        rows = []
        for size in (256, 512, 1024):
            try:
                rows.append(await _one(client, source, size))
            except Exception:
                rows.append({"max_dimension": size, "available": False})
    return {"fixture": "generated_five_black_lines", "model": _MODEL, "results": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="make three requests to the local model")
    if not parser.parse_args().run:
        parser.error("--run is required for local inference")
    try:
        print(json.dumps(asyncio.run(run()), ensure_ascii=True))
    except Exception:
        print('{"status":"local_model_comparison_unavailable"}')
        raise SystemExit(1)
