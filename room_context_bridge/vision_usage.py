"""Local aggregate counts only. No prompts, captions, frame IDs or pictures."""
import hashlib
import json
import math
import os
import sqlite3
from contextlib import closing
from functools import lru_cache
from io import BytesIO
from pathlib import Path


def _folder():
    return Path(os.environ["LOCALAPPDATA"]) / "RoomContextBridge"


@lru_cache(maxsize=1)
def _encoder():
    import tiktoken
    from tiktoken_ext import openai_public
    import base64

    path = _folder() / "o200k_base.tiktoken"
    digest = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError
    # Use the installed tokenizer pattern, but never let tiktoken fetch a vocabulary.
    from unittest.mock import patch
    with patch.object(openai_public, "load_tiktoken_bpe", return_value={
            base64.b64decode(token): int(rank) for token,rank in
            (line.split() for line in data.splitlines() if line)}):
        return tiktoken.Encoding(**openai_public.o200k_base())


def record(mode, usage=None, text=None, jpeg=None):
    try:
        counts = dict(calls=1, prompt=0, completion=0, missing_usage=0,
                      text_estimate=0, image_estimate=0, missing_text=0)
        if usage is not None:
            if "prompt_tokens" in usage and "completion_tokens" in usage:
                counts.update(prompt=usage["prompt_tokens"], completion=usage["completion_tokens"])
            else:
                counts["missing_usage"] = 1
        if text is not None:
            try:
                counts["text_estimate"] = len(_encoder().encode_ordinary(text))
            except Exception:
                counts["missing_text"] = 1
        if jpeg:
            from PIL import Image
            with Image.open(BytesIO(jpeg)) as image:
                patches = math.ceil(image.width/32) * math.ceil(image.height/32)
                counts["image_estimate"] = math.ceil(patches * 1.2)
        folder = _folder()
        folder.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(folder / "vision_usage.sqlite3", timeout=.5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS totals (mode TEXT PRIMARY KEY, body TEXT)")
            row = db.execute("SELECT body FROM totals WHERE mode=?", (mode,)).fetchone()
            prev = json.loads(row[0])["total"] if row else {}
            total = {k:v+prev.get(k,0) for k,v in counts.items()}
            db.execute("INSERT OR REPLACE INTO totals VALUES (?,?)",
                       (mode,json.dumps(dict(total=total,last=counts))))
    except Exception:
        # Metering must not turn a completed capture into an apparent failure/retry.
        return False
    return True


def summary():
    path = _folder() / "vision_usage.sqlite3"
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.1)) as db:
        return {k:json.loads(v) for k,v in db.execute("SELECT mode,body FROM totals")}


def display():
    try:
        stats = summary()
        q = stats.get("qwen", {})
        def local(values):
            if not values or values["missing_usage"] == values["calls"]:
                return "н/д"
            return f'{values["prompt"]} + {values["completion"]}' + (" (неполно)" if values["missing_usage"] else "")
        lines = [f'Qwen · вход + выход: {local(q.get("last"))}   /   всего: {local(q.get("total"))}']
        combined = 0
        missing = False
        for key,label in (("text","Описание"), ("both","Описание + JPEG"), ("followup","Досмотр")):
            item = stats.get(key)
            if not item:
                continue
            t, last = item["total"], item["last"]
            combined += t["text_estimate"] + t["image_estimate"]
            missing |= bool(t["missing_text"])
            def estimate(v):
                return ("?" if v["missing_text"] else str(v["text_estimate"])) + " + " + str(v["image_estimate"])
            lines.append(f'{label} × {t["calls"]}   ≈ {estimate(last)}   /   всего ≈ {estimate(t)}')
        lines.append(f"Codex · оценка входа MCP: ≈ {combined}" + (" + неизвестный текст" if missing else ""))
        return "\n".join(lines)
    except Exception:
        return "Статистика недоступна"
