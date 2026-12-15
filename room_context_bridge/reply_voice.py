"""Optional, local Piper CLI. No model or executable paths come from the client."""
import asyncio
import os
import subprocess
import sys
import wave
import io
import time
from importlib.util import find_spec
from pathlib import Path

VOICES = {
    "ru_RU-irina-medium": ("ru", "female", "Ирина"),
    "ru_RU-denis-medium": ("ru", "male", "Денис"),
    "en_US-ljspeech-medium": ("en", "female", "LJ"),
    "en_US-bryce-medium": ("en", "male", "Bryce"),
}
SAMPLES = {"ru": "Привет! Давай посмотрим, что изменилось с нашей последней встречи.",
           "en": "Hi! Let's have a look at what's changed since we last met."}


def model(key):
    return Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge" / "piper" / key / (key+".onnx")


def catalog():
    if not find_spec("piper"):
        return []
    return [dict(id=k, language=lang, gender=gender, name=name)
            for k,(lang,gender,name) in VOICES.items()
            if model(k).is_file() and model(k).with_suffix(".onnx.json").is_file()]


def install(db):
    db.execute("CREATE TABLE IF NOT EXISTS reply_voices(chat TEXT PRIMARY KEY, voice TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS speech_settings(
        chat TEXT PRIMARY KEY, speed INTEGER NOT NULL, volume INTEGER NOT NULL,
        owner TEXT NOT NULL, output TEXT NOT NULL, target TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS speech_queue(
        mid INTEGER PRIMARY KEY, chat TEXT NOT NULL, owner TEXT NOT NULL,
        output TEXT NOT NULL, expires REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS speech_windows(
        chat TEXT, owner TEXT, request TEXT, until REAL, PRIMARY KEY(chat,owner,request))""")


def settings(db,chat,owner):
    row = db.execute("SELECT * FROM speech_settings WHERE chat=?",(chat,)).fetchone()
    return dict(speed=row["speed"] if row else 100,volume=row["volume"] if row else 65,
                output=row["output"] if row and row["owner"]==owner else "text")


def guard(db,duration,chat,owner,request):
    now = time.time()
    db.execute("DELETE FROM speech_windows WHERE until<?",(now-120,))
    db.execute("INSERT INTO speech_windows VALUES(?,?,?,?)",(chat,owner,request,now+duration+2))


def release(db,chat,owner,request):
    db.execute("""UPDATE speech_windows SET until=min(until,?)
                  WHERE chat=? AND owner=? AND request=?""",(time.time()+2,chat,owner,request))


def overlaps(db,start):
    return bool(db.execute("SELECT 1 FROM speech_windows WHERE until>? LIMIT 1",(start,)).fetchone())


def queue(db,chat,owner,mid):
    output = settings(db,chat,owner)["output"]
    if output!="text":
        db.execute("INSERT INTO speech_queue VALUES(?,?,?,?,?)",(mid,chat,owner,output,time.time()+45))
    return output


def next_reply(db,chat,owner):
    db.execute("DELETE FROM speech_queue WHERE expires<=?",(time.time(),))
    row = db.execute("SELECT mid,output FROM speech_queue WHERE chat=? AND owner=? ORDER BY mid LIMIT 1",
                     (chat,owner)).fetchone()
    return dict(row) if row else None


def preference(db, chat):
    row = db.execute("SELECT voice FROM reply_voices WHERE chat=?", (chat,)).fetchone()
    return row[0] if row and row[0] in VOICES else "ru_RU-irina-medium"


def language(db, chat):
    return VOICES[preference(db,chat)][0]


def validate(speed,volume):
    if type(speed)!=int or not 75<=speed<=135 or type(volume)!=int or not 0<=volume<=100:
        raise ValueError


def select(db, chat, key, owner, speed=100, volume=65, output="text"):
    from .perception import target
    validate(speed,volume)
    if output not in ("text","phone","redmi"):
        raise ValueError
    camera = target() if output=="redmi" else None
    if output=="redmi" and not camera:
        raise ValueError
    if key not in {v["id"] for v in catalog()}:
        raise ValueError
    db.execute("INSERT OR REPLACE INTO reply_voices VALUES(?,?)",(chat,key))
    db.execute("DELETE FROM speech_queue WHERE chat=?",(chat,))
    db.execute("INSERT OR REPLACE INTO speech_settings VALUES(?,?,?,?,?,?)",
               (chat,speed,volume,owner,output,camera))


async def synthesize(key, text, speed=100, volume=65):
    validate(speed,volume)
    if key not in {v["id"] for v in catalog()} or not 1 <= len(text) <= 6000:
        raise ValueError
    proc = await asyncio.create_subprocess_exec(
        sys.executable,"-I","-X","utf8","-B","-m","piper","-m",str(model(key)),"-f","-",
        "--volume",str(volume/100),"--length-scale",str(100/speed),
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        async with asyncio.timeout(60):
            proc.stdin.write((text+"\n").encode())
            proc.stdin.close()
            data = bytearray()
            while chunk := await proc.stdout.read(65536):
                data.extend(chunk)
                if len(data)>24*1024*1024:
                    raise ValueError
            if await proc.wait() or not data:
                raise ValueError
        with wave.open(io.BytesIO(data),"rb") as wav:
            if not wav.getnframes():
                raise ValueError
        return bytes(data)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def duration(data):
    with wave.open(io.BytesIO(data),"rb") as wav:
        return wav.getnframes()/wav.getframerate()


def redmi_pcm(data):
    import av
    import numpy as np
    with wave.open(io.BytesIO(data),"rb") as wav:
        if wav.getsampwidth()!=2 or wav.getnchannels()!=1:
            raise ValueError
        samples = np.frombuffer(wav.readframes(wav.getnframes()),dtype="<i2")
        frame = av.AudioFrame.from_ndarray(samples.reshape(1,-1),format="s16",layout="mono")
        frame.sample_rate = wav.getframerate()
    converter = av.AudioResampler(format="s16",layout="mono",rate=44100)
    return b"".join(f.to_ndarray().tobytes() for f in converter.resample(frame)+converter.resample(None))


async def broadcast(data,target,allowed):
    import hashlib
    import httpx2
    from .phone_viewer import agent_settings, agent_target, phone_certificate, phone_tls, _phone_password
    config = agent_settings()
    if not config or agent_target(config)!=target:
        raise PermissionError
    host = config["address"]
    cert = await phone_certificate(host)
    if hashlib.sha256(cert).hexdigest()!=config["fingerprint"] or agent_settings()!=config or not allowed():
        raise PermissionError
    login = config["login"]
    auth = httpx2.BasicAuth(login,_phone_password(host,login,config["fingerprint"]))
    pcm = redmi_pcm(data)

    async def chunks():
        start = time.monotonic()
        for i in range(0,len(pcm),8820):
            await asyncio.sleep(max(0,start+i/88200-time.monotonic()))
            if not allowed() or agent_settings()!=config:
                raise PermissionError
            yield pcm[i:i+8820]

    async with httpx2.AsyncClient(verify=phone_tls(cert),auth=auth,timeout=8,
                                  trust_env=False,follow_redirects=False) as client:
        async with client.stream("POST",host+"/audio/upload",content=chunks(),
                                 headers={"Content-Type":"application/octet-stream",
                                          "Content-Length":str(len(pcm))}) as response:
            if response.status_code!=200:
                raise ValueError
