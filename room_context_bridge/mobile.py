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

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .jsonrpc_client import JsonRpcClient
from . import phone_chat, voice, reply_voice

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


async def single_chat(rpc, tid):
    thread = (await request(rpc, "thread/read", threadId=tid, includeTurns=False))["thread"]
    if thread["id"] != tid:
        raise ValueError
    return {tid: (thread.get("name") or tid, thread["cwd"])}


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
    def __init__(self, chats):
        self.chats = chats
        self.owner = secrets.token_hex(16)
        self.pin = str(secrets.randbelow(10**8)).zfill(8)
        self.attempts = 0
        self.expires = time.monotonic()+300
        self.session = None
        self.on_pair = None
        self.dictation = None
        self.speech = voice.Dictation()
        self.playback = asyncio.Lock()
        self.speaking = None
        self.lock = asyncio.Lock()
        self.shot_target = None
        self.shot_job = None
        self.shots = {}

    def allow_shots(self, target):
        if self.shot_job and not self.shot_job.done():
            self.shot_job.cancel()
        self.shot_target = target
        self.shots.clear()

    def shot_state(self, tid):
        if not self.shot_target:
            return None
        if phone_chat.perception.target()!=self.shot_target:
            self.allow_shots(None)
            return None
        return self.shots.setdefault(tid,{"ticket":secrets.token_hex(16),"phase":"idle"})

    def request_shot(self, tid, ticket):
        state = self.shot_state(tid)
        if not state or not isinstance(ticket,str) or not ticket:
            raise web.HTTPForbidden()
        if ticket==state.get("used"):
            return dict(state)
        if ticket!=state["ticket"] or (self.shot_job and not self.shot_job.done()):
            raise web.HTTPConflict()
        with phone_chat.database() as db:
            phone_chat.channel(db,tid,self.owner)
        state.clear()
        state.update(ticket=secrets.token_hex(16),used=ticket,phase="capture")
        self.shot_job = asyncio.create_task(self.capture(tid,state))
        return dict(state)

    async def capture(self,tid,state):
        from . import phone_viewer as camera
        def valid():
            if (self.shots.get(tid) is not state or time.monotonic()>=self.expires
                    or camera.agent_settings()!=config or camera.agent_target(config)!=self.shot_target):
                raise PermissionError
            with phone_chat.database() as db:
                phone_chat.channel(db,tid,self.owner)
        try:
            config = camera.agent_settings()
            valid()
            preview = camera.thumbnails_enabled(config)
            data = await camera.fetch_agent_frame(config)
            valid()
            received = datetime.now().astimezone()
            angle = int(config.get("rotation","0°")[:-1])
            size = config.get("default_size",1536)
            if size not in camera.SIZES:
                raise ValueError
            _,jpeg = await asyncio.to_thread(camera.prepare_phone_image,data,"image/jpeg",
                                            max_dimension=size,rotation=angle,include_edges=False)
            valid()
            state.update(phase="describing",received=received.strftime("%H:%M:%S"))
            thumb = None
            if preview and camera.thumbnails_enabled(config):
                _,thumb = camera.prepare_phone_image(data,"image/jpeg",max_dimension=512,
                                                     rotation=angle,include_edges=False)
            frame = secrets.token_hex(16)
            archive = None
            if config.get("save_frames",True):
                archive = camera.phone_archive(Path(os.environ["LOCALAPPDATA"])/"RoomContextBridge")
                frame,jpeg = archive.add_received_with_preview(data,"image/jpeg",max_dimension=size,rotation=angle)
                original = archive.get(frame)
            model = config.get("preferred_model","qwen3.5:4b")
            if model not in camera.MODELS:
                raise ValueError
            valid()
            try:
                text = await camera.describe_jpeg("http://127.0.0.1:11434/v1",model,jpeg,
                    no_think=True,room_detail=True,phone=True,prompt=camera.room_prompt(config))
            except Exception:
                text = None
            valid()
            if archive and original and text:
                try:
                    archive.set_description(frame,text,expected_frame=original)
                except Exception:
                    pass  # The independent preview survives archive eviction.
            if not camera.thumbnails_enabled(config):
                thumb = None
            valid()
            label = f"Снимок {state['received']} · {model}: {text or 'описание недоступно'}"
            mid = phone_chat.publish_shot(tid,self.owner,"shot_"+frame,self.shot_target,thumb,label[:6000])
            state.update(phase="ready" if text else "no_caption",mid=mid)
        except Exception:
            state["phase"] = "delivery_error" if "received" in state else "camera_error"

    async def history(self, tid, cursor=None):
        async with self.lock:
            async with codex() as rpc:
                return await request(rpc,"thread/turns/list",threadId=tid,limit=5,
                                     sortDirection="desc",itemsView="full",cursor=cursor)

    def authenticated(self, req):
        return (self.session and time.monotonic() <= self.expires
                and secrets.compare_digest(req.headers.get("X-Room-Session","").encode(),
                                           self.session.encode()))

    async def dictate(self, req):
        if (req.headers.get("Origin") != self.origin
                or not self.authenticated(req) or req.headers.get("X-Room-Chat") not in self.chats):
            raise web.HTTPForbidden()
        if (req.content_type != "application/octet-stream" or req.headers.get("Content-Encoding")
                or not req.content_length or not 6400 <= req.content_length <= voice.MAX_BYTES
                or req.content_length % 2):
            raise web.HTTPBadRequest()
        if not voice.available():
            raise web.HTTPServiceUnavailable()
        async with asyncio.timeout(25):
            audio = await req.clone(client_max_size=voice.MAX_BYTES+1).read()
        if not self.authenticated(req):
            raise web.HTTPForbidden()
        if self.dictation and not self.dictation.done():
            raise web.HTTPConflict()
        self.dictation = asyncio.create_task(self.speech.recognize(audio))
        try:
            result = await asyncio.shield(self.dictation)
        except Exception:
            raise web.HTTPServiceUnavailable() from None
        finally:
            if self.dictation.done():
                self.dictation = None
        return web.json_response(result)

    async def play(self,req,tid,action,data):
        request = data.get("request",secrets.token_hex(16))
        if not isinstance(request,str) or not 1<=len(request)<=80:
            raise web.HTTPBadRequest()
        if self.playback.locked():
            raise web.HTTPConflict()
        target = None
        with phone_chat.database() as db:
            phone_chat.channel(db,tid,self.owner)
            settings = reply_voice.settings(db,tid,self.owner)
            key = reply_voice.preference(db,tid)
            if action=="preview_voice":
                key = data["speaker"]
                text = reply_voice.SAMPLES[reply_voice.VOICES[key][0]]
                speed,volume = data.get("speed",100),data.get("volume",65)
            else:
                speed,volume = settings["speed"],settings["volume"]
                mid = data["mid"]
                if type(mid) is not int or not 0 < mid < 2**63:
                    raise web.HTTPBadRequest()
                row = db.execute("SELECT text FROM messages WHERE chat=? AND id=? AND role='agent'",
                                 (tid,mid)).fetchone()
                if not row:
                    raise web.HTTPNotFound()
                text = row[0]
                if action=="play_queued":
                    queued = reply_voice.next_reply(db,tid,self.owner)
                    if (not queued or queued["mid"]!=mid or queued["output"]!=settings["output"]
                            or queued["output"]!=data["output"]):
                        raise web.HTTPConflict()
                    if queued["output"]=="redmi":
                        target = db.execute("SELECT target FROM speech_settings WHERE chat=?",(tid,)).fetchone()[0]
                        if not target:
                            raise web.HTTPForbidden()
                    # Claim before synthesis; a lost response must never replay speech.
                    db.execute("DELETE FROM speech_queue WHERE mid=?",(mid,))

        def allowed():
            return self.authenticated(req) and req.transport is not None and not req.transport.is_closing()

        async def render():
            audio = await reply_voice.synthesize(key,text,speed,volume)
            with phone_chat.database() as db:
                phone_chat.channel(db,tid,self.owner)
                if not allowed() or reply_voice.settings(db,tid,self.owner)!=settings:
                    raise web.HTTPForbidden()
                reply_voice.guard(db,reply_voice.duration(audio)+(10 if target else 1),tid,self.owner,request)
            if target:
                try:
                    async with asyncio.timeout(reply_voice.duration(audio)+20):
                        await reply_voice.broadcast(audio,target,allowed)
                finally:
                    with phone_chat.database() as db:
                        reply_voice.release(db,tid,self.owner,request)
                return web.json_response({"state":"uploaded"})
            return web.Response(body=audio,content_type="audio/wav")

        async with self.playback:
            job = asyncio.create_task(render())
            self.speaking = (tid,job,request)
            try:
                return await job
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                raise web.HTTPConflict() from None
            except web.HTTPException:
                raise
            except Exception:
                raise web.HTTPServiceUnavailable() from None
            finally:
                self.speaking = None

    def interrupt_speech(self,tid,request=None):
        if self.speaking and self.speaking[0]==tid and (request is None or self.speaking[2]==request):
            self.speaking[1].cancel()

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
                try:
                    phone_chat.enable(self.chats,self.owner,exclusive=True)
                except phone_chat.AlreadyPaired:
                    raise web.HTTPConflict() from None
                self.session = secrets.token_urlsafe(32)
                self.expires = time.monotonic()+8*3600
                if self.on_pair:
                    self.on_pair()
                return web.json_response({"session":self.session})
            if not self.authenticated(req):
                raise web.HTTPUnauthorized()
            if action == "list":
                return web.json_response({"chats":{k:v[0] for k,v in self.chats.items()},
                                          "wakeChat":next((k for k in self.chats if k==phone_chat.wake_target()),None),
                                          "voice":voice.available(),"speakers":reply_voice.catalog()})
            tid = data["id"]
            if tid not in self.chats:
                raise web.HTTPForbidden()
            if action=="shot":
                return web.json_response(self.request_shot(tid,data["ticket"]))
            if action in ("preview_voice","speak","play_queued"):
                return await self.play(req,tid,action,data)
            if action=="stop_speech":
                request = data["request"]
                if not isinstance(request,str):
                    raise web.HTTPBadRequest()
                self.interrupt_speech(tid,request)
                with phone_chat.database() as db:
                    phone_chat.channel(db,tid,self.owner)
                    reply_voice.release(db,tid,self.owner,request)
                return web.json_response({"state":"stop_requested"})
            if action in ("inbox","post","wake","scenes","mute","speaker"):
                if action=="speaker":
                    self.interrupt_speech(tid)
                if action=="scenes" and type(data.get("enabled")) is not bool:
                    raise web.HTTPBadRequest()
                page = phone_chat.phone_page(
                    tid,self.owner,data if action=="post" else None,
                    mute=action=="mute",
                    speaker=data["speaker"] if action=="speaker" else None,
                    playback={k:data[k] for k in ("speed","volume","output") if k in data} if action=="speaker" else None,
                    scenes=data["enabled"] if action=="scenes" else None,
                    arm=data["enabled"] if action=="wake" else None)
                page["shot"] = self.shot_state(tid)
                return web.json_response(page)
            if action=="history":
                page = await self.history(tid,data.get("cursor"))
                return web.json_response({"messages":messages(page["data"]),"cursor":page.get("nextCursor")})
            raise web.HTTPForbidden()
        except (ValueError,TypeError,LookupError,AttributeError,OSError,sqlite3.Error):
            raise web.HTTPBadRequest() from None

