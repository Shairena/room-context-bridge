# Room Context Bridge

A local, simulator-first room-state bridge for Codex. The repository currently contains no physical sensor driver. Demo coordinates are synthetic and are labeled as such.

## Requirements

- Python 3.12 or newer
- Windows with the Codex desktop app or Codex CLI for the MCP integration

The MCP Python SDK is pinned to `2.3.0`. That version uses `MCPServer` from `mcp.server` and defaults to the local `stdio` transport when `mcp.run()` is called.

## Install and exercise the simulator

From this directory in PowerShell:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -m room_context_bridge.synthetic --count 6
```

The simulator writes to `%LOCALAPPDATA%\RoomContextBridge\room_state.sqlite3`. It does not erase prior history. Consecutive identical states do not add duplicate events; running the route again appends its changes. Synthetic timestamps advance from the latest stored observation and may be ahead of the wall clock. The current state retains the latest observation time even if its values are unchanged; older observations and conflicting states with the same timestamp are rejected. Use a separate data directory for real observations: the simulator replaces the current state with synthetic data. Do not run simulator instances concurrently against the same database: a route may fail after being partially recorded.

## Connect MCP to Codex manually

Add this to `%USERPROFILE%\.codex\config.toml`, replacing `C:/path/to/room-context-bridge` with the actual absolute project path, then restart the Codex desktop app:

```toml
[mcp_servers.room_context]
command = "C:/path/to/room-context-bridge/.venv/Scripts/python.exe"
args = ["-m", "room_context_bridge.mcp_server"]
cwd = "C:/path/to/room-context-bridge"
```

The server exposes read-only tools: `get_current_state`, `get_room_map`, and `get_movement_history`. The server does not edit chat messages, control a sensor, or accept a database path from tool arguments.

Room maps, locations, and movement history can reveal private information. MCP calls and the optional hook provide selected data to Codex; depending on the configured client and model, that data may be sent to a model provider. Enable those integrations only when that sharing is intended. Local history remains on disk until the user removes it.

## Optional UserPromptSubmit hook

Codex hooks are separate from MCP. `SessionStart` supplies a bounded initial map and pose; `UserPromptSubmit` adds only changed state, including the map only when its fingerprint changes; `SessionEnd` clears the per-session marker. The hook parses the supplied event but does not use or persist prompt text or the conversation transcript; its database access is limited to the application's fixed SQLite path. It does not inject files/images and fails open if no state is available.

To configure it manually, replace `C:/path/to/room-context-bridge` below with the actual absolute project path, merge the event entries into `%USERPROFILE%\.codex\hooks.json` (preserving any existing hooks), and review/trust the hook in Codex before use:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/path/to/room-context-bridge/.venv/Scripts/python.exe\" -m room_context_bridge.hook",
            "additionalContextLimit": 1000
          }
        ]
      }
    ],
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/path/to/room-context-bridge/.venv/Scripts/python.exe\" -m room_context_bridge.hook",
            "additionalContextLimit": 1000
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/path/to/room-context-bridge/.venv/Scripts/python.exe\" -m room_context_bridge.hook"
          }
        ]
      }
    ]
  }
}
```

Do not install the hook automatically. It runs on every matching user prompt after the user trusts it.
To restrict it to one Codex session, append `--session-id SESSION_ID` to each
hook command. Events from other sessions and events carrying `agent_id` or
`agent_type` then produce no room context. Codex shares a session ID with
descendants; not all possible descendant event forms are known to include those
fields, so this is not a guarantee of isolation from every descendant.

## Deliberate limits

- No Valetudo, Xiaomi, or other vacuum integration yet; the first public adapter will be selected from documented, testable interfaces.
- [Valetudo candidate research](docs/valetudo-candidate.md) describes the source format and unresolved adapter boundaries; it is not an implemented driver.
- No phone LiDAR, camera capture, occupancy-grid segmentation, UI, cloud service, navigation, or model-controlled polling.
- Exact state equality is used for deduplication. No movement threshold or token-savings claim is implied; a physical source may need a separately tested noise policy.

## References

- [Codex MCP configuration](https://developers.openai.com/codex/mcp/)
- [Codex hooks](https://developers.openai.com/codex/hooks/)
- [Official MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)
