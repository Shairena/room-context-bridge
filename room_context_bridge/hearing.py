"""Foreground viewer-owned, opt-in sampling. Never start a microphone from a hook."""
import asyncio
import os
from pathlib import Path
import re
import secrets
import time

from . import phone_chat as chat, voice


def wake_word(tid=None,db=None):
    if tid and db is None:
        with chat.database() as conn:
            row = conn.execute("SELECT word FROM session_limits WHERE chat=?",(tid,)).fetchone()
            return row[0] if row else wake_word()
    if tid and db.execute("SELECT 1 FROM center_profiles WHERE chat=?",(tid,)).fetchone():
        return chat.profiles.load(db,tid)["wake_word"]
    path = Path(os.environ["LOCALAPPDATA"])/"RoomContextBridge"/"wake-word.txt"
    try:
        word = path.read_text(encoding="utf-8-sig").strip()
        if word.isalpha() and 2 <= len(word) <= 32:
            return word
    except (OSError,ValueError):
        pass
    return "Агент"


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS hearing(
        chat TEXT PRIMARY KEY, owner TEXT NOT NULL, epoch TEXT NOT NULL, token TEXT NOT NULL,
        target TEXT NOT NULL, expires REAL NOT NULL, heartbeat REAL NOT NULL,
        phase TEXT NOT NULL, last_notice REAL NOT NULL DEFAULT 0)""")


def clear(db, tid):
    db.execute("DELETE FROM hearing WHERE chat=?", (tid,))
    db.execute("DELETE FROM coordination_events WHERE chat=? AND source='hearing'", (tid,))


def current(db, tid, owner):
    row = db.execute("SELECT * FROM hearing WHERE chat=? AND owner=?", (tid,owner)).fetchone()
    if not row:
        return None
    from . import phone_audio
    now = time.time()
    wake = db.execute("SELECT epoch FROM phone_wake WHERE chat=? AND owner=? AND until>?",
                      (tid,owner,now)).fetchone()
    try:
        config = phone_audio.agent_settings()
        valid = (wake and wake["epoch"] == row["epoch"] and tid == chat.wake_target()
                 and now < min(row["expires"],row["heartbeat"])
                 and phone_audio.enabled(config) and phone_audio.agent_target(config)==row["target"])
    except chat.ERRORS:
        valid = False
    if not valid:
        clear(db,tid)
        return None
    return row


def start(config,tid):
    from . import phone_audio
    phone_audio.check(config)
    if not tid or tid != chat.wake_target():
        raise ValueError
    token = secrets.token_hex(16)
    now = time.time()
    with chat.database() as db:
        owner = chat.channel(db,tid)["owner"]
        wake = db.execute("SELECT epoch FROM phone_wake WHERE chat=? AND owner=? AND until>?",
                          (tid,owner,now)).fetchone()
        if not wake or current(db,tid,owner) or not voice.available():
            raise ValueError
        db.execute("""INSERT INTO hearing(chat,owner,epoch,token,target,expires,heartbeat,phase)
                      VALUES(?,?,?,?,?,?,?,?)""",
                   (tid,owner,wake["epoch"],token,phone_audio.agent_target(config),now+1800,now+8,"starting"))
    return tid,owner,token


def stop(binding):
    tid,owner,token = binding
    with chat.database() as db:
        if db.execute("SELECT 1 FROM hearing WHERE chat=? AND owner=? AND token=?",binding).fetchone():
            clear(db,tid)


def update(binding,phase,observation=None):
    tid,owner,token = binding
    with chat.database() as db:
        chat.channel(db,tid,owner)
        row = current(db,tid,owner)
        if not row or row["token"] != token:
            return False
        db.execute("UPDATE hearing SET phase=?,heartbeat=? WHERE chat=?",(phase,time.time()+8,tid))
        if observation:
            if chat.reply_voice.overlaps(db,observation["started_at"]):
                return True
            from .coordination import emit
            preset = db.execute("SELECT word FROM session_limits WHERE chat=? AND owner=?",(tid,owner)).fetchone()
            addressed = bool(re.search(r"\b"+re.escape(preset[0] if preset else wake_word())+r"\b", observation["text"], re.I))
            emit(db,tid,owner,"hearing","addressed" if addressed else "speech",
                 observation,wake=addressed)
        return True


async def listen(binding,config,display):
    from . import phone_audio
    speech = voice.Dictation()
    with chat.database() as db:
        row = db.execute("SELECT idle FROM session_limits WHERE chat=? AND owner=?",binding[:2]).fetchone()
        if row:
            speech.idle_seconds = row[0]*60
    previous, seen = "", 0
    phase = "starting"

    async def monitor():
        while update(binding,phase):
            await asyncio.sleep(1)

    async def capture():
        nonlocal phase,previous,seen
        while True:
            with chat.database() as db:
                started = time.time()
                muted = chat.reply_voice.overlaps(db,started)
            if muted:
                phase = "playback"
                display("Автослух на паузе · озвучка")
                await asyncio.sleep(.5)
                continue
            phase = "listening"
            with chat.database() as db:
                pending = db.execute("""SELECT count(*) FROM coordination_events
                    WHERE chat=? AND owner=? AND source='hearing' AND ack=0""",binding[:2]).fetchone()[0]
            if pending>=256:
                phase = "backlog"
                display("Автослух на паузе · 256 непрочитанных событий")
                await asyncio.sleep(3)
                continue
            if not update(binding,phase):
                return
            display("Микрофон камеры включён")
            async with asyncio.timeout(18):
                pcm = await phone_audio.sample(config,6)
            received = time.time()
            with chat.database() as db:
                if chat.reply_voice.overlaps(db,started):
                    continue
            phase = "recognizing"
            if not update(binding,phase):
                return
            display("Whisper распознаёт речь")
            audio,level = await asyncio.to_thread(phone_audio.prepare,pcm,6)
            del pcm
            result = await speech.recognize(audio)
            del audio
            text = result["text"].strip()[:1500]
            key = " ".join(re.findall(r"\w+",text.casefold()))
            if key and (key!=previous or received-seen>=30):
                if not update(binding,phase,dict(text=text,started_at=started,received_at=received,
                                               seconds=6,rms_dbfs=level,engine=result["engine"])):
                    return
                previous,seen = key,received
            await asyncio.sleep(.5)

    tasks = [asyncio.create_task(monitor()),asyncio.create_task(capture())]
    try:
        done,_ = await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        try:
            stop(binding)
        finally:
            await speech.close()
