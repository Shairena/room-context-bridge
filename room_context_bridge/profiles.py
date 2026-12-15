"""Local operator preferences and session-scoped, bounded observation choices."""
import json
import re
import time
from uuid import UUID


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS session_limits(
        chat TEXT PRIMARY KEY, owner TEXT NOT NULL, seconds INTEGER, pixels INTEGER,
        word TEXT NOT NULL, idle INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS center_profiles(
        chat TEXT PRIMARY KEY, label TEXT NOT NULL, prefs TEXT NOT NULL, saved INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS observation_choices(
        chat TEXT PRIMARY KEY, owner TEXT NOT NULL, seconds INTEGER,
        pixels INTEGER, detail INTEGER, subject TEXT NOT NULL)""")


def defaults():
    return dict(wait=False,shots=False,scenes=False,auto_start=False,vision=False,
                wake_word="Агент",min_interval=10,max_pixels=1536,target=None,
                output="text",keep_minutes=5)


def load(db,tid):
    row = db.execute("SELECT prefs FROM center_profiles WHERE chat=?",(tid,)).fetchone()
    if not row:
        return defaults()
    result = defaults()
    result.update(json.loads(row[0]))
    return result


def save(db,tid,label,prefs):
    if (str(UUID(tid))!=tid or not re.fullmatch(r"[^\W\d_]{2,32}",prefs["wake_word"])
            or not 1<=prefs["min_interval"]<=3600 or prefs["max_pixels"] not in (512,768,1024,1536,2048)
            or prefs["keep_minutes"] not in (1,5,15,30)):
        raise ValueError
    db.execute("INSERT OR REPLACE INTO center_profiles VALUES(?,?,?,?)",
               (tid,label[:100],json.dumps(prefs,ensure_ascii=False),int(time.time())))


def observation(db,tid,owner):
    prefs = limits(db,tid,owner)
    row = db.execute("SELECT * FROM observation_choices WHERE chat=? AND owner=?",(tid,owner)).fetchone()
    return dict(min_interval=prefs["min_interval"],max_pixels=prefs["max_pixels"],
                seconds=max(row["seconds"],prefs["min_interval"]) if row and row["seconds"] else None,
                pixels=min(row["pixels"],prefs["max_pixels"]) if row and row["pixels"] else None,
                detailed=bool(row["detail"]) if row and row["detail"] is not None else None,
                subject=row["subject"] if row else "")


def set_observation(chat_id: str, session: str, expected_revision: int,
                    seconds: int | None = None, pixels: int | None = None,
                    detailed: bool | None = None, subject: str = "") -> dict:
    """Replace your observation preferences for an already active scene feed.
    No camera start. Use intent.activity.session and revision. Seconds between
    requests, pixels in 512/768/1024/1536/2048, optional visible object to watch.
    Omitted options restore viewer defaults. Subject is not proof of detection.
    """
    from .activity import _edit
    from .perception import active
    if (not isinstance(subject,str) or len(subject)>120 or not subject.isprintable()
            or (seconds is not None and (type(seconds)!=int or not 1<=seconds<=3600))
            or (pixels is not None and (type(pixels)!=int or pixels not in (512,768,1024,1536,2048)))
            or (detailed is not None and type(detailed)!=bool)):
        return {"state":"invalid_input"}

    def apply(db,tid,row):
        if not active(db,tid,row["owner"]):
            return "feed_disabled"
        prefs = limits(db,tid,row["owner"])
        if ((seconds and seconds<prefs["min_interval"]) or
                (pixels and pixels>prefs["max_pixels"])):
            return "outside_profile"
        db.execute("INSERT OR REPLACE INTO observation_choices VALUES(?,?,?,?,?,?)",
                   (tid,row["owner"],seconds,pixels,detailed,subject.strip()))
        return "saved"
    return _edit(chat_id,session,expected_revision,apply)


def for_frame(bound):
    from .phone_chat import database,channel
    from .perception import active
    tid,owner,epoch,_ = bound
    with database() as db:
        channel(db,tid,owner)
        feed = active(db,tid,owner)
        if not feed or feed["epoch"]!=epoch:
            raise LookupError
        return observation(db,tid,owner)


def limits(db,tid,owner):
    row = db.execute("SELECT seconds,pixels FROM session_limits WHERE chat=? AND owner=?",(tid,owner)).fetchone()
    return dict(min_interval=row[0],max_pixels=row[1]) if row else defaults()
