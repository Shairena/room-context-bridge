"""Request a local vision credential or approval from the operator."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from .local_vision import _endpoint, validate_api_key


def _confirm_http(base_url: str, model: str, root) -> bool:
    from tkinter import messagebox

    host = ipaddress.ip_address(urlsplit(base_url).hostname)
    if host.is_loopback:
        return True
    return messagebox.askyesno(
        "Room Context Bridge",
        f"Сервер: {base_url}\nМодель: {model}\n\n"
        "Ключ будет отправляться без шифрования по HTTP в локальной сети.\n"
        "Разрешить это только для текущего запуска?", parent=root)


def confirm_saved_key_use(base_url: str, model: str) -> bool:
    _endpoint(base_url, model)
    if ipaddress.ip_address(urlsplit(base_url).hostname).is_loopback:
        return True
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return _confirm_http(base_url, model, root)
    finally:
        root.destroy()


def prompt_session_key(base_url: str, model: str, *, save: bool = False, confirm_http: bool = True) -> str | None:
    _endpoint(base_url, model)
    if type(save) is not bool or type(confirm_http) is not bool:
        raise ValueError("invalid_vision_key_option")
    import tkinter as tk
    from tkinter import simpledialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if confirm_http and not _confirm_http(base_url, model, root):
            return None
        storage = ("Ключ будет сохранён в диспетчере учётных данных Windows для этого адреса и модели."
                   if save else "Ключ не сохраняется в файлах программы.")
        if save and not confirm_http:
            storage += "\nПри сохранении сетевой запрос не отправляется."
        key = simpledialog.askstring(
            "Room Context Bridge: API-ключ",
            f"Сервер: {base_url}\nМодель: {model}\n\n"
            f"Введите API-ключ.\n{storage}",
            show="*", parent=root)
    finally:
        root.destroy()
    if key is not None:
        validate_api_key(key)
    return key
