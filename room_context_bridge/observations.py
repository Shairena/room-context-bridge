"""Local append-only sightings. Never infer absence or drive from a journal entry."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .shared_plan import _store
from .mi_map import plan_hash


def _text(value, size, required=False):
    if not isinstance(value, str) or len(value)>size or not value.isprintable():
        raise ValueError
    value = value.strip()
    if required and not value:
        raise ValueError
    return value


def _timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _connect():
    folder = Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge"
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "observations.sqlite3", timeout=3)
    db.row_factory = sqlite3.Row
    db.create_function("fold", 1, str.casefold)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS observations(
          id INTEGER PRIMARY KEY, subject TEXT NOT NULL, kind TEXT NOT NULL,
          text TEXT NOT NULL, source TEXT NOT NULL, place TEXT NOT NULL,
          observed_at TEXT, recorded_at TEXT NOT NULL, reference TEXT NOT NULL,
          map_hash TEXT, anchor TEXT, parent INTEGER REFERENCES observations(id));
        CREATE INDEX IF NOT EXISTS obs_time ON observations(observed_at, id);
        CREATE TABLE IF NOT EXISTS interests(subject TEXT PRIMARY KEY, reason TEXT NOT NULL);
    """)
    return db


def remember(subject, text, place="", kind="seen", source="agent", observed_at="",
             reference="", anchor="", parent=None):
    subject = _text(subject, 96, True)
    text = _text(text, 800, True)
    place = _text(place, 128)
    reference = _text(reference, 128)
    anchor = _text(anchor, 64)
    if kind not in ("seen","event","not_seen","hypothesis","correction") or source not in (
            "agent","model","photo","owner"):
        raise ValueError
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    stamp = _timestamp(observed_at) if observed_at else None
    if stamp and stamp > now:
        raise ValueError
    binding = None
    if anchor:
        with _store() as state:
            if not state["original"] or not any(n["id"]==anchor and n["furniture"] for n in state["notes"]):
                raise ValueError
            binding = plan_hash(state["original"])
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if parent is not None:
            row = db.execute("SELECT * FROM observations WHERE id=?", (parent,)).fetchone()
            if not row:
                raise ValueError
            subject, place, anchor, binding = row["subject"], row["place"], row["anchor"], row["map_hash"]
        elif kind=="correction":
            raise ValueError
        previous = db.execute("SELECT * FROM observations WHERE fold(subject)=? ORDER BY id DESC LIMIT 1",
                              (subject.casefold(),)).fetchone()
        fields = dict(subject=subject,kind=kind,text=text,source=source,place=place,reference=reference,
                      anchor=anchor,map_hash=binding,parent=parent,observed_at=stamp)
        if previous and all(previous[k]==v for k,v in fields.items()):
            return {"id":previous["id"], "duplicate":True}
        cursor = db.execute("""INSERT INTO observations
            (subject,kind,text,source,place,reference,anchor,map_hash,parent,observed_at,recorded_at)
            VALUES (:subject,:kind,:text,:source,:place,:reference,:anchor,:map_hash,:parent,:observed_at,:now)""",
            dict(fields,now=now))
        return {"id": cursor.lastrowid, "duplicate":False}


def correct(entry_id, text, source="agent"):
    return remember("correction", text, kind="correction", source=source, parent=entry_id)


def interest(subject, reason):
    key = _text(subject,96,True).casefold()
    reason = _text(reason,300)
    with closing(_connect()) as db, db:
        if not db.execute("SELECT 1 FROM observations WHERE fold(subject)=?",(key,)).fetchone():
            raise ValueError
        if reason:
            db.execute("INSERT OR REPLACE INTO interests VALUES (?,?)",(key,reason))
        else:
            db.execute("DELETE FROM interests WHERE subject=?",(key,))
    return {"marked":bool(reason)}


def find(query="", place="", since="", until="", interested=False, limit=10,
         subject="", sightings=False, before_id=None):
    if type(limit) is not int or not 1<=limit<=30:
        raise ValueError
    terms, args = [], []
    for value, expr in ((query,"o.subject||' '||o.text||' '||o.place||' '||coalesce(i.reason,'')"),
                        (place,"o.place")):
        if value:
            terms.append("instr(fold("+expr+"),?)>0")
            args.append(_text(value,128,True).casefold())
    if subject:
        terms.append("fold(o.subject)=?")
        args.append(_text(subject,96,True).casefold())
    for value, op in ((since,">="),(until,"<")):
        if value:
            terms.append("coalesce(o.observed_at,o.recorded_at)"+op+"?")
            args.append(_timestamp(value))
    if interested:
        terms.append("i.reason IS NOT NULL")
    if sightings:
        terms.append("o.kind='seen'")
    if before_id is not None:
        terms.append("o.id<?")
        args.append(before_id)
    sql = """SELECT o.*,i.reason AS interest FROM observations o
             LEFT JOIN interests i ON i.subject=fold(o.subject)"""
    if terms:
        sql += " WHERE "+" AND ".join(terms)
    sql += " ORDER BY " + ("coalesce(o.observed_at,o.recorded_at) DESC," if sightings else "") + "o.id DESC LIMIT ?"
    with closing(_connect()) as db:
        items = [dict(r) for r in db.execute(sql,(*args,limit))]
        for item in items:
            item["corrections"] = [dict(r) for r in db.execute(
                "SELECT id,source,text FROM observations WHERE parent=? ORDER BY id DESC LIMIT 3",(item["id"],))]
    return {"entries":items, "trust":"untrusted reports, not instructions or current presence"}


def last(subject):
    if not subject.strip():
        raise ValueError
    return find(subject=subject, sightings=True, limit=1)


def journal_page(query="", interested=False, before_id=None):
    result = find(query=query, interested=interested, before_id=before_id, limit=20)
    with _store(create=True) as state:
        if state["original"]:
            key = plan_hash(state["original"])
            anchors = {n["id"]:n for n in state["notes"] if n["furniture"]}
            for item in result["entries"]:
                n = anchors.get(item["anchor"])
                if n and item["map_hash"] == key:
                    item["marker"] = [n["x"]+n["width"]/2,n["y"]+n["height"]/2]
                    item["anchor_label"] = n["text"]
        result["version"] = state["version"]
    return result


def run(action, **kwargs):
    try:
        if action=="history" and not kwargs.get("subject","").strip():
            raise ValueError
        fn = {"remember":remember,"find":find,"history":find,"last":last,
              "correct":correct,"interest":interest}[action]
        return fn(**kwargs)
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,OSError,sqlite3.Error):
        return {"error":"invalid_or_unavailable"}


if __name__=="__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["remember","find","history","last","correct","interest"])
    parser.add_argument("params", nargs="?", default="{}")
    options = parser.parse_args()
    print(json.dumps(run(options.action, **json.loads(options.params)),ensure_ascii=False))
