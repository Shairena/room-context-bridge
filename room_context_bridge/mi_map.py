"""Read one foreground Xiaomi Home map. Never send input or persist screen pixels."""
import argparse
import hashlib
import json
import math
import os
import subprocess
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PIL import Image

from .shared_plan import _store


def screen(transport):
    adb = Path(os.environ["LOCALAPPDATA"]) / "Programs/scrcpy-win64-v5.1/adb.exe"

    def run(*args):
        return subprocess.check_output([str(adb), "-t", str(transport), *args], timeout=8,
                                       stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)

    def focused():
        return any(b"com.xiaomi.smarthome/" in line and b"PluginRNActivity" in line
                   for line in run("shell", "dumpsys", "window").splitlines() if b"mCurrentFocus=" in line)

    if transport < 1 or not focused():
        raise ValueError("map_not_foreground")
    raw = run("exec-out", "screencap", "-p")
    if len(raw) > 16_000_000 or not focused():
        raise ValueError("screen_changed")
    with Image.open(BytesIO(raw), formats=["PNG"]) as image:
        if image.width * image.height > 8_000_000:
            raise ValueError("screen_size")
        return image.convert("RGB")


def marker(image, box, radius):
    # The icon in this theme is a near-white disc with a grey rim and one dark tick.
    pix = image.load()
    rays = [(math.cos(i*math.pi/16), math.sin(i*math.pi/16)) for i in range(32)]
    def ring(x,y,r):
        return [pix[round(x+a*r),round(y+b*r)] for a,b in rays]

    def white(rgb):
        return min(rgb) >= 239 and max(rgb)-min(rgb) <= 6

    left, top, right, bottom = box
    candidates = []
    for y in range(top+radius, bottom-radius, 2):
        for x in range(left+radius, right-radius, 2):
            if not white(pix[x,y]) or not all(white(pix[x+i,y+j]) for i,j in
                    ((-10,0),(10,0),(0,10),(0,-10))):
                continue
            if sum(map(white,ring(x,y,15))) < 27:
                continue
            rim = ring(x,y,radius-1)
            score = sum(210 <= min(c) <= 244 and max(c)-min(c)<12 for c in rim)
            if score < 22:
                continue
            if sum(map(white,ring(x,y,radius+2))) > 10:
                continue
            candidates.append((score,x,y))
    if not candidates:
        return None
    _,cx,cy = max(candidates)
    if any(math.hypot(x-cx,y-cy)>radius for _,x,y in candidates):
        return None
    ticks = [(x,y) for y in range(cy-radius,cy+radius+1) for x in range(cx-radius,cx+radius+1)
             if 14 <= math.hypot(x-cx,y-cy) <= 20 and max(pix[x,y])<195
             and max(pix[x,y])-min(pix[x,y])<9]
    bearing = None
    if 2 <= len(ticks) <= 35:
        dx = sum(x-cx for x,y in ticks)/len(ticks)
        dy = sum(y-cy for x,y in ticks)/len(ticks)
        if math.hypot(dx,dy)>13:
            bearing = round(math.degrees(math.atan2(dx,-dy)))%360
    return cx,cy,bearing


def plan_hash(plan):
    return hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()


def locate(image, cfg):
    if list(image.size)!=cfg["size"]:
        return {"available":False,"reason":"screen_size_changed"}
    for x,y in cfg["wall_samples"]:
        if not any(max(abs(a-b) for a,b in zip(image.getpixel((x+i,y+j)),cfg["wall_rgb"]))<=8
                   for i in (-1,0,1) for j in (-1,0,1)):
            return {"available":False,"reason":"map_alignment_unknown"}
    found = marker(image,cfg["box"],23)
    if not found:
        return {"available":False,"reason":"marker_ambiguous_or_missing"}
    x,y,bearing = found
    with _store() as state:
        p = state["original"]
        if not p or plan_hash(p)!=cfg["plan_hash"]:
            return {"available":False,"reason":"plan_changed"}
        col,row = [math.floor((v-o)/cfg["step"]+.5) for v,o in zip((x,y),cfg["origin"])]
        if not (0<=col<p["width"] and 0<=row<p["height"]):
            return {"available":False,"reason":"outside_plan"}
        room_id=p["cells"][row*p["width"]+col]
        room=next((r["name"] for r in p["rooms"] if r["id"]==room_id),None)
    return dict(available=True,screen_xy=[x,y],approx_cell=[col,row],room=room,
                marker_bearing_deg=bearing,heading_deg=None,movement_direction_deg=None,
                time_basis="screen_read",map_freshness="unknown",movement_authorized=False)


def observe(transport, config, samples):
    previous = None
    for i in range(samples):
        if i:
            time.sleep(1)
        frame = screen(transport)
        stamp = datetime.now().astimezone().isoformat()
        result = locate(frame, config)
        result["screen_read_at"] = stamp
        if result["available"]:
            x, y = result["screen_xy"]
            if previous:
                dx, dy = x-previous[0], y-previous[1]
                if math.hypot(dx, dy) >= 6:
                    result["marker_displacement_deg"] = round(math.degrees(math.atan2(dx, -dy))) % 360
                    result["since"] = previous[2]
            previous = (x, y, stamp)
        yield result
        if not result["available"]:
            break


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport",required=True,type=int)
    parser.add_argument("--samples", type=int, choices=range(1, 21), default=1)
    args=parser.parse_args()
    try:
        config=json.loads((Path(os.environ["LOCALAPPDATA"])/"RoomContextBridge"/"mi-map.json").read_text(encoding="utf-8"))
        for result in observe(args.transport, config, args.samples):
            print(json.dumps(result, ensure_ascii=False), flush=True)
    except Exception as exc:
        result={"available":False,"reason":str(exc) if str(exc) in ("map_not_foreground","screen_changed") else "map_read_failed"}
        print(json.dumps(result))
    if not result["available"]:
        raise SystemExit(2)
