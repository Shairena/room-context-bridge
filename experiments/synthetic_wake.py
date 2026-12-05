"""Exercise injection followed by a simulated turn, without a real RPC client."""

import asyncio

from room_context_bridge.app_server_inject import inject_room_update


class SyntheticRPC:
    """In-memory protocol double; it never contacts an app-server or model."""

    def __init__(self):
        self.calls = []
        self.items = []
        self.turn_inputs = []

    async def request(self, method, params):
        self.calls.append((method, params))
        if method == "thread/inject_items":
            self.items.extend(params["items"])
            return {"result": {}}
        if method == "turn/start":
            self.turn_inputs.append(list(self.items))
            return {"result": {"turn": {"id": "synthetic-turn"}}}
        raise ValueError("unexpected_synthetic_method")


async def inject_and_wake(rpc: SyntheticRPC, store, *, stop_event: asyncio.Event,
                          event_name: str, include_image=False, frame_lookup=None):
    """Acknowledge injection first; a wake receipt is not model delivery."""
    if not isinstance(rpc, SyntheticRPC):
        raise TypeError("synthetic_rpc_required")
    if stop_event.is_set():
        return {"state": "stopped"}
    options = {} if frame_lookup is None else {"frame_lookup": frame_lookup}
    result = await inject_room_update(rpc, store, thread_id="synthetic-thread",
                                      session_id="synthetic-session", event_name=event_name,
                                      include_image=include_image, **options)
    if result["state"] != "injected":
        return result
    if stop_event.is_set():
        return {"state": "injected_not_woken", "event_id": result.get("event_id")}
    try:
        response = await rpc.request("turn/start", {"threadId": "synthetic-thread", "input": [
            {"type": "text", "text": "Process synthetic room update.", "text_elements": []}]})
    except Exception:
        return {"state": "wake_unknown", "event_id": result.get("event_id")}
    if isinstance(response, dict) and "error" in response and "result" not in response:
        error = response["error"]
        if (isinstance(error, dict) and type(error.get("code")) is int
                and isinstance(error.get("message"), str)):
            return {"state": "wake_rejected", "event_id": result.get("event_id")}
        return {"state": "wake_unknown", "event_id": result.get("event_id")}
    if (not isinstance(response, dict) or "error" in response or not isinstance(response.get("result"), dict)
            or not isinstance(response["result"].get("turn"), dict)
            or not isinstance(response["result"]["turn"].get("id"), str)
            or not response["result"]["turn"]["id"]):
        return {"state": "wake_unknown", "event_id": result.get("event_id")}
    return {"state": "wake_accepted", "event_id": result.get("event_id")}
