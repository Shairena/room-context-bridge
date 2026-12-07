"""Request a non-persistent local vision credential from the operator."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from .local_vision import _endpoint, validate_api_key


def prompt_session_key(base_url: str, model: str) -> str | None:
    _endpoint(base_url, model)
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        host = ipaddress.ip_address(urlsplit(base_url).hostname)
        if not host.is_loopback and not messagebox.askyesno(
                "Room Context Bridge",
                f"Сервер: {base_url}\nМодель: {model}\n\n"
                "Ключ будет отправляться без шифрования по HTTP в локальной сети.\n"
                "Разрешить это только для текущего запуска?", parent=root):
            return None
        key = simpledialog.askstring(
            "Room Context Bridge: API-ключ",
            f"Сервер: {base_url}\nМодель: {model}\n\n"
            "Введите API-ключ для текущего запуска.\nКлюч не сохраняется в файлах программы.",
            show="*", parent=root)
    finally:
        root.destroy()
    if key is not None:
        validate_api_key(key)
    return key
