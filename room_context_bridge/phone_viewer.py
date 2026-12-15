"""Operator-started IP Webcam snapshots and local Ollama descriptions."""

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import ssl
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from .home_assistant import MAX_IMAGE_BYTES
from .local_vision import PREVIOUS_ROOM_PROMPT, ROOM_PROMPT, describe_jpeg
from .phone_image import prepare_phone_image
from .video_archive import VideoFrameArchive
from .vision_key_store import require_store

SIZES = (512, 768, 1024, 1536, 2048)
MODELS = ("qwen3.5:2b", "qwen3.5:4b")
HISTORY_LIMIT = 10 * 1024 * 1024


async def captions(data, jpeg, size, degrees, detailed, compare, selected, prompt=None, focus=""):
    from PIL import Image

    seen = set()
    pairs = ((selected, n) for n in SIZES) if compare == "sizes" else (
        (model, size) for model in (MODELS if compare == "models" else (selected,)))
    for model, limit in pairs:
        sample = jpeg if limit == size else prepare_phone_image(
            data, "image/jpeg", max_dimension=limit, include_edges=False, rotation=degrees)[1]
        with Image.open(BytesIO(sample)) as image:
            dimensions = image.size
        if (model, dimensions) in seen:
            continue
        seen.add((model, dimensions))
        start = time.perf_counter()
        error = None
        try:
            text = await describe_jpeg("http://127.0.0.1:11434/v1", model, sample,
                                       no_think=True, room_detail=detailed, phone=True, prompt=prompt,focus=focus)
        except ValueError as exc:
            if str(exc) == "local_vision_response_incomplete":
                error = "Модель не завершила ответ"
            elif not compare or str(exc) == "local_vision_unreachable":
                raise
            else:
                error = "Нет описания"
            text = None
        elapsed = time.perf_counter() - start
        yield model, dimensions, elapsed, text, error


def _phone_password(host, user, fingerprint, *, write=None, forget=False):
    target = "RoomContextBridge/Phone/" + hashlib.sha256(
        json.dumps([host, user, fingerprint]).encode("ascii")).hexdigest()
    store = require_store()
    if forget:
        try:
            store.CredDelete(target, store.CRED_TYPE_GENERIC, 0)
        except Exception as exc:
            if getattr(exc, "winerror", None) != 1168:  # ERROR_NOT_FOUND
                raise
    elif write is not None:
        store.CredWrite({"Type": store.CRED_TYPE_GENERIC, "TargetName": target,
                         "UserName": "RoomContextBridge", "CredentialBlob": write,
                         "Persist": store.CRED_PERSIST_LOCAL_MACHINE}, 0)
    else:
        return store.CredRead(target, store.CRED_TYPE_GENERIC, 0)["CredentialBlob"].decode("utf-16-le")