@web.middleware
async def headers(req, handler):
    response = await handler(req)
    response.headers.update({"Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
        "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; media-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        "X-Content-Type-Options":"nosniff"})
    return response


def app_for(service):
    async def stop_playback(app):
        service.allow_shots(None)
        if service.shot_job:
            await asyncio.gather(service.shot_job,return_exceptions=True)
        if service.speaking:
            service.interrupt_speech(service.speaking[0])

    async def stop_speech(app):
        if service.dictation and not service.dictation.done():
            service.dictation.cancel()
            await asyncio.gather(service.dictation, return_exceptions=True)
        await service.speech.close()

    async def asset(req):
        name = {"/":"index.html","/chat.js":"chat.js","/chat.css":"chat.css"}[req.path]
        return web.FileResponse(ROOT/name)
    app = web.Application(middlewares=[headers],client_max_size=32768)
    app.on_shutdown.append(stop_playback)
    app.on_cleanup.append(stop_speech)
    for route in ("/","/chat.js","/chat.css"):
        app.router.add_get(route,asset)
    app.router.add_post("/api",service.api)
    app.router.add_post("/voice",service.dictate)
    return app


def local_addresses():
    networks = [ipaddress.ip_network(n) for n in ("192.168.0.0/16","10.0.0.0/8","172.16.0.0/12")]
    return sorted({ip for ip in socket.gethostbyname_ex(socket.gethostname())[2]
                   if any(ipaddress.ip_address(ip) in n for n in networks)})


async def serve(address, service, ready, *, on_end=None):
    if address not in local_addresses():
        raise ValueError("address_unavailable")
    ctx, fingerprint = certificate(address)
    runner = web.AppRunner(app_for(service),access_log=None,shutdown_timeout=3)
    await runner.setup()
    try:
        site = web.TCPSite(runner,address,0,ssl_context=ctx)
        await site.start()
        service.origin = f"https://{address}:{runner.addresses[0][1]}"
        service.expires = time.monotonic()+300
        ready(service,fingerprint)
        while time.monotonic() < service.expires:
            await asyncio.sleep(min(10,max(0,service.expires-time.monotonic())))
            if service.session and time.monotonic()<service.expires:
                phone_chat.renew(service.owner)
    finally:
        service.expires = 0
        try:
            if on_end:
                on_end()
        finally:
            try:
                await runner.cleanup()
            finally:
                if service.session:
                    phone_chat.renew(service.owner,0)
