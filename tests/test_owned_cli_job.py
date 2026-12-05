import ctypes
import os
import queue
import subprocess
import sys
import threading
import unittest
from ctypes import wintypes
from pathlib import Path


@unittest.skipUnless(os.name == "nt", "Windows job objects only")
class OwnedCliJobTests(unittest.TestCase):
    def test_explicit_stdin_forwarding_to_synthetic_child(self):
        wrapper = Path(__file__).with_name("owned_cli_job.py")
        code = "import sys; data=sys.stdin.buffer.read(); print(len(data))"
        result = subprocess.run([sys.executable, "-B", str(wrapper), "--forward-stdin",
                                 sys.executable, "-B", "-c", code], input=b"synthetic-only", capture_output=True,
                                timeout=15, creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, b"14"))

    def test_killing_wrapper_stops_its_own_child(self):
        wrapper = Path(__file__).with_name("owned_cli_job.py")
        child_code = "import os,time; print(os.getpid(),flush=True); time.sleep(60)"
        process = subprocess.Popen([sys.executable, "-B", str(wrapper), sys.executable, "-B", "-c", child_code],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = None
        try:
            pid = int(lines.get(timeout=15).strip())
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            self.assertTrue(handle, "could not open the synthetic child")
            process.kill()
            process.wait(timeout=10)
            self.assertEqual(kernel.WaitForSingleObject(handle, 10000), 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if handle:
                kernel.CloseHandle(handle)
            if process.stdout:
                process.stdout.close()

    def test_exited_child_with_live_descendant_fails_closed(self):
        wrapper = Path(__file__).with_name("owned_cli_job.py")
        child_code = (
            "import subprocess,sys; p=subprocess.Popen([sys.executable,'-B','-c','import time;time.sleep(60)'],"
            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,"
            "creationflags=subprocess.CREATE_NO_WINDOW);print(p.pid,flush=True)"
        )
        process = subprocess.Popen([sys.executable, "-B", str(wrapper), sys.executable, "-B", "-c", child_code],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = None
        try:
            pid = int(lines.get(timeout=15).strip())
            handle = kernel.OpenProcess(0x00100000, False, pid)
            self.assertTrue(handle, "could not open the synthetic descendant")
            self.assertEqual(process.wait(timeout=15), 4)
            self.assertEqual(kernel.WaitForSingleObject(handle, 10000), 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if handle:
                kernel.CloseHandle(handle)
            if process.stdout:
                process.stdout.close()


if __name__ == "__main__":
    unittest.main()