def phone_url(value):
    value = value.strip().rstrip("/")
    if "://" not in value:
        value = "http://" + value
    url = urlsplit(value)
    address = ipaddress.IPv4Address(url.hostname or "")
    if not any(address in ipaddress.ip_network(net) for net in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")):
        raise ValueError
    if url.scheme not in ("http", "https") or not url.port or value != f"{url.scheme}://{address}:{url.port}":
        raise ValueError
    return value + ("/video/snapshot" if url.scheme == "https" else "/shot.jpg")


async def phone_certificate(host):
    # TLS handshake only. No HTTP request, password or image before approval.
    url = urlsplit(phone_url(host))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    async with asyncio.timeout(8):
        _, writer = await asyncio.open_connection(url.hostname, url.port, ssl=context)
        try:
            return writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        finally:
            writer.close()


def phone_tls(certificate):
    if not certificate:
        raise ValueError("certificate_required")
    verify = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    verify.check_hostname = False
    verify.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    verify.load_verify_locations(cadata=certificate)
    return verify


async def snapshot(address, username, password, certificate=None):
    url = phone_url(address)
    verify = phone_tls(certificate) if url.startswith("https://") else True
    auth = httpx2.BasicAuth(username, password) if username else None
    async with asyncio.timeout(12), httpx2.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=6, auth=auth, verify=verify
    ) as client:
        async with client.stream("GET", url, headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"}) as response:
            if response.status_code in (401, 403):
                raise PermissionError
            if (response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity"
                    or response.headers.get("content-type", "").split(";")[0].strip().lower() != "image/jpeg"):
                raise ValueError
            data = bytearray()
            async for chunk in response.aiter_raw(chunk_size=65536):
                if len(data) + len(chunk) > MAX_IMAGE_BYTES:
                    raise ValueError
                data.extend(chunk)
            return bytes(data)


class PhoneArchive(VideoFrameArchive):
    """Mirror only the phone archive; never prune unknown or edited files."""

    def sync_files(self, *, append_id=None, note=None):
        photos, texts = (self.path.parent / name for name in ("Снимки", "Описания"))
        for folder in (photos, texts):
            folder.mkdir(exist_ok=True)
            if folder.is_symlink() or folder.is_junction():
                raise ValueError("invalid_export_folder")

        def digest(path):
            if path.is_symlink() or not path.is_file():
                return None
            with path.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()

        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS phone_files (frame_id TEXT PRIMARY KEY, "
                       "stem TEXT UNIQUE, ext TEXT, image_hash TEXT, text_hash TEXT, caption TEXT)")
            entries = {item["frame_id"]: item for item in self.catalog()}
            for key, stem, ext, image_hash, text_hash, caption in db.execute("SELECT * FROM phone_files").fetchall():
                if not re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:\.\d{6})?", stem) or ext not in (".jpg", ".png"):
                    raise ValueError("invalid_export_name")
                photo, txt = photos / (stem + ext), texts / (stem + ".txt")
                item = entries.pop(key, None)
                if item is None:
                    for path, expected in ((photo, image_hash), (txt, text_hash)):
                        if expected and digest(path) == expected:
                            path.unlink()
                    db.execute("DELETE FROM phone_files WHERE frame_id=?", (key,))
                    continue
                extra = note if key == append_id else None
                if caption != item["description"] or extra:
                    if digest(txt) != text_hash:
                        raise ValueError("description_file_changed")
                    content = (item["description"] or "") if caption != item["description"] else txt.read_text(encoding="utf-8")
                    if extra:
                        content = content.rstrip() + "\n\n" + extra
                    temp = txt.with_suffix(".tmp")
                    with temp.open("x", encoding="utf-8") as file:
                        file.write(content.strip() + "\n")
                    temp.replace(txt)
                    db.execute("UPDATE phone_files SET text_hash=?, caption=? WHERE frame_id=?",
                               (digest(txt), item["description"], key))
            for key, item in reversed(entries.items()):
                frame = self.get(key)
                received = datetime.fromisoformat(frame.received_at).astimezone()
                stem = received.strftime("%Y-%m-%d_%H-%M-%S")
                ext = ".jpg" if frame.original_mime == "image/jpeg" else ".png"
                if (photos / (stem + ext)).exists() or (texts / (stem + ".txt")).exists():
                    stem += received.strftime(".%f")
                photo, txt = photos / (stem + ext), texts / (stem + ".txt")
                with photo.open("xb") as file:
                    file.write(frame.original_bytes)
                content = frame.description or "Описание пока не получено."
                if key == append_id and note:
                    content += "\n\n" + note
                with txt.open("x", encoding="utf-8") as file:
                    file.write(content + "\n")
                db.execute("INSERT INTO phone_files VALUES(?,?,?,?,?,?)",
                           (key, stem, ext, digest(photo), digest(txt), frame.description))

    def add_received_with_preview(self, *args, **kwargs):
        result = super().add_received_with_preview(*args, **kwargs)
        self.sync_files()
        return result

    def set_description(self, *args, **kwargs):
        updated = super().set_description(*args, **kwargs)
        if updated:
            self.sync_files()
        return updated


def phone_archive(folder):
    path = folder / "phone_frames.sqlite3"
    return PhoneArchive(path) if path.exists() else PhoneArchive.create(path, frame_limit=4)


def agent_target(config):
    host = config["address"]
    if (not host.startswith("https://") or not phone_url(host).endswith("/video/snapshot")
            or not config.get("login") or config.get("has_password") is not True
            or config.get("remember") is not True or len(config["fingerprint"]) != 64):
        raise ValueError
    return hashlib.sha256(json.dumps([host, config["login"], config["fingerprint"]]).encode()).hexdigest()


def room_prompt(config):
    prompt = config.get("prompt") or ROOM_PROMPT
    return ROOM_PROMPT if prompt == PREVIOUS_ROOM_PROMPT else prompt


def agent_settings():
    folder = Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge"
    permission = folder / "phone-agents.enabled"
    if not permission.is_file():
        return None
    config = json.loads((folder / "phone.json").read_text(encoding="utf-8"))
    if permission.read_text(encoding="ascii") != agent_target(config):
        return None
    return config


def thumbnails_enabled(config):
    path = Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge" / "phone-thumbnails.enabled"
    return path.is_file() and path.read_text(encoding="ascii") == agent_target(config)


