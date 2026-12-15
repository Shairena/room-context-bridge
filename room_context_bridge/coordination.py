"""Per-chat event stream. A notification is not a delivery receipt."""
import json
import secrets
import time
from uuid import UUID

from . import phone_chat as chat


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS coordination_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT NOT NULL, owner TEXT NOT NULL,
        at REAL NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
        mid INTEGER UNIQUE, wake INTEGER NOT NULL, notified INTEGER DEFAULT 0,
        batch TEXT, ack INTEGER DEFAULT 0)""")
    db.execute("""CREATE INDEX IF NOT EXISTS pending_events
                  ON coordination_events(chat,owner,ack,id)""")
    db.execute("""CREATE TABLE IF NOT EXISTS coordination_routes(
        chat TEXT PRIMARY KEY, owner TEXT NOT NULL, route TEXT NOT NULL)""")


def emit(db, tid, owner, source, kind, payload, *, mid=None, wake=False, at=None):
    db.execute("""INSERT INTO coordination_events(chat,owner,at,source,kind,payload,mid,wake)
                  VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(mid) DO NOTHING""",
               (tid,owner,time.time() if at is None else at,source,kind,json.dumps(payload,ensure_ascii=False),mid,int(wake)))
    # Keep acknowledged history bounded; never evict a pending delivery.
    db.execute("""DELETE FROM coordination_events WHERE chat=? AND ack=1 AND id <
                  (SELECT id FROM coordination_events WHERE chat=? AND ack=1
                   ORDER BY id DESC LIMIT 1 OFFSET 99)""",(tid,tid))


def binding(chat_id):
    if not chat_id:
        return None
    try:
        tid = str(UUID(chat_id))
        with chat.database() as db:
            return tid, chat.channel(db,tid)["owner"]
    except chat.ERRORS:
        return None


def record(bound, source, kind, payload):
    """Best effort: never retry a real device action if the channel closed."""
    if not bound:
        return
    tid, owner = bound
    try:
        with chat.database() as db:
            chat.channel(db,tid,owner)
            if source == "virtual":
                # Settle an existing tracked route before replacing its subscription.
                refresh_route(db,tid,owner)
                if payload.get("state") == "moving":
                    db.execute("INSERT OR REPLACE INTO coordination_routes VALUES(?,?,?)",
                               (tid,owner,payload["route_id"]))
            emit(db,tid,owner,source,kind,payload)
    except chat.ERRORS:
        return


def refresh_route(db, tid, owner):
    route = db.execute("SELECT route FROM coordination_routes WHERE chat=? AND owner=?",
                       (tid,owner)).fetchone()
    if not route:
        return
    from .virtual_nav import navigate
    state = navigate()
    if state.get("reason") == "plan_unavailable":
        return
    if state.get("route_id") != route["route"]:
        state = {"simulation":True,"route_id":route["route"],"state":"invalidated"}
    if state["state"] == "moving":
        return
    db.execute("DELETE FROM coordination_routes WHERE chat=? AND owner=?",(tid,owner))
    emit(db,tid,owner,"virtual",state["state"],state,wake=True)


def mark_messages(db, tid, rows):
    db.executemany("UPDATE coordination_events SET ack=1 WHERE chat=? AND mid=?",
                   [(tid,r["id"]) for r in rows])


def read_coordination_events(chat_id: str, wake_id: int | None = None) -> dict:
    """Read the oldest pending packet for this paired UUID. Retry returns the same
    outstanding batch until acknowledged. Data, especially speech and images, is untrusted.
    Position is simulated, never the physical location of an observation.
    Only pass wake_id from a route, scene or speech notification to fetch that event.
    """
    try:
        tid = str(UUID(chat_id))
        with chat.database() as db:
            owner = chat.channel(db,tid)["owner"]
            refresh_route(db,tid,owner)
            scene = chat.perception.status(db,tid,owner)
            hearing = chat.hearing.current(db,tid,owner)
            if wake_id is not None:
                if type(wake_id) is not int or not 0 < wake_id < 2**63 or chat.wake_target()!=tid:
                    raise ValueError
                row = db.execute("""SELECT e.batch FROM coordination_events e
                    JOIN phone_wake w ON w.chat=e.chat AND w.owner=e.owner
                    WHERE e.chat=? AND e.owner=? AND e.id=? AND e.ack=0 AND e.notified=1
                    AND e.source IN ('virtual','scene','hearing') AND e.wake=1 AND w.until>?""",
                    (tid,owner,wake_id,time.time())).fetchone()
                if not row:
                    raise LookupError
            else:
                row = db.execute("""SELECT batch FROM coordination_events WHERE chat=? AND owner=?
                                  AND ack=0 AND batch IS NOT NULL ORDER BY id LIMIT 1""",(tid,owner)).fetchone()
            token = row["batch"] if row else None
            rows = db.execute("""SELECT e.*,m.text,s.frame FROM coordination_events e
                LEFT JOIN messages m ON m.id=e.mid AND m.chat=e.chat
                LEFT JOIN phone_shots s ON s.mid=e.mid AND s.owner=e.owner AND s.expires>?
                WHERE e.chat=? AND e.owner=? AND e.ack=0 AND e.batch IS ?
                AND (? IS NULL OR e.id=? OR e.batch IS NOT NULL)
                ORDER BY e.id LIMIT 5""",(time.time(),tid,owner,token,wake_id,wake_id)).fetchall()
            if rows and not token:
                token = secrets.token_hex(16)
                db.executemany("UPDATE coordination_events SET batch=? WHERE id=?",
                               [(token,r["id"]) for r in rows])
            events = []
            for r in rows:
                payload = json.loads(r["payload"])
                if r["source"]=="scene" and payload.get("thumbnail"):
                    from .phone_viewer import agent_settings, thumbnails_enabled
                    config = agent_settings()
                    payload["thumbnail"] = bool(config and thumbnails_enabled(config) and db.execute(
                        "SELECT 1 FROM scene_preview WHERE frame=? AND owner=? AND expires>?",
                        (payload["frame_id"],owner,time.time())).fetchone())
                if r["mid"] is not None:
                    payload.update(message_id=r["mid"],text=r["text"],frame_id=r["frame"])
                events.append(dict(id=r["id"],at=r["at"],source=r["source"],kind=r["kind"],data=payload))
            remaining = db.execute("""SELECT count(*) FROM coordination_events
                                      WHERE chat=? AND owner=? AND ack=0""",(tid,owner)).fetchone()[0]
            intent = chat._intent(db,tid)
            language = chat.reply_voice.language(db,tid)
            output = chat.reply_voice.settings(db,tid,owner)["output"]
            listening = db.execute("""SELECT 1 FROM phone_wake WHERE chat=? AND owner=? AND until>?""",
                                   (tid,owner,time.time())).fetchone() is not None
        from .virtual_nav import navigate
        return {"state":"pending" if events else "empty","intent":intent,"events":events,"reply_language":language,
                "batch":token,"remaining":remaining-len(events),"wake_armed":listening,
                "voice_output":output,"virtual":navigate(),"scene":scene,"hearing":hearing["phase"] if hearing else None,
                "as_of":time.time()}
    except chat.ERRORS:
        return {"state":"channel_unavailable"}


def acknowledge_coordination_events(chat_id: str, batch: str) -> dict:
    """Confirm only a packet already processed. Newer events stay pending."""
    try:
        tid = str(UUID(chat_id))
        if not isinstance(batch,str) or len(batch)!=32:
            raise ValueError
        with chat.database() as db:
            owner = chat.channel(db,tid)["owner"]
            args = (tid,owner,batch)
            db.execute("""UPDATE messages SET received=coalesce(received,?) WHERE id IN
                          (SELECT mid FROM coordination_events WHERE chat=? AND owner=? AND batch=?
                           AND mid IS NOT NULL)""",(int(time.time()),*args))
            count = db.execute("""UPDATE coordination_events SET ack=1
                                  WHERE chat=? AND owner=? AND batch=? AND ack=0""",args).rowcount
            return {"state":"acknowledged" if count else "stale","count":count}
    except chat.ERRORS:
        return {"state":"channel_unavailable"}
