"""Passively consume the viewer's periodic frames, never initiate a capture."""
import io
import secrets
import time

from PIL import Image, ImageChops, ImageStat

from . import phone_chat as chat


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS scene_feed(
        chat TEXT PRIMARY KEY, owner TEXT NOT NULL, target TEXT NOT NULL, epoch TEXT NOT NULL,
        received REAL, phase TEXT, next_at REAL, last_notice REAL, frame TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS scene_preview(
        frame TEXT PRIMARY KEY, chat TEXT NOT NULL, owner TEXT NOT NULL,
        expires REAL NOT NULL, jpeg BLOB NOT NULL)""")


def target():
    from .phone_viewer import agent_settings, agent_target
    try:
        config = agent_settings()
        return agent_target(config) if config else None
    except chat.ERRORS:
        return None


def clear(db, tid):
    db.execute("DELETE FROM observation_choices WHERE chat=?", (tid,))
    db.execute("DELETE FROM scene_feed WHERE chat=?", (tid,))
    db.execute("DELETE FROM scene_preview WHERE chat=?", (tid,))
    db.execute("DELETE FROM coordination_events WHERE chat=? AND source='scene'", (tid,))


def active(db, tid, owner):
    row = db.execute("SELECT * FROM scene_feed WHERE chat=? AND owner=?", (tid,owner)).fetchone()
    if row and (tid != chat.wake_target() or row["target"] != target()):
        clear(db,tid)
        return None
    return row


def status(db, tid, owner, enabled=None):
    if tid != chat.wake_target():
        return None
    if enabled is not None:
        if type(enabled) is not bool:
            raise ValueError
        clear(db,tid)
        if enabled:
            camera = target()
            if not camera:
                raise PermissionError
            db.execute("INSERT INTO scene_feed(chat,owner,target,epoch) VALUES(?,?,?,?)",
                       (tid,owner,camera,secrets.token_hex(12)))
    row = active(db,tid,owner)
    if not row:
        return {"enabled":False,"available":bool(target())}
    return {"enabled":True,"available":True,"received":row["received"],
            "phase":row["phase"],"next_at":row["next_at"]}


def binding(host, login, fingerprint):
    from .phone_viewer import agent_settings, thumbnails_enabled
    try:
        tid = chat.wake_target()
        if not tid:
            return None
        with chat.database() as db:
            owner = chat.channel(db,tid)["owner"]
            row = active(db,tid,owner)
            if not row:
                return None
            config = agent_settings()
            from .phone_viewer import agent_target
            if (not config or row["target"] != agent_target(config)
                    or (config["address"],config["login"],config["fingerprint"]) != (host,login,fingerprint)):
                return None
            return tid,owner,row["epoch"],thumbnails_enabled(config)
    except chat.ERRORS:
        return None


def signature(jpeg):
    with Image.open(io.BytesIO(jpeg),formats=["JPEG"]) as image:
        return image.convert("RGB").resize((64,48),Image.Resampling.BOX)


def changed(previous, current):
    # Working thresholds. Ignore small exposure shifts and compression noise.
    delta = ImageChops.difference(previous,current)
    mean = sum(ImageStat.Stat(delta).mean)/3
    pixels = sum(delta.convert("L").histogram()[36:])
    return mean >= 18 or pixels >= 0.06*current.width*current.height


def thumbnail(frame, config):
    from .phone_viewer import agent_target, thumbnails_enabled
    tid = chat.wake_target()
    if not tid or not thumbnails_enabled(config):
        raise ValueError
    with chat.database() as db:
        owner = chat.channel(db,tid)["owner"]
        row = active(db,tid,owner)
        if not row or row["target"] != agent_target(config):
            raise ValueError
        item = db.execute("""SELECT jpeg FROM scene_preview
            WHERE frame=? AND chat=? AND owner=? AND expires>?""",(frame,tid,owner,time.time())).fetchone()
        if not item:
            raise ValueError
        return item[0]


class Scene:
    """Keep the last significant scene in RAM for one viewer run."""
    def __init__(self):
        self.bound = self.reference = self.frame = None

    def _valid(self, db):
        tid,owner,epoch,_ = self.bound
        try:
            chat.channel(db,tid,owner)
        except LookupError:
            return None
        row = active(db,tid,owner)
        return row if row and row["epoch"] == epoch else None

    def begin(self, bound, jpeg, received, frame_id, describe):
        self.frame = None
        if bound is None or self.bound != bound:
            self.reference = None
        self.bound = bound
        if not bound:
            return
        current = signature(jpeg)
        kind = ("baseline" if self.reference is None else
                "changed" if changed(self.reference,current) else "unchanged")
        with chat.database() as db:
            if not self._valid(db):
                return
            frame = "scene_"+(frame_id or secrets.token_hex(16))
            db.execute("""UPDATE scene_feed SET received=?,phase=?,next_at=NULL,frame=? WHERE chat=?""",
                       (received,"describing" if describe else kind,frame,bound[0]))
        self.frame,self.kind,self.received = frame,kind,received
        self.current = current

    def finish(self, jpeg, delay, description=None, model=None, failed=False):
        from .coordination import emit
        from .phone_viewer import agent_settings, thumbnails_enabled, prepare_phone_image
        if not self.frame:
            return
        tid,owner,_,allow_image = self.bound
        frame,self.frame = self.frame,None
        now = time.time()
        with chat.database() as db:
            row = self._valid(db)
            if not row or row["frame"] != frame:
                return
            phase = "error" if failed else self.kind
            db.execute("UPDATE scene_feed SET phase=?, next_at=? WHERE chat=?",
                       (phase,None if failed else now+delay,tid))
            if self.kind == "unchanged":
                return
            payload = {"frame_id":frame,"received_at":self.received,"capture_time":None,
                       "description":description,"model":model,"thumbnail":False,
                       "description_failed":failed}
            config = agent_settings()
            if allow_image and config and thumbnails_enabled(config):
                preview = prepare_phone_image(jpeg,"image/jpeg",max_dimension=512,include_edges=False)[1]
                db.execute("INSERT INTO scene_preview VALUES(?,?,?,?,?)",(frame,tid,owner,now+1800,preview))
                db.execute("""DELETE FROM scene_preview WHERE chat=? AND rowid NOT IN
                    (SELECT rowid FROM scene_preview WHERE chat=? ORDER BY rowid DESC LIMIT 8)""",(tid,tid))
                payload["thumbnail"] = True
            # Coalesce only changes not yet announced or handed to an agent.
            db.execute("""DELETE FROM coordination_events WHERE chat=? AND source='scene'
                          AND kind='changed' AND notified=0 AND batch IS NULL AND ack=0""",(tid,))
            emit(db,tid,owner,"scene",self.kind,payload,wake=self.kind=="changed")
        self.reference = self.current

    def stopped(self):
        if self.bound:
            with chat.database() as db:
                if self._valid(db):
                    db.execute("""UPDATE scene_feed SET phase='stopped',next_at=NULL
                                  WHERE chat=? AND phase!='error'""",(self.bound[0],))
