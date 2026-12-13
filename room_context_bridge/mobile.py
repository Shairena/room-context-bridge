"""Opt-in local companion for explicitly selected, stored Codex chats."""
import asyncio
import contextlib
import ipaddress
import os
from functools import cache
import subprocess
import secrets
import sqlite3
import shutil
import socket
import ssl
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .jsonrpc_client import JsonRpcClient
from . import phone_chat

ROOT = Path(__file__).resolve().parents[1] / "mobile"


@cache
def codex_executable():
    exe = shutil.which("codex.exe")
    if exe:
        return exe
    # Explorer doesn't inherit the Codex Desktop terminal's PATH.
    if os.name == "nt":
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            result = subprocess.run(
                [str(shell), "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; (Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8-sig",
                timeout=12, creationflags=subprocess.CREATE_NO_WINDOW, check=True)
            root = Path(result.stdout.strip())
            candidate = root / "app/resources/codex.exe"
            if root.is_absolute() and candidate.is_file():
                return str(candidate)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    raise FileNotFoundError("codex.exe")


@contextlib.asynccontextmanager
async def codex():
    proc = await asyncio.create_subprocess_exec(codex_executable(), "app-server", "--stdio",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        rpc = MobileRpc(proc.stdout, proc.stdin, max_line_bytes=32*1024*1024)
        await rpc.initialize({"name":"room_mobile","version":"0.1"})
        yield rpc
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 4)
        except TimeoutError:
            proc.kill()
            await proc.wait()


async def request(rpc, method, **params):
    response = await rpc.request(method, params)
    if "error" in response:
        raise ValueError("codex_refused")
    return response["result"]


async def choose():
    async with codex() as rpc:
        cursor, chats = None, {}
        while True:
            answer = input("Шаг 2. ID чата (UUID) или Enter для списка: ").strip()
            if not answer:
                break
            try:
                tid = str(UUID(answer))
                thread = (await request(rpc, "thread/read", threadId=tid, includeTurns=False))["thread"]
                if thread["id"] == tid:
                    return {tid: (thread.get("name") or tid, thread["cwd"])}
            except ValueError:
                pass
            print("Не удалось выбрать чат. Проверьте ID или нажмите Enter для списка.")
        while True:
            page = await request(rpc, "thread/list", limit=20, cursor=cursor, archived=False)
            for item in page["data"]:
                title = item.get("name") or item.get("preview") or "Без названия"
                chats[str(UUID(item["id"]))] = " ".join(title.split())[:72]
            for i, (tid,title) in enumerate(chats.items(), 1):
                print(f"{i:3}. [{tid[:8]}] {title}")
            cursor = page.get("nextCursor")
            answer = input("Номера чатов через пробел, + ещё, либо точный UUID: ").strip()
            if answer == "+" and cursor:
                continue
            try:
                if "-" in answer:
                    ids = [str(UUID(answer))]
                else:
                    numbers = [int(i) for i in answer.split()]
                    ids = [list(chats)[i-1] for i in numbers] if all(1 <= i <= len(chats) for i in numbers) else []
            except ValueError:
                ids = []
            if not 1 <= len(ids) <= 10:
                print("Укажите от 1 до 10 номеров из списка или один UUID.")
                continue
            selected = {}
            for tid in ids:
                thread = (await request(rpc,"thread/read",threadId=tid,includeTurns=False))["thread"]
                if thread["id"] != tid:
                    raise ValueError
                selected[tid] = (chats.get(tid) or thread.get("name") or tid, thread["cwd"])
            return selected


def certificate(address):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Room Context")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=2))
            .not_valid_after(now+timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), False)
            .sign(key, hashes.SHA256()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"pair.pem"
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
        ctx.load_cert_chain(path)
    return ctx, cert.fingerprint(hashes.SHA256()).hex()


def messages(turns):
    result = []
    for turn in reversed(turns):
        for item in turn.get("items", []):
            if item.get("type") == "userMessage":
                text = "\n".join(c["text"] for c in item["content"] if c.get("type")=="text")
                role = "user"
            elif item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                text, role = item.get("text",""), "agent"
            else:
                continue
            if text and not text.lstrip().startswith(("<codex_", "<environment_context", "# AGENTS.md")):
                result.append({"role":role, "text":text[:16000] + ("…" if len(text)>16000 else "")})
    return result[-30:]


def failure_kind(block):
    markers = {b"not inside a trusted directory": "directory",
               b"unexpected argument": "arguments",
               b"failed to read stdin": "stdin",
               b"context window": "context",
               b"failed to resume": "resume",
               b"stream disconnected": "connection",
               b"usage limit": "limit",
               b"no rollout": "resume", b"no session": "resume",
               b"thread not found": "resume", b"not logged in": "login",
               b"unauthorized": "login", b"authentication": "login",
               b"login required": "login", b"permission denied": "access",
               b"access is denied": "access", b"os error 5)": "access",
               b"sandbox": "sandbox", b"config.toml": "config",
               b"loading config": "config", b"not supported": "unsupported",
               b"already in use": "busy", b"already running": "busy",
               b"not found": "missing", b"os error 2)": "missing",
               b"timed out": "connection", b"failed to connect": "connection",
               b"too large": "size", b"too long": "size",
               b"non-interactive": "interactive", b"requires approval": "interactive"}
    return next((name for marker, name in markers.items() if marker in block), None)


def rpc_failure(error):
    if not isinstance(error, dict):
        return "process"
    if "already has an active writer" in str(error.get("message", "")).lower():
        return "active_writer"
    data = error.get("data")
    if isinstance(data, dict) and data.get("type") == "modelProviderMismatch":
        return "provider"
    category = failure_kind(str(error.get("message", "")).lower().encode())
    code = error.get("code")
    return category or (f"RPC {code}" if type(code) is int else "process")


class MobileRpc(JsonRpcClient):
    watching = None

    async def _read(self):
        message = await super()._read()
        # A short turn may complete before the turn/start response arrives.
        if self.watching and message.get("method") == "turn/completed":
            params = message.get("params", {})
            if params.get("threadId") == self.watching:
                turn = params["turn"]
                if len(self.finished) >= 16:
                    raise ConnectionError
                self.finished[turn["id"]] = (turn["status"], turn.get("error"))
        return message

    async def post_text(self, tid, text):
        self.finished = {}
        self.watching = tid
        result = await self.request("turn/start", {
            "threadId": tid, "input": [{"type": "text", "text": text}],
        })
        if "error" in result:
            return "opened:" + rpc_failure(result["error"])
        turn = result["result"]["turn"]
        turn_id = turn["id"]
        if not isinstance(turn_id, str) or not turn_id:
            return "opened:process"
        if turn.get("status") in ("completed", "failed", "interrupted"):
            self.finished[turn_id] = (turn["status"], turn.get("error"))
        async with asyncio.timeout(900):
            while turn_id not in self.finished:
                message = await self._read()
                if "id" in message:
                    return "started:interactive"
        status, error = self.finished[turn_id]
        if status == "completed":
            return None
        return "failed:" + (rpc_failure(error) if error else "interrupted")


class Companion:
    def __init__(self, chats, writable, messaging=False):
        self.chats = chats
        self.messaging = messaging
        self.owner = secrets.token_hex(16)
        self.writable = writable
        self.pin = str(secrets.randbelow(10**8)).zfill(8)
        self.attempts = 0
        self.expires = time.monotonic()+300
        self.session = None
        self.busy = set()
        self.pending = {}
        self.attempt_ids = {}
        self.lock = asyncio.Lock()

    async def history(self, tid, cursor=None):
        async with self.lock:
            async with codex() as rpc:
                return await request(rpc,"thread/turns/list",threadId=tid,limit=5,
                                     sortDirection="desc",itemsView="full",cursor=cursor)

    async def send(self, tid, text, latest_id):
        cwd = self.chats[tid][1]
        if not Path(cwd).is_dir():
            return "startup:directory"
        stage = "startup"
        try:
            async with codex() as rpc:
                stage = "resume"
                response = await rpc.request("thread/resume", {
                    "threadId": tid, "excludeTurns": True, "cwd": cwd,
                    "sandbox": "read-only", "approvalPolicy": "never",
                })
                if "error" in response:
                    return stage + ":" + rpc_failure(response["error"])
                info = response["result"]
                thread = info["thread"]
                if thread["id"] != tid or Path(thread["cwd"]) != Path(cwd):
                    return "resume:different_thread"
                if (info.get("sandbox", {}).get("type") != "readOnly"
                        or info["sandbox"].get("networkAccess", False)
                        or info.get("approvalPolicy") != "never"):
                    return "resume:sandbox"
                if thread.get("status", {}).get("type") != "idle":
                    return "resume:busy"
                stage = "opened"
                page = await request(rpc, "thread/turns/list", threadId=tid, limit=1,
                                     sortDirection="desc", itemsView="full")
                last = page["data"][0] if page["data"] else {}
                if last.get("id") != latest_id or last.get("status") not in ("completed", "failed", "interrupted"):
                    return "opened:busy"
                stage = "started"
                return await rpc.post_text(tid, text)
        except TimeoutError:
            return stage + ":timeout"
        except (ConnectionError, OSError):
            return stage + ":connection"
        except (ValueError, KeyError, TypeError, AttributeError):
            return stage + ":protocol"

    async def api(self, req):
        if req.headers.get("Origin") != self.origin or req.content_type != "application/json":
            raise web.HTTPForbidden()
        try:
            data = await req.json()
            if not isinstance(data,dict):
                raise ValueError
            action = data["action"]
            if action == "pair":
                if self.session or time.monotonic()>self.expires or self.attempts>=5:
                    raise web.HTTPForbidden()
                self.attempts += 1
                if not secrets.compare_digest(self.pin,str(data["pin"])):
                    raise web.HTTPForbidden()
                if self.messaging:
                    phone_chat.enable(self.chats,self.owner)
                self.session = secrets.token_urlsafe(32)
                self.expires = time.monotonic()+8*3600
                return web.json_response({"session":self.session})
            if (not self.session or time.monotonic()>self.expires or not secrets.compare_digest(
                    req.headers.get("X-Room-Session",""),self.session)):
                raise web.HTTPUnauthorized()
            if action == "list":
                return web.json_response({"chats":{k:v[0] for k,v in self.chats.items()},
                                          "writable":self.writable,"messaging":self.messaging})
            tid = data["id"]
            if tid not in self.chats:
                raise web.HTTPForbidden()
            if self.messaging and action in ("inbox","post"):
                return web.json_response(phone_chat.phone_page(tid,self.owner,data if action=="post" else None))
            job = self.pending.get(tid)
            if action=="history":
                page = await self.history(tid,data.get("cursor"))
                job = self.pending.get(tid)
                status = "idle"
                reason = None
                if job:
                    status = "busy"
                    if job.done():
                        reason = "process" if job.cancelled() or job.exception() else job.result()
                        status = "unknown" if reason else "done"
                        if reason == "resume:active_writer":
                            status = "not_sent"
                return web.json_response({"messages":messages(page["data"]),"cursor":page.get("nextCursor"),
                    "reason":reason, "attempt":self.attempt_ids.get(tid),
                    "latest":page["data"][0]["id"] if page["data"] else None,"status":status})
            if action=="acknowledge" and self.writable:
                if (not job or not job.done() or tid in self.busy
                        or data.get("attempt") != self.attempt_ids[tid]
                        or not (job.cancelled() or job.exception() or job.result())):
                    raise web.HTTPConflict()
                del self.pending[tid], self.attempt_ids[tid]
                return web.json_response({"ok":True})
            if action=="send" and self.writable:
                text = data["text"]
                if not isinstance(text,str) or not 1<=len(text.strip())<=6000:
                    raise ValueError
                if tid in self.busy or (job and (not job.done() or job.cancelled() or job.exception()
                                                or job.result() not in (None, "resume:active_writer"))):
                    raise web.HTTPConflict()
                self.busy.add(tid)
                try:
                    page = await self.history(tid)
                    latest = page["data"][0] if page["data"] else {}
                    if (not latest or latest.get("id") != data["latest"]
                            or latest.get("status") not in ("completed","failed","interrupted")):
                        raise web.HTTPConflict()
                    self.attempt_ids[tid] = secrets.token_hex(12)
                    self.pending[tid] = asyncio.create_task(self.send(tid,text,latest["id"]))
                    return web.json_response({"queued":True, "attempt":self.attempt_ids[tid]})
                finally:
                    self.busy.discard(tid)
            raise web.HTTPForbidden()
        except (ValueError,TypeError,LookupError,AttributeError,OSError,sqlite3.Error):
            raise web.HTTPBadRequest() from None

@web.middleware
async def headers(req, handler):
    response = await handler(req)
    response.headers.update({"Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
        "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        "X-Content-Type-Options":"nosniff"})
    return response


def app_for(service):
    async def asset(req):
        name = {"/":"index.html","/chat.js":"chat.js","/chat.css":"chat.css"}[req.path]
        return web.FileResponse(ROOT/name)
    app = web.Application(middlewares=[headers],client_max_size=32768)
    for route in ("/","/chat.js","/chat.css"):
        app.router.add_get(route,asset)
    app.router.add_post("/api",service.api)
    return app


async def main():
    import qrcode
    networks = [ipaddress.ip_network(n) for n in ("192.168.0.0/16","10.0.0.0/8","172.16.0.0/12")]
    ips = sorted({ip for ip in socket.gethostbyname_ex(socket.gethostname())[2]
                  if any(ipaddress.ip_address(ip) in n for n in networks)})
    if not ips:
        print("Не найден локальный адрес ПК. Проверьте подключение к домашней сети.")
        raise SystemExit(1)
    for number, ip in enumerate(ips, 1):
        print(f"{number}. {ip}")
    while True:
        address = input("Шаг 1. Номер адреса ПК или сам IPv4: ").strip()
        if address in ips:
            break
        if address.isascii() and address.isdecimal() and len(address) <= 4 and 1 <= int(address) <= len(ips):
            address = ips[int(address)-1]
            break
        print("Выберите адрес ПК из списка. ID чата вводится отдельно на следующем шаге.")
    print("Выбран адрес ПК:", address)
    chats = await choose()
    print("На телефоне будут доступны:", ", ".join(f"{k[:8]}: {v[0]}" for k,v in chats.items()))
    print("Только для доверенной сети и личного телефона. Не публикуйте QR, адрес и код.")
    print("MCP: переписка с агентом через отдельный журнал на ПК. Доступен локальным агентам с ID чата.")
    print("SEND: прямой запуск Codex с инструментами, только если чат не открыт в Desktop.")
    mode = input("MCP / SEND / Enter для чтения: ").strip().upper()
    if mode not in ("MCP","SEND",""):
        raise ValueError
    if input("Открыть доступ в домашней сети? Введите OK: ")!="OK":
        return
    service = Companion(chats,mode=="SEND",mode=="MCP")
    ctx, fingerprint = certificate(address)
    runner = web.AppRunner(app_for(service),access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner,address,0,ssl_context=ctx)
        await site.start()
        service.origin = f"https://{address}:{runner.addresses[0][1]}"
        service.expires = time.monotonic()+300
        print(service.origin)
        qr=qrcode.QRCode(border=2)
        qr.add_data(service.origin)
        qr.print_ascii(invert=True)
        print("Сверьте SHA-256 сертификата на телефоне перед вводом кода:",fingerprint)
        print("Одноразовый код на 5 минут:", service.pin)
        print("Ctrl+C — отключить. Время сеанса до 8 часов.")
        while time.monotonic() < service.expires:
            await asyncio.sleep(min(10,max(0,service.expires-time.monotonic())))
            if service.messaging and service.session and time.monotonic()<service.expires:
                phone_chat.renew(service.owner)
    finally:
        await runner.cleanup()
        if service.messaging and service.session:
            phone_chat.renew(service.owner,0)
        for job in service.pending.values():
            if not job.done():
                job.cancel()
        await asyncio.gather(*service.pending.values(),return_exceptions=True)


if __name__=="__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except FileNotFoundError as exc:
        print("Не найден codex.exe. Проверьте установку Codex." if exc.args == ("codex.exe",)
              else "Не найден файл для запуска подключения.")
        raise SystemExit(1)
    except Exception as exc:
        print("Не удалось открыть подключение:",type(exc).__name__)
        raise SystemExit(1)