def retained_thumbnail(config, frame_id):
    if not re.fullmatch("[0-9a-f]{32}", frame_id) or not thumbnails_enabled(config):
        raise ValueError
    archive = PhoneArchive(Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge" / "phone_frames.sqlite3")
    with archive._connection(read_only=True) as db:
        row = db.execute("SELECT target,rotation FROM agent_frames WHERE frame_id=?", (frame_id,)).fetchone()
    if not row or row[0] != agent_target(config):
        raise ValueError
    frame = archive.get(frame_id)
    if frame is None or not frame.description:
        raise ValueError
    jpeg = prepare_phone_image(frame.original_bytes, frame.original_mime, max_dimension=512,
                               include_edges=False, rotation=row[1])[1]
    if archive.get(frame_id) != frame:
        raise ValueError
    return jpeg


async def fetch_agent_frame(config):
    host = config["address"]
    cert = await phone_certificate(host)
    if hashlib.sha256(cert).hexdigest() != config["fingerprint"] or agent_settings() != config:
        raise ValueError
    password = _phone_password(host, config["login"], config["fingerprint"])
    data = await snapshot(host, config["login"], password, cert)
    if agent_settings() != config:
        raise ValueError
    return data


async def agent_capture(config, size, question, *, thumbnail=False):
    data = await fetch_agent_frame(config)
    archive = phone_archive(Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge")
    frame_id, jpeg = archive.add_received_with_preview(data, "image/jpeg", max_dimension=size,
                                                       rotation=int(config.get("rotation", "0°")[:-1]))
    frame = archive.get(frame_id)
    if frame is None:
        raise ValueError
    received = frame.received_at
    prompt = room_prompt(config)
    if question:
        prompt += "\nВопрос к кадру: " + question
    model = config.get("preferred_model", "qwen3.5:4b")
    if model not in MODELS or agent_settings() != config:
        raise ValueError
    text = await describe_jpeg("http://127.0.0.1:11434/v1", model, jpeg, no_think=True,
                               room_detail=True, phone=True, prompt=prompt)
    if agent_settings() != config:
        raise ValueError
    if not archive.set_description(frame_id, text, expected_frame=frame):
        raise ValueError
    with archive._connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS agent_frames(frame_id TEXT PRIMARY KEY, target TEXT, rotation INTEGER)")
        db.execute("CREATE TRIGGER IF NOT EXISTS agent_frame_cleanup AFTER DELETE ON frames BEGIN "
                   "DELETE FROM agent_frames WHERE frame_id=OLD.frame_id; END")
        if not db.execute("INSERT INTO agent_frames SELECT frame_id,?,? FROM frames WHERE frame_id=?",
                          (agent_target(config), int(config.get("rotation","0°")[:-1]), frame_id)).rowcount:
            raise ValueError
    result = {"available": True, "received_at": received, "capture_time": None, "model": model,
              "max_dimension": size, "frame_id": frame_id, "description": text,
              "description_trust": "untrusted_model_output"}
    if thumbnail:
        result["_thumbnail"] = prepare_phone_image(data, "image/jpeg", max_dimension=512,
            include_edges=False, rotation=int(config.get("rotation", "0°")[:-1]))[1]
    return result


def build_viewer(root, parent, loop, *, coordinator=None):
    import tkinter as tk
    from tkinter import messagebox, ttk
    from tkinter.scrolledtext import ScrolledText
    from PIL import Image, ImageTk

    panel = ttk.Frame(parent, padding=16)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(1, weight=1)
    panel.rowconfigure(8, weight=1)
    folder = Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge"
    settings = folder / "phone.json"
    permission = folder / "phone-agents.enabled"
    thumbnail_permission = folder / "phone-thumbnails.enabled"
    thumbnails = tk.BooleanVar(value=thumbnail_permission.exists())
    from . import hearing, phone_audio, phone_chat
    microphone = tk.BooleanVar(value=False)
    automatic = tk.BooleanVar(value=False)
    audio_status = tk.StringVar(value="Автослух выключен")
    listener = None

    def stop_listener():
        if listener and not listener.done():
            listener.cancel()
        automatic.set(False)

    def revoke_audio():
        stop_listener()
        phone_audio.permission_path().unlink(missing_ok=True)
        microphone.set(False)

    def revoke_thumbnails():
        thumbnail_permission.unlink(missing_ok=True)
        thumbnails.set(False)
    database = folder / "phone_frames.sqlite3"
    history = folder / "phone_descriptions.txt"
    address, login, password = tk.StringVar(), tk.StringVar(), tk.StringVar()
    interval = tk.StringVar(value="30")
    analyze, save = tk.BooleanVar(value=False), tk.BooleanVar(value=True)
    saved = {}
    try:
        saved = json.loads(settings.read_text(encoding="utf-8"))
        if "address" in saved:
            phone_url(saved["address"])
            address.set(saved["address"])
            login.set(saved.get("login", ""))
            interval.set(str(int(saved["interval"])))
        elif not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        saved = {}
    address.set(os.environ.get("ROOM_PHONE_ADDRESS", address.get()))
    login.set(os.environ.get("ROOM_PHONE_LOGIN", login.get()))
    remember = tk.BooleanVar(value=saved.get("remember", True) is True)
    log_text = tk.BooleanVar(value=saved.get("log_text", True) is True)
    save.set(saved.get("save_frames", True) is True)
    angles = ("0°", "90°", "180°", "270°")
    rotation = tk.StringVar(value=saved.get("rotation") if saved.get("rotation") in angles else angles[0])
    detailed = tk.BooleanVar(value=saved.get("detailed", True) is True)
    resolution = tk.StringVar(value=str(saved.get("default_size") if saved.get("default_size") in SIZES else 1536))
    preferred = saved.get("preferred_model")
    selected = tk.StringVar(value=preferred if preferred in MODELS else "qwen3.5:4b")

    def toggle_remember():
        try:
            if not remember.get() and saved.get("has_password"):
                permission.unlink(missing_ok=True)
                revoke_audio()
                revoke_thumbnails()
                agents.set(False)
                _phone_password(saved["address"], saved["login"], saved.get("fingerprint"), forget=True)
                saved["has_password"] = False
            saved["remember"] = remember.get()
            folder.mkdir(parents=True, exist_ok=True)
            settings.write_text(json.dumps(saved), encoding="utf-8")
            status.set("Пароль будет сохранён после получения кадра." if remember.get()
                       else "Сохранение пароля отключено.")
        except Exception:
            remember.set(True)
            status.set("Не удалось изменить сохранение пароля. Проверьте Диспетчер учётных данных Windows.")

    controls = []
    for row, (label, var) in enumerate((("IP телефона и порт", address), ("Логин", login),
                                         ("Пароль", password), ("Интервал, сек.", interval))):
        ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14))
        field = ttk.Entry(panel, textvariable=var, show="*" if var is password else "")
        field.grid(row=row, column=1, sticky="ew", pady=3)
        controls.append(field)
    def open_history():
        try:
            if history.is_file():
                os.startfile(str(history))
            else:
                status.set("Пока нет сохранённых описаний.")
        except OSError:
            status.set("Не удалось открыть журнал описаний.")

    options = ttk.Frame(panel)
    options.grid(row=4, columnspan=2, sticky="w", pady=8)
    checkbox = ttk.Checkbutton(options, text="Сохранять пароль", variable=remember, command=toggle_remember)
    checkbox.pack(side="left", padx=(0, 18))
    controls.append(checkbox)
    for label, var in (("Описание", analyze), ("Хранить 4 кадра на ПК", save)):
        box = ttk.Checkbutton(options, text=label, variable=var)
        box.pack(side="left", padx=(0, 18))
        controls.append(box)
    model_box = ttk.Combobox(options, textvariable=selected, values=MODELS, width=13, state="readonly")
    model_box.pack(side="left")
    controls.append(model_box)
    buttons = ttk.Frame(panel)
    buttons.grid(row=5, columnspan=2, sticky="w")
    modes = ttk.Frame(buttons)
    history_row = ttk.Frame(buttons)
    history_row.pack(side="top", anchor="w", pady=(0, 8))
    logging_box = ttk.Checkbutton(history_row, text="Сохранять описания в журнал", variable=log_text)
    logging_box.pack(side="left", padx=(0, 12))
    controls.append(logging_box)
    ttk.Button(history_row, text="История", command=open_history).pack(side="left")
    modes.pack(side="top", anchor="w", pady=(0, 8))
    ttk.Label(modes, text="Поворот по часовой стрелке").pack(side="left")
    angle = ttk.Combobox(modes, textvariable=rotation, values=angles, width=6, state="readonly")
    angle.pack(side="left", padx=8)
    detail_box = ttk.Checkbutton(modes, text="Подробное описание", variable=detailed)
    detail_box.pack(side="left")
    ttk.Label(modes, text="Qwen, пикс.").pack(side="left", padx=(12, 4))
    size_box = ttk.Combobox(modes, textvariable=resolution, values=SIZES, width=6, state="readonly")
    size_box.pack(side="left")
    controls.extend((angle, detail_box, size_box))

    def edit_prompt():
        dialog = tk.Toplevel(root)
        dialog.title("Промпт Qwen · подробный режим и агенты")
        dialog.transient(root)
        editor = ScrolledText(dialog, width=65, height=10, wrap="word", font="TkDefaultFont")
        editor.pack(fill="both", expand=True, padx=12, pady=12)
        editor.insert("1.0", room_prompt(saved))

        def reset():
            editor.delete("1.0", "end")
            editor.insert("1.0", ROOM_PROMPT)

        def apply():
            value = editor.get("1.0", "end-1c").strip()
            if not 1 <= len(value) <= 3000:
                messagebox.showerror("Промпт", "Нужно от 1 до 3000 символов.", parent=dialog)
                return
            updated = dict(saved, prompt=value, detailed=True, preferred_model=selected.get(),
                           default_size=int(resolution.get()), rotation=rotation.get())
            try:
                folder.mkdir(parents=True, exist_ok=True)
                settings.write_text(json.dumps(updated), encoding="utf-8")
            except OSError:
                messagebox.showerror("Промпт", "Не удалось записать настройки.", parent=dialog)
                return
            saved.update(updated)
            detailed.set(True)
            dialog.destroy()

        ttk.Button(dialog, text="Исходный текст", command=reset).pack(side="left", padx=12, pady=8)
        ttk.Button(dialog, text="Сохранить", command=apply).pack(side="right", padx=12, pady=8)
        dialog.grab_set()
        editor.focus_set()

    agents = tk.BooleanVar(value=permission.exists())

    def toggle_agents():
        try:
            if not agents.get():
                permission.unlink(missing_ok=True)
                revoke_audio()
                revoke_thumbnails()
                status.set("Новые запросы агентов запрещены")
                return
            target = agent_target(saved)
            if (address.get().strip().rstrip("/") != saved["address"] or login.get() != saved["login"]
                    or json.loads(settings.read_text(encoding="utf-8")) != saved):
                raise ValueError
            if not messagebox.askyesno("Разрешить агентам съёмку?",
                    "Все клиенты Room Context MCP смогут запрашивать снимки без подтверждения, "
                    "даже при закрытом окне. Локальная Qwen получит кадр, клиент — текст описания, "
                    "который может попасть во внешний чат. Снимки агентов и описания сохраняются на ПК. "
                    "Разрешение действует до отключения.",
                    default="no", parent=root):
                agents.set(False)
                return
            revoke_audio()
            revoke_thumbnails()
            permission.write_text(target, encoding="ascii")
            status.set("Агентам разрешены снимки с текстовым ответом")
        except Exception:
            agents.set(permission.exists())
            status.set("Проверьте доступ к настройкам и получите кадр по HTTPS с сохранением пароля.")

    agent_row = ttk.Frame(panel)
    agent_row.grid(row=9, columnspan=2, sticky="w", pady=6)
    prompt_button = ttk.Button(agent_row, text="Промпт Qwen", command=edit_prompt)
    prompt_button.pack(side="left")
    ttk.Checkbutton(agent_row, text="Разрешить снимки агентам MCP", variable=agents,
                    command=toggle_agents).pack(side="left", padx=10)
    controls.append(prompt_button)
    def toggle_thumbnails():
        try:
            if not thumbnails.get():
                revoke_thumbnails()
                status.set("Миниатюры отключены")
                return
            config = agent_settings()
            if not config or config != saved:
                thumbnails.set(False)
                status.set("Сначала разрешите снимки агентам MCP")
                return
            if not messagebox.askyesno("Передавать миниатюры?",
                    "Агенты смогут получать JPEG до 512 пикселей вместе с описанием. "
                    "Изображения могут попасть во внешний чат. Разрешить до отключения?",
                    default="no", parent=root):
                thumbnails.set(False)
                return
            thumbnail_permission.write_text(agent_target(config), encoding="ascii")
            status.set("Агентам доступны текст и миниатюра по запросу")
        except Exception:
            thumbnails.set(thumbnail_permission.exists())
            status.set("Не удалось изменить доступ к миниатюрам")

    ttk.Checkbutton(panel, text="Разрешить агентам миниатюры 512 пикс.", variable=thumbnails,
                    command=toggle_thumbnails).grid(row=11, columnspan=2, sticky="w")
    def toggle_audio():
        try:
            if not microphone.get():
                revoke_audio()
                status.set("Микрофон для агентов отключён")
                return
            config = agent_settings()
            if not config or config != saved or address.get().strip().rstrip("/") != saved["address"] or login.get()!=saved["login"]:
                raise ValueError
            if messagebox.askyesno("Микрофон телефона",
                    "Разрешить агентам MCP на 30 минут запрашивать фрагменты до 10 секунд? "
                    "Расшифровка может попасть в чат. Действует и при закрытом окне. "
                    "Аудио на ПК не сохраняется.",default="no",parent=root):
                phone_audio.grant(config)
                status.set("Микрофон доступен по запросу 30 минут")
        except Exception:
            status.set("Проверьте сохранённое подключение и разрешение на снимки")
        microphone.set(phone_audio.enabled(saved))

    def refresh_audio():
        microphone.set(phone_audio.enabled(saved))
        root.after(3000,refresh_audio)

    ttk.Checkbutton(panel,text="Микрофон MCP · 30 мин",variable=microphone,
                    command=toggle_audio).grid(row=11,column=1,sticky="e")
    refresh_audio()

    def listener_done(completed):
        nonlocal listener
        if listener is completed:
            listener = None
            automatic.set(False)
            if task is None:
                stop.configure(state="disabled")
            audio_status.set("Автослух остановлен" if completed.cancelled() or not completed.exception()
                             else "Автослух остановлен · проверьте соединение и разрешения")

    def toggle_listener():
        nonlocal listener
        if not automatic.get():
            stop_listener()
            return
        if listener:
            automatic.set(False)
            return
        try:
            config = agent_settings()
            if (not config or not phone_audio.enabled(config) or config != saved
                    or config["address"] != address.get().strip().rstrip("/") or config["login"] != login.get()):
                raise ValueError
            tid = phone_chat.wake_target()
            if coordinator is not None:
                from .coordination import binding
                if not tid or not coordinator() or coordinator()!=binding(tid):
                    raise ValueError
            if not tid or not messagebox.askyesno("Автослух · "+tid[:8],
                    "Слушать телефон с камерой фрагментами до 30 минут? Распознанная речь окружающих "
                    "будет доступна агенту через локальную очередь и может попасть во внешний чат. "
                    f"Слово «{hearing.wake_word(tid)}» может вызвать ответ. Включайте только с согласия присутствующих.",
                    default="no",parent=root):
                automatic.set(False)
                return
            binding = hearing.start(config,tid)
            audio_status.set("Включаю микрофон камеры…")
            listener = loop.create_task(hearing.listen(binding,config,audio_status.set))
            listener.add_done_callback(listener_done)
            stop.configure(state="normal")
        except Exception:
            automatic.set(False)
            audio_status.set("Нужны микрофон MCP, Whisper и ожидание в подключённом чате")

    hearing_row = ttk.Frame(panel)
    hearing_row.grid(row=13,columnspan=2,sticky="w")
    ttk.Checkbutton(hearing_row,text="Автослух",variable=automatic,command=toggle_listener).pack(side="left")
    ttk.Label(hearing_row,textvariable=audio_status,wraplength=415).pack(side="left",padx=10)
    def open_folder(name):
        try:
            path = folder / name
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except OSError:
            status.set("Папка недоступна")

    folders = ttk.Frame(panel)
    folders.grid(row=10, columnspan=2, sticky="w")
    for name in ("Снимки", "Описания"):
        ttk.Button(folders, text=name, command=lambda n=name: open_folder(n)).pack(side="left", padx=(0, 8))
    ttk.Label(folders, text="Агенты сохраняют кадры и описания на ПК").pack(side="left")
    from .vision_usage import display
    meter = tk.StringVar()
    ttk.Label(panel, textvariable=meter, justify="left").grid(row=12, columnspan=2, sticky="w")
    def update_meter():
        meter.set("Токены · последний / всего · Codex ≈ текст + фото, не счёт\n" + display())
        root.after(2000, update_meter)
    update_meter()
    preview = ttk.Label(panel, anchor="center")
    preview.grid(row=6, columnspan=2, sticky="nsew", pady=10)
    status = tk.StringVar(value="Для сохранённого пароля оставьте поле пустым." if saved.get("has_password")
                          else "Нет подключения · Android IP Camera: https://IP:порт")
    ttk.Label(panel, textvariable=status, wraplength=540).grid(row=7, columnspan=2, sticky="w")
    caption = ScrolledText(panel, wrap="word", height=7, width=64, font="TkDefaultFont",
                           state="disabled", padx=8, pady=6)
    caption.grid(row=8, columnspan=2, sticky="nsew", pady=(6, 0))

    def copy_caption(event=None):
        selected = event is not None and caption.tag_ranges("sel")
        text = caption.get("sel.first", "sel.last") if selected else caption.get("1.0", "end-1c").rstrip()
        if text:
            try:
                root.clipboard_clear()
                root.clipboard_append(text)
            except tk.TclError:
                status.set("Не удалось скопировать текст. Повторите попытку.")
        return "break"

    def shortcut(event):
        # Windows virtual keys are independent of the current keyboard layout.
        if event.keycode == 67:
            return copy_caption(event)
        if event.keycode == 65:
            caption.tag_add("sel", "1.0", "end-1c")
            return "break"

    caption.bind("<Control-KeyPress>", shortcut)
    caption.bind("<Button-1>", lambda event: caption.focus_set(), add="+")
    copy_button = ttk.Button(history_row, text="Копировать всё", command=copy_caption, state="disabled")
    copy_button.pack(side="left", padx=8)

    task = None

    def clear():
        preview.configure(image="")
        preview.image = None
        caption.configure(state="normal")
        caption.delete("1.0", "end")
        caption.configure(state="disabled")
        copy_button.configure(state="disabled")

    async def session(repeat, host, user, secret, delay, use_model, retain, compare, high=False, pinned=None):
        nonlocal saved
        from . import perception
        scene = perception.Scene()
        archive = None
        stage = "Не удалось записать настройки"
        try:
            certificate = None
            fingerprint = None
            offline = compare == "models"
            if not offline and host.startswith("https://"):
                stage = "Нет соединения с телефоном по HTTPS. Проверьте адрес и сервер."
                status.set("Проверяю сертификат телефона…")
                certificate = await phone_certificate(host)
                fingerprint = hashlib.sha256(certificate).hexdigest()
                old = saved.get("fingerprint") if saved.get("address") == host else None
                if old and old != fingerprint:
                    status.set("Сертификат изменился. Подключение отменено, пароль не передан.")
                    return
                if not old and not messagebox.askyesno("Первое подключение",
                        f"{host}\nSHA-256 сертификата:\n{fingerprint[:32]}\n{fingerprint[32:]}\n\n"
                        "Сверьте отпечаток с сертификатом телефона. Доверять этому сертификату и запомнить его?",
                        default="no", parent=root):
                    status.set("Подключение отменено")
                    return
            reuse = bool(user and not secret)
            if reuse:
                stage = "Сохранённый пароль недоступен. Введите его заново."
                if saved.get("fingerprint") != fingerprint:
                    raise ValueError
                secret = _phone_password(host, user, fingerprint)
                if not secret:
                    raise ValueError
            first = True
            degrees = int(rotation.get()[:-1])
            base_size = 2048 if high else int(resolution.get())
            warning = ""
            if retain:
                stage = "Не удалось открыть архив телефона"
                folder.mkdir(parents=True, exist_ok=True)
                archive = phone_archive(folder)
                if archive.get_limit() != 4:
                    raise ValueError
            while True:
                clear()
                bound = perception.binding(host,user,fingerprint) if repeat and not compare and fingerprint else None
                if bound and coordinator is not None and bound[:2]!=coordinator():
                    bound = None
                if pinned and (not bound or bound[:3]!=pinned):
                    status.set("Автосъёмка профиля остановлена")
                    return
                size,wait,detail,focus = base_size,delay,detailed.get(),""
                if bound:
                    from .profiles import for_frame
                    choice = for_frame(bound)
                    size = choice["pixels"] or min(size,choice["max_pixels"])
                    wait = choice["seconds"] or max(delay,choice["min_interval"])
                    if choice["detailed"] is not None:
                        detail = choice["detailed"]
                    if choice["subject"]:
                        focus = choice["subject"]
                stage = "Не удалось получить JPEG. Проверьте сервер, сертификат и разрешение снимка."
                status.set("Получаю кадр…")
                if offline:
                    stage = "Нет доступного снимка в архиве телефона."
                    original = PhoneArchive(database).latest()
                    if original is None:
                        raise ValueError
                    data = original.original_bytes
                    received = datetime.fromisoformat(original.received_at).astimezone()
                else:
                    data = await snapshot(host, user, secret, certificate)
                    received = datetime.now().astimezone()
                if archive:
                    stage = "Ошибка подготовки или записи кадра. Проверьте архив."
                    frame_id, jpeg = archive.add_received_with_preview(data, "image/jpeg", rotation=degrees,
                                                                      max_dimension=size)
                    frame = archive.get(frame_id)
                    if frame is None or frame.preview_jpeg != jpeg:
                        raise ValueError
                else:
                    _, jpeg = prepare_phone_image(data, original.original_mime if offline else "image/jpeg", include_edges=False, rotation=degrees,
                                                  max_dimension=size)
                with Image.open(BytesIO(jpeg)) as image:
                    image.thumbnail((520, 200 if compare else 340))
                    preview.image = ImageTk.PhotoImage(image)
                preview.configure(image=preview.image)
                if first and not offline and not pinned:
                    first = False
                    keep = remember.get() and bool(user)
                    if keep and not reuse:
                        try:
                            _phone_password(host, user, fingerprint, write=secret)
                        except Exception:
                            keep = False
                            warning = " · Windows не сохранила пароль"
                    stage = "Кадр получен, но настройки не записаны."
                    folder.mkdir(parents=True, exist_ok=True)
                    saved = dict(address=host, interval=delay, login=user, fingerprint=fingerprint,
                                 remember=remember.get(), has_password=keep,
                                 rotation=rotation.get(), detailed=detailed.get(), default_size=int(resolution.get()),
                                 prompt=room_prompt(saved), log_text=log_text.get(),
                                 preferred_model=selected.get(), save_frames=save.get())
                    if permission.exists() and (not keep or not fingerprint or
                                                 permission.read_text(encoding="ascii") != agent_target(saved)):
                        permission.unlink()
                        revoke_audio()
                        revoke_thumbnails()
                        agents.set(False)
                    settings.write_text(json.dumps(saved), encoding="utf-8")
                    if keep:
                        password.set("")
                info = f"Получен в {received:%H:%M:%S} · " + ("кадр в архиве" if archive else "кадр не сохранён")
                if offline:
                    info = f"Из архива · {received:%d.%m %H:%M:%S}"
                info += warning
                status.set(info)
                try:
                    scene.begin(bound,jpeg,received.timestamp(),frame_id if archive else None,use_model)
                except Exception:
                    scene.frame = None
                    info += " · Не удалось передать кадр в Центр"
                text = model = None
                if use_model:
                    stage = info + " · Нет описания. Проверьте Ollama и модель."
                    status.set(info + " · Qwen описывает кадр…")
                    logged = 0
                    async for model, (width, height), elapsed, text, error in captions(
                            data, jpeg, size, degrees, detail, compare, selected.get(), room_prompt(saved),focus):
                        result = f"{model} · {width}×{height} · {elapsed:.2f} с · {text or error}"
                        caption.configure(state="normal")
                        caption.insert("end", result + "\n\n")
                        caption.configure(state="disabled")
                        copy_button.configure(state="normal")
                        if compare and text and (archive or offline):
                            stage = info + " · Не удалось сохранить результат сравнения"
                            if offline:
                                PhoneArchive(database).sync_files(append_id=original.frame_id, note=result)
                            else:
                                archive.sync_files(append_id=frame_id, note=result)
                        if not pinned and log_text.get() and text:
                            try:
                                mode = "подробно" if detail else "кратко"
                                line = (f"\n{received.isoformat(timespec='milliseconds')} | "
                                        f"{mode} | {degrees}° | {result}\n").encode("utf-8")
                                with history.open("ab") as file:
                                    if file.tell()+len(line) > HISTORY_LIMIT:
                                        warning = " · Журнал заполнен (10 МиБ), запись отключена"
                                        info += warning
                                        log_text.set(False)
                                    else:
                                        file.write(line)
                                        logged += 1
                            except OSError:
                                warning = " · Ошибка записи журнала"
                                info += warning
                                log_text.set(False)
                    if logged:
                        info += f" · В журнале: {logged}"
                    if archive and not compare and text:
                        stage = info + " · Описание не сохранено"
                        if not archive.set_description(frame_id, text, expected_frame=frame):
                            raise ValueError
                if not repeat:
                    status.set(info)
                    return
                try:
                    scene.finish(jpeg,wait,text,model)
                except Exception:
                    info += " · Ошибка очереди наблюдений"
                status.set(info + f" · Следующий запрос через {wait} с")
                await asyncio.sleep(wait)
        except PermissionError:
            status.set("Доступ запрещён. Проверьте логин, пароль и разрешения.")
        except Exception:
            status.set(stage)
            if scene.frame:
                try:
                    scene.finish(jpeg,delay,failed=True)
                except Exception:
                    status.set(stage+" · Ошибка очереди наблюдений")
        finally:
            if scene.bound:
                try:
                    scene.stopped()
                except perception.chat.ERRORS:
                    pass

    def finished(completed):
        nonlocal task
        if task is completed:
            task = None
            for widget in controls:
                widget.configure(state="readonly" if widget in (angle, size_box, model_box) else "normal")
            stop.configure(state="normal" if listener else "disabled")

    def start(repeat, compare=False, high=False, pinned=None):
        nonlocal task
        if task is not None:
            return
        if compare == "models":
            if not messagebox.askokcancel("Сравнить по архиву?",
                    "Последний сохранённый кадр получат локальные Qwen 2B и 4B. Камера не включится. "
                    "Ответы добавятся в TXT этого снимка."
                    + (" Описания останутся в журнале." if log_text.get() else ""), parent=root):
                return
            for widget in controls:
                widget.configure(state="disabled")
            stop.configure(state="normal")
            task = loop.create_task(session(False, "", "", "", 0, True, False, compare))
            task.add_done_callback(finished)
            return
        try:
            host = urlsplit(phone_url(address.get()))._replace(path="").geturl()
            delay = int(interval.get())
            reuse = (remember.get() and saved.get("has_password") and host == saved.get("address")
                     and login.get() == saved.get("login") and not password.get())
            if not 1 <= delay <= 86400 or (not reuse and bool(login.get()) != bool(password.get())) or ":" in login.get():
                raise ValueError
        except ValueError:
            status.set("Нужны локальный IPv4:порт, интервал 1–86400 с и оба поля входа либо ни одного.")
            return
        transport = ("HTTPS · Android IP Camera" if host.startswith("https://") else
                     "HTTP без шифрования: кадры и данные входа видны в сети.")
        if pinned and (not reuse or agent_target(saved)!=pinned[0]):
            status.set("Для автозапуска нужна сохранённая камера с разрешением.")
            return
        if not pinned and not messagebox.askokcancel("Подключиться к телефону?",
                f"{host}\n{transport}\n"
                + (f"Один кадр, до {len(SIZES)} запросов к локальной Qwen: {', '.join(map(str, SIZES))} пикс.\n"
                   if compare else ("Уменьшенные кадры получит локальная Ollama.\n" if analyze.get() else ""))
                + ("Архив и файлы на диске не зашифрованы.\n" if save.get() else "")
                + ("Описания останутся в текстовом журнале на ПК.\n" if log_text.get() and (compare or analyze.get()) else "")
                + ("Использовать сохранённый пароль Windows." if reuse else
                   "Сохранить пароль в Windows после получения кадра." if remember.get() and login.get()
                   else "Пароль не сохраняется."), parent=root):
            return
        for widget in controls:
            widget.configure(state="disabled")
        stop.configure(state="normal")
        task = loop.create_task(session(repeat, host, login.get(), password.get(), delay,
                                        bool(pinned) or compare or analyze.get(),
                                        not pinned and save.get(), compare, high, pinned[1] if pinned else None))
        task.add_done_callback(finished)
        return True

    def halt():
        stop_listener()
        if task and not task.done():
            task.cancel()
        clear()
        status.set("Запросы окна остановлены · доступ агентов и сервер отключаются отдельно")

    high_button = ttk.Button(agent_row, text="Один кадр · 2048", command=lambda: start(False, high=True))
    high_button.pack(side="left")
    controls.append(high_button)
    for label, repeat in (("Один кадр", False), ("Запустить", True)):
        button = ttk.Button(buttons, text=label, command=lambda r=repeat: start(r))
        button.pack(side="left", padx=(0, 8))
        controls.append(button)
    compare_button = ttk.Button(buttons, text="Сравнить размеры", command=lambda: start(False, "sizes"))
    compare_button.pack(side="left", padx=(0, 8))
    controls.append(compare_button)
    compare_models = ttk.Button(buttons, text="2B и 4B из архива", command=lambda: start(False, "models"))
    compare_models.pack(side="left", padx=(0, 8))
    controls.append(compare_models)
    stop = ttk.Button(buttons, text="Стоп", command=halt, state="disabled")
    stop.pack(side="left")

    async def shutdown():
        halt()
        pending = [job for job in (task,listener) if job]
        if pending:
            await asyncio.wait(pending)

    def activity():
        return (task is not None,listener is not None)

    return halt,shutdown,activity,lambda target,binding:start(True,pinned=(target,binding))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--agent-status", action="store_true")
    mode.add_argument("--agent-view", action="store_true", help="request one real snapshot and local description")
    mode.add_argument("--agent-thumbnail", action="store_true", help="request one real snapshot, text and JPEG")
    mode.add_argument("--frame-thumbnail", metavar="FRAME_ID", help="read an agent frame without a new capture")
    mode.add_argument("--usage", action="store_true", help="aggregate phone vision usage")
    parser.add_argument("--question", default="")
    parser.add_argument("--size", type=int, choices=(1536, 2048), default=1536)
    args = parser.parse_args()
    if args.usage:
        from .vision_usage import summary
        print(json.dumps(summary()))
    elif args.agent_thumbnail or args.frame_thumbnail is not None:
        from .mcp_server import phone_view_with_thumbnail, get_phone_thumbnail
        parts = (get_phone_thumbnail(args.frame_thumbnail) if args.frame_thumbnail is not None
                 else asyncio.run(phone_view_with_thumbnail(args.question, args.size)))
        result = json.loads(parts[0].text)
        if len(parts) == 2:
            result["thumbnail_jpeg_base64"] = parts[1].data
        print(json.dumps(result))
    elif args.agent_status or args.agent_view:
        from .mcp_server import describe_phone_view, phone_camera_status
        result = phone_camera_status() if args.agent_status else asyncio.run(
            describe_phone_view(args.question, args.size))
        import sys
        sys.stdout.reconfigure(encoding="utf-8")
        print(result)
    else:
        parser.print_help()
