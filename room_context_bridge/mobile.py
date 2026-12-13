"""Opt-in local companion for explicitly selected, stored Codex chats."""
import asyncio
import contextlib
import ipaddress
import subprocess
import secrets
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

ROOT = Path(__file__).resolve().parents[1] / "mobile"


@contextlib.asynccontextmanager
async def codex():
    proc = await asyncio.create_subprocess_exec(shutil.which("codex.exe"), "app-server", "--stdio",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        rpc = JsonRpcClient(proc.stdout, proc.stdin, max_line_bytes=32*1024*1024)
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
            if "-" in answer:
                ids = [str(UUID(answer))]
            else:
                ids = [list(chats)[int(i)-1] for i in answer.split() if 1 <= int(i) <= len(chats)]
            if not 1 <= len(ids) <= 10:
                raise ValueError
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


class Companion:
    def __init__(self, chats, writable):
        self.chats = chats
        self.writable = writable
        self.pin = str(secrets.randbelow(10**8)).zfill(8)
        self.attempts = 0
        self.expires = time.monotonic()+300
        self.session = None
        self.busy = set()
        self.pending = {}
        self.lock = asyncio.Lock()

    async def history(self, tid, cursor=None):
        async with self.lock:
            async with codex() as rpc:
                return await request(rpc,"thread/turns/list",threadId=tid,limit=5,
                                     sortDirection="desc",itemsView="full",cursor=cursor)

    async def send(self, tid, text):
        cwd = self.chats[tid][1]
        if not Path(cwd).is_dir():
            raise ValueError
        proc = await asyncio.create_subprocess_exec(shutil.which("codex.exe"),"exec","--sandbox","read-only",
            "resume",tid,"-", cwd=cwd, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            await proc.communicate(text.encode("utf-8"))
            return proc.returncode == 0
        finally:
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()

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
                self.session = secrets.token_urlsafe(32)
                self.expires = time.monotonic()+8*3600
                return web.json_response({"session":self.session})
            if (not self.session or time.monotonic()>self.expires or not secrets.compare_digest(
                    req.headers.get("X-Room-Session",""),self.session)):
                raise web.HTTPUnauthorized()
            if action == "list":
                return web.json_response({"chats":{k:v[0] for k,v in self.chats.items()},"writable":self.writable})
            tid = data["id"]
            if tid not in self.chats:
                raise web.HTTPForbidden()
            job = self.pending.get(tid)
            if action=="history":
                page = await self.history(tid,data.get("cursor"))
                status = "idle"
                if job:
                    status = "busy" if not job.done() else ("done" if not job.exception() and job.result() else "unknown")
                return web.json_response({"messages":messages(page["data"]),"cursor":page.get("nextCursor"),
                    "latest":page["data"][0]["id"] if page["data"] else None,"status":status})
            if action=="send" and self.writable:
                text = data["text"]
                if not isinstance(text,str) or not 1<=len(text.strip())<=6000:
                    raise ValueError
                if tid in self.busy or (job and (not job.done() or job.exception() or not job.result())):
                    raise web.HTTPConflict()
                self.busy.add(tid)
                try:
                    page = await self.history(tid)
                    latest = page["data"][0] if page["data"] else {}
                    if (not latest or latest.get("id") != data["latest"]
                            or latest.get("status") not in ("completed","failed","interrupted")):
                        raise web.HTTPConflict()
                    self.pending[tid] = asyncio.create_task(self.send(tid,text))
                    return web.json_response({"queued":True})
                finally:
                    self.busy.discard(tid)
            raise web.HTTPForbidden()
        except (ValueError,TypeError,KeyError,AttributeError,ConnectionError,TimeoutError,OSError):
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
    print("Адреса ПК:", ", ".join(ips))
    address = input("Домашний IPv4 этого ПК: ").strip()
    if address not in ips:
        raise ValueError
    chats = await choose()
    print("На телефоне будут доступны:", ", ".join(f"{k[:8]}: {v[0]}" for k,v in chats.items()))
    print("Не используйте эти чаты одновременно на ПК. Отправка запускает Codex с доступом к его инструментам.")
    print("Только для доверенной сети и личного телефона. Не публикуйте QR, адрес и код.")
    write = input("Для разрешения отправки введите SEND, Enter — только чтение: ")=="SEND"
    if input("Открыть доступ в домашней сети? Введите OK: ")!="OK":
        return
    service = Companion(chats,write)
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
        await asyncio.sleep(8*3600+300)
    finally:
        await runner.cleanup()
        for job in service.pending.values():
            if not job.done():
                job.cancel()
        await asyncio.gather(*service.pending.values(),return_exceptions=True)


if __name__=="__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print("Не удалось открыть подключение:",type(exc).__name__)
        raise SystemExit(1)
