"""Clock-driven point simulation on the shared editor grid. No device I/O."""
import argparse
import json
import math
import secrets
import sqlite3
import time

from .shared_plan import _point, _store

STEP_SECONDS = 0.25


def _route(plan, notes, start, target):
    import networkx as nx

    w = plan["width"]
    cells = plan["cells"]
    doors = {tuple(p) for p in plan["doors"]}
    furniture = {(x, y) for n in notes if n["furniture"]
                 for y in range(n["y"], n["y"] + n["height"])
                 for x in range(n["x"], n["x"] + n["width"])}
    graph = nx.Graph()
    for i, room in enumerate(cells):
        x, y = i % w, i // w
        if room <= 0 or (x, y) in furniture:
            continue
        graph.add_node((x, y))
        for prev in ((x - 1, y), (x, y - 1)):
            if prev in graph and (room == cells[prev[1]*w + prev[0]] or prev in doors or (x, y) in doors):
                graph.add_edge(prev, (x, y))
    if tuple(start) not in graph or tuple(target) not in graph:
        return None
    try:
        return nx.astar_path(graph, tuple(start), tuple(target), heuristic=lambda a,b: math.dist(a,b))
    except nx.NetworkXNoPath:
        return None


def _position(nav, now):
    path = nav["path"]
    step = nav.get("stopped_at")
    if step is None:
        step = min(len(path)-1, max(0, int((now-nav["start"])/STEP_SECONDS)))
    return step, path[step]


def navigate(action="status", x=None, y=None, version=None, *, include_path=False, expected_route=None):
    """Use one transaction for competing agents. Never infer a real pose."""
    out = {"simulation": True, "movement_authorized": False, "available": False}
    try:
        with _store() as state:
            p = state["plan"]
            if not p or not p["base"]:
                return dict(out, reason="shared_map_with_base_required")
            out["version"] = state["version"]
            if action not in ("status", "preview", "go", "stop", "reset"):
                return dict(out, reason="invalid_action")
            if action not in ("status", "stop") and version != state["version"]:
                return dict(out, reason="stale_map")
            now = time.time()
            nav = state.get("virtual")
            if expected_route is not None and (not nav or nav.get("route_id") != expected_route):
                return dict(out, reason="route_changed")
            if nav and nav["version"] != state["version"]:
                nav = None
                if action != "reset":
                    return dict(out, reason="map_changed_reset_required")
            if action == "reset":
                state.pop("virtual", None)
                nav = None
            step, pos = _position(nav, now) if nav else (0, p["base"])
            if action in ("preview", "go"):
                if not _point(p, x, y):
                    return dict(out, reason="invalid_goal")
                if nav and "stopped_at" not in nav and step < len(nav["path"])-1:
                    return dict(out, reason="busy_stop_first")
                path = _route(p, state["notes"], pos, [x, y])
                if not path:
                    return dict(out, reason="blocked_or_unreachable", position=pos)
                nav = {"path": path, "start": time.time(), "version": state["version"]}
                step = 0
                if action == "go":
                    nav["route_id"] = secrets.token_hex(12)
                    state["virtual"] = nav
            if action == "stop" and nav and step < len(nav["path"])-1:
                nav["stopped_at"] = step
            path = nav["path"] if nav else [pos]
            remaining = len(path)-1-step
            label = ("preview" if action == "preview" else "idle" if not nav else
                     "arrived" if not remaining else "stopped" if "stopped_at" in nav else "moving")
            heading = None
            if len(path)>1:
                a,b = path[min(step,len(path)-2):min(step,len(path)-2)+2]
                heading = int(math.degrees(math.atan2(b[0]-a[0], a[1]-b[1]))) % 360
            out.update(available=True, state=label, position=pos, goal=path[-1] if nav else None,
                       room_id=p["cells"][pos[1]*p["width"]+pos[0]], heading_deg=heading,
                       remaining_cells=remaining, step=step, step_seconds=STEP_SECONDS)
            if include_path or action == "preview":
                out["path"] = path
            if nav and "route_id" in nav:
                out["route_id"] = nav["route_id"]
            return out
    except (OSError, sqlite3.Error, KeyError, ValueError):
        return dict(out, reason="plan_unavailable")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status","go","preview","stop","reset"])
    parser.add_argument("--x", type=int)
    parser.add_argument("--y", type=int)
    parser.add_argument("--version")
    print(json.dumps(navigate(**vars(parser.parse_args()))))
