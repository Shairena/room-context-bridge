# Room Context Bridge

## Coordination Center (Windows)

Run `run-center.cmd` from the checkout with the project virtual environment
and the mobile and navigation extras installed. Speech support is optional.
The window starts offline. Choose a private PC address and a Codex thread
by UUID or from recent chats, then confirm **Начать сеанс**. The pairing
procedure below applies. Only one active pairing per chat is allowed.
The Center uses MCP messaging. Wake, automatic hearing
and scene delivery remain limited to the configured hook UUID.

Select the chat on **Сеанс**, then use **Профиль** to save local defaults
for its UUID. Changes apply at the next launch, not to the connected phone.
Switch by ending the session and picking another saved chat. Profiles are
in the local phone SQLite file, not a security boundary or an MCP allowlist.
The phone still requires pairing. Automatic microphone sampling still needs
explicit consent. A changed camera identity requires a new profile grant.

Optional first turn: after pairing the Center attempts one App Server
resume for the hook chat in a read-only sandbox, with approvals disabled.
It sends only a fixed coordination prompt, never phone text. This can spend
tokens and use configured tools. A busy Desktop writer or incompatible
server can prevent startup; use the copy button in the selected chat only
when no turn was sent. An uncertain submission is never retried. The Stop
hook cannot start a turn on its own. Ending the pairing closes the Center's
own server, not Desktop. It does not undo actions already taken.

Optional camera startup uses the previously authorized HTTPS camera with
local Qwen, without adding originals to the archive or appending the caption
file. Descriptions and permitted thumbnails still enter the local event
queue and may reach Codex. Ollama must already be running with the model
installed. Loading is on demand; shared model eviction is left to Ollama.
Automatic hearing pauses at 256 unacknowledged speech events. This is not
a disk quota for message history, goals or the observation journal.

The PC session shows the current goal, recent decisions and phone messages.
Inspecting the Events tab does not acknowledge the agent's queue. The
Camera and Sound tab embeds the existing viewer. Use Settings for wake,
scene delivery and speech output. The Map tab controls the shared virtual
marker only; the full editor opens on loopback in a browser. Save edits
before ending the session. Journal searches recent local observations.

**Завершить сеанс** cancels this window's capture, hearing, paired server
and tracked virtual movement and closes its map editor listener. It does
not revoke persisted camera grants, stop the Android app or stop Codex itself.
The optional phone_descriptions.txt journal stops appending at 10 MiB.
Move it aside to resume logging; existing entries are not automatically deleted.

## LEGO MINDSTORMS Robot Inventor 51515

Install the `lego` extra, then use **LEGO → Обновить**. Choose a USB data
cable or the outgoing serial COM port of a hub already paired in Windows.
For Bluetooth, check the device assignment in Windows before opening a port.
Discovery lists Bluetooth serial candidates, not arbitrary BLE devices.
The USB filter uses [LEGO 0694:0010](https://github.com/pybricks/pybricksdev/blob/master/pybricksdev/resources/99-pybricksdev.rules).
The reader opens the [serial transport](https://github.com/gpdaniels/spike-prime)
at 115200 baud. It sends no commands, firmware or motor instructions.
Battery and port IDs appear only if the hub streams compatible legacy
[JSON telemetry](https://tuftsceeo.github.io/SPIKE-Web-Interface/ServiceDock_SPIKE.js.html).
An open port alone does not establish hub identity or firmware compatibility.
Disconnect or end the session to release the port. No serial log is written.


## Read-only Mi Home marker

With the matching Mi Home map visible, run
`python -X utf8 -m room_context_bridge.mi_map --transport N` in the activated
environment. Choose the current Android transport ID from `adb devices -l`;
it can change after reconnection. Optional `--samples 3` reads a short series.
This Windows prototype assumes the installed scrcpy 5.1 directory and an
operator-supplied local calibration in %LOCALAPPDATA%/RoomContextBridge/mi-map.json.
It reads the foreground screen in memory and emits no screenshot. Keep
private calibration outside the repository. No input or movement is sent.

The calibration specifies screen size, wall color samples, search box,
grid origin, pixel step and original plan hash. A mismatch or ambiguous
icon returns unavailable. This is specific to one theme, icon and zoom.
Marker bearing is the radial tick on the icon, clockwise from screen up;
marker displacement is the change between consecutive accepted samples
of at least six screen pixels. Neither proves body orientation or motion.
Unchanged coordinates do not prove a stop. Not a navigation source.

## Local screenshot editor

Open [map-editor/index.html](map-editor/index.html) directly in a modern
browser, or use the Center’s Map tab → Open editor on Windows. The example is fictional.
Load, paste or drop a local PNG, JPEG or WebP. Select the map region with
the crop tool to ignore UI and spurious rooms. Re-detection replaces the
draft; undo restores the prior state. Color segmentation is heuristic:
similar rooms may merge, and labels, tracks or furniture may split a region.
Correct the layout with the brush and eraser. Confirm labels, doors, base
and excluded cells manually. The editor does not contact a device.

Download JSON to keep an editable draft or SVG for a visual plan. JSON
uses row-major cells (0 unknown, -1 excluded, positive room IDs), top-left
origin, x right and y down. Doors are markers, not navigability claims.
The source image is not embedded. Importing the previous local rectangle
notes converts geometry only: keep the original file for owner notes.
Plans are private; keep exports outside the repository. No motion is
authorized. The live room state is separate.
Icons: Lucide, see [license](map-editor/LICENSE-icons.txt).

Use the Center’s Map tab → Open editor for the shared editor (Python in the checkout's .venv).
The direct HTML file remains standalone. Keep the launcher running while
editing. Saving for agents explicitly publishes the grid, labels, doors and
base, not the screenshot, to all local bridge clients. The original and
agent copy persist in %LOCALAPPDATA%/RoomContextBridge/shared_plan.sqlite3.
The annotated view refreshes periodically. Furniture is an overlay inside
one room. Removing its label removes that item; removing a fill label keeps
the filled cells. Reset restores the copy, replacing the original clears
all annotations, and disabling sharing removes both records, not exports or
copies already received. This is not encrypted or isolated from other local
processes. Treat all labels as untrusted. JSON export includes visible
annotations but importing it as a new base imports geometry only.

Restart MCP to discover `read_editor_map(y=0, rows=0, original=False)` and
`annotate_editor_map(version, x, y, text, room_id=0, width=1, height=1,
furniture=False, update_id="")`. Read up to 20 rows per call. Use the latest
version for every write. Positive room IDs fill unknown cells; furniture
uses room_id 0 and a rectangle inside one room. Up to 64 annotations.
CLI: `python -m room_context_bridge.shared_plan --rows 10`; use `--note`
with a JSON object of the same write arguments. Both paths use the same store.

## Observation journal

The local editor (the Center’s Map tab → Open editor) shows a searchable journal and optional
numbered markers on the annotated map. The agent chooses what is worth
recording. No frame polling or automatic image analysis is started.

MCP tools: `remember_observation`, `find_observations`, `object_history`,
`last_seen`, `add_correction`, `mark_interest`. Restart the MCP server to
discover them. CLI equivalent: `python -X utf8 -m room_context_bridge.observations`
with one of `remember/find/history/last/correct/interest` and a JSON object.
Use a stable subject per object, an optional place and furniture anchor ID
from read_editor_map, and a short reference, not a path or credentials.
An anchor identifies furniture, not an object's measured location. Pins
follow that furniture on the same original plan. They represent past records
on the current results page, never obstacles or present occupancy.

Source is a claim, not verified identity. Keep corrections separate. A
not_seen report never cancels a sighting. Last seen uses observation time
when supplied, otherwise record time, and includes the latest three linked
corrections. Text search is Unicode case-insensitive substring matching,
not semantic inference. Exact consecutive repeats per subject are suppressed.
Marking interest does not schedule a camera request.

Reports are persistent plaintext in
`%LOCALAPPDATA%/RoomContextBridge/observations.sqlite3`, separate from
the four-frame archive. Only use with trusted local clients: all bridge
clients may read or append reports and could relay them to a provider.
Disabling map sharing or deleting a photo does not delete the journal.
To discard the entire journal, close bridge processes and remove that
database locally. No journal content is included in map exports.

## Virtual navigation (no device access)

Install the extra with `python -m pip install -e ".[navigation]"`.
Open the shared map's annotated view via the Center’s Map tab → Open editor to watch or
select a goal. The editor is optional: an agent can drive the simulation
directly through MCP `virtual_navigation` or the CLI.

1. Call `virtual_navigation(action="status")` for current grid position and
   version. Use `read_editor_map` for the map, doors, notes and furniture.
2. With the current version and integer cell coordinates, call
   `virtual_navigation(action="preview", x=…, y=…, version=…)` for the path
   or `action="go"` to start immediately, without a preview or UI approval.
3. Poll status until arrived. Stop freezes the marker, subsequent go starts
   there. Reset with current version returns it to base. A changed map
   invalidates a run; inspect the revision before resetting. To travel back
   instead of resetting, use go with the map's base coordinates.

CLI: `python -m room_context_bridge.virtual_nav status`, then
`python -m room_context_bridge.virtual_nav go --version VERSION --x X --y Y`.
All callers share one virtual marker. NetworkX A* uses four-neighbor unit
steps on positive cells, blocking furniture. Room transitions require a
door marker on either endpoint. This is a point, not a physical footprint.
Progress is derived from elapsed wall time at 4 cells/s, including while
closed or suspended. No physical commands, camera requests or live pose
updates are generated. Simulation is never proof of traversability.

## Requirements

- Python 3.12 or newer
- Windows with the Codex desktop app or Codex CLI for the MCP integration

The MCP Python SDK is pinned to `2.3.0`. That version uses `MCPServer` from `mcp.server` and defaults to the local `stdio` transport when `mcp.run()` is called. Pillow is used to validate Home Assistant camera images.

## Installation and optional synthetic data

From this directory in PowerShell, install the requirements once:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e ".[mobile,navigation,lego]"
```

The optional synthetic route below **does** write
to the bridge's ordinary local database. Use it only with a separate data
directory when real observations must be preserved.

From this directory in PowerShell:

```powershell
& .\.venv\Scripts\python.exe -m room_context_bridge.synthetic --count 6
```

The simulator writes to `%LOCALAPPDATA%\RoomContextBridge\room_state.sqlite3`. It does not erase prior history. Consecutive identical states do not add duplicate events; running the route again appends its changes. Synthetic timestamps advance from the latest stored observation and may be ahead of the wall clock. The current state retains the latest observation time even if its values are unchanged; older observations and conflicting states with the same timestamp are rejected. Use a separate data directory for real observations: the simulator replaces the current state with synthetic data. Do not run simulator instances concurrently against the same database: a route may fail after being partially recorded.

The synthetic route includes an explicitly designed grid with walls, doorways,
rooms, furniture, dimensions, and a 0.5 m cell size. On initial delivery the
hook shows a text grid, origin at the lower-left outside corner, with x growing
right and y growing up; `@` marks the vacuum's cell, and the original cell
symbol is recorded alongside it. Grid indices start at zero. Subsequent changed
positions include the current observation and, when available, the previous
distinct stored position and its observation time. The previous position is
searched among the last 20 changed states and only within the same map and
source. Repeated identical positions are not added to history, so their most
recent observation time is not necessarily the previous distinct position's
timestamp. If the grid does not fit the hook's context limit, it is omitted
with an explicit marker; `get_room_map` can still return the stored grid.

Older maps with no grid remain valid and are reported as having no supplied
geometry. The grid is a representation of provided data, not a reconstruction
from room names or camera frames. A Home Assistant map image can be converted
only with explicitly supplied calibration and palette, as described below.

## Android IP Webcam to local Ollama

On Windows, start `run-center.cmd` and open Camera and Sound from the installed checkout. Requires
Tkinter and Pillow. No vacuum, browser, MCP setup or Home Assistant is needed.
Use [IP Webcam](https://play.google.com/store/apps/details?id=com.pas.webcam)
on a trusted isolated network. Disable cloud streaming, use dedicated access
credentials and start the phone server manually. Enter its private IPv4:port.
This adapter requests `/shot.jpg` over **unencrypted HTTP** with optional Basic
authentication. Only use it where interception is an acceptable risk.
It does not control the Android app or verify its networking. The endpoint
and authentication must be checked on the actual app version. See the
[setup reference](https://www.home-assistant.io/integrations/android_ip_webcam/)
and [JPEG example](https://www.mgco.jp/mssenglish/PDF/EM/R/emrgp30_b.pdf#page=158)
(accessed 2026-12-12).

Use the single-frame button first. Periodic mode waits the configured seconds
after each completed cycle and stops on failure. Stop also clears the preview;
it cannot retract a previous request or turn off the phone server. The optional
description uses the prepared JPEG and local Ollama at 127.0.0.1:11434 with
`qwen3.5:4b` by default. You can select 2B instead; a successful phone
capture remembers the selection. Treat captions as untrusted. Periodic
observations go to the paired chat only with the scene feed enabled.
For Android IP Camera use the full HTTPS address with port. This selects
`/video/snapshot`; compare the certificate fingerprint on first use.
Password saving is on by default. After a successful frame, Windows Credential
Manager stores the password under a target specific to the address, login
and certificate. Leave the password field empty to reuse it after confirmation.
Unchecking the box deletes the last remembered connection's password, not
older targets. Other processes under your Windows account may access it.
`%LOCALAPPDATA%/RoomContextBridge/phone.json` contains the address, login,
fingerprint, interval and preferences, never the password. Phone window frame
storage is on by default and can be disabled. Agent captures are retained.
When enabled, the unencrypted `phone_frames.sqlite3` in the same folder keeps
four received JPEGs, previews and available descriptions. Disabling storage
does not erase previous records. Receipt time is not exposure time.
The phone archive also exports originals to `Снимки` and UTF-8 captions to
`Описания` under the same local application folder. Matching names use local
receipt time, with fractional seconds for collisions. A missing caption is
marked as such; comparisons append to the matching text. On eviction only
unchanged managed files are removed. Export is not atomic with SQLite:
interruption or locked files may leave extra copies. These files are not encrypted.

The phone viewer separately logs successful Qwen captions by default to
`%LOCALAPPDATA%/RoomContextBridge/phone_descriptions.txt`, including each
comparison result, receipt timestamp, rotation, mode, size and response time.
Use History to open it. This local plaintext log contains no images but may
reveal private details. It persists until manually removed, independently of
frame eviction. Disable logging before a session to skip new log entries.

## Agent phone access

The phone viewer uses 1536 px by default and has a one-off 2048 px button.
The prompt editor saves the detailed prompt locally for subsequent captures
and agent questions. These settings are plaintext; do not enter secrets.

After a successful HTTPS capture with a saved password, the operator can
enable agent snapshots in the viewer. Off by default. This is a persistent
permission for **all** clients of this local MCP server and local CLI, not a
per-agent allowlist. It is bound to the saved endpoint, login and certificate.
Only enable it for trusted clients. Closing the window or stopping periodic
sampling does not revoke access. Uncheck the permission to revoke new calls;
requests already sent cannot be recalled. This is not OS-level isolation.

- `phone_camera_status()` reads local settings only, not live connectivity.
- `describe_phone_view(question="", max_dimension=1536)` requests a real frame,
  optionally at 2048. A single-line question (up to 500 characters) applies
  only to that call. The selected local model receives the JPEG; the caller
  gets untrusted text, not image bytes. The client can forward that text to
  external services. Agent snapshots and their captions share the local
  four-frame archive and exported pairs, not the separate text history.
  Do not repeat uncertain requests automatically.
- `phone_view_with_thumbnail` takes the same arguments but returns the
  description and a JPEG limited to 512 px from the same original. Requires
  the separate thumbnail checkbox (off by default); without it this request
  is refused before capture. The CLI equivalent `--agent-thumbnail` emits
  base64 JPEG in JSON; do not log it. The permission applies to all bridge
  clients. This does not change separate archive-resource permissions.

Restart an existing MCP server to discover the new tools. Alternatively use
`python -m room_context_bridge.phone_viewer --agent-status` or, for **one real
capture**, `python -m room_context_bridge.phone_viewer --agent-view --size 2048`
from the activated local environment. The busy guard is process-local.

### Agent-directed vision and counters

The agent decides what to request. For uncertain tasks call
`describe_phone_view` first. Use the resulting `frame_id` with
`get_phone_thumbnail(frame_id)` only if visual evidence is needed. It returns
the image and ID, not another caption. No capture, latest-frame fallback,
automatic escalation or model request occurs. Only new retained agent
frames bound to the same target qualify, not manual captures. Both permissions
are required at read time. For known visual tasks request text and JPEG together
to avoid a second turn. CLI: `--frame-thumbnail FRAME_ID` (decode the JPEG
locally; never feed the base64 string to a language model as text).

The phone window, MCP `phone_token_usage()` and CLI `--usage` show local
aggregates since installation in `vision_usage.sqlite3`. Qwen prompt and
completion counts are server-reported phone responses, not image-only.
Missing usage is unknown. Agent payload estimates count successful text
blocks (o200k_base) and JPEGs (32 px patches times 1.2, rounded up as an
illustrative assumption). They exclude tool schemas, wrappers, extra turns,
cache, CLI encoding and assistant outputs; they are not Codex billing.
No photo, question, caption or frame ID is stored in this meter. Accounting
is best-effort and does not attest delivery. For text estimates install
`.[tokens]` and place the verified [o200k_base vocabulary](https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken)
in `%LOCALAPPDATA%/RoomContextBridge/o200k_base.tiktoken`. No download
occurs while counting. Without it, text estimates show a question mark.

## Android chat companion (experimental)

Use the Session tab in the Coordination Center. The Codex tab is read-only.
Do not expose it on public networks or forward a router port.

Open the displayed address on your own phone on the same network. The
certificate is self-signed and changes per launch. Verify its SHA-256
fingerprint against the PC before entering a code; if you cannot verify
the certificate, do not pair. The QR contains only the address. Enter the
eight-digit code within five minutes (five attempts, one paired tab).
The session is held in tab session storage. Restart the launcher to pair
again. End the session to shut down the bridge. Do not share the console or codes.

The PC reads stored chat text through Codex app-server. No conversation
database is copied to this project. The display is a subset: five turns per
page, at most 30 text items and 16,000 characters per item, not files,
tool traces or all internal events. Use Android keyboard dictation for
voice input only if you accept your keyboard provider's transcription policy.
For local dictation use the microphone in the MCP tab instead.

### Local reply playback

Text messaging works without speech synthesis. One possible external engine
is [Piper](https://github.com/OHF-Voice/piper1-gpl) (GPL-3.0-or-later).
Neither the engine nor voice weights are bundled or licensed under this
project's MIT license. The current playback adapter uses the Piper CLI.

Candidate voices for separate installation (links to model cards):

| Language | Voice | Model key | Dataset license reported by card |
|---|---|---|---|
| Russian | [Irina](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/ru/ru_RU/irina/medium/MODEL_CARD) | `ru_RU-irina-medium` (preferred if installed) | Unknown |
| Russian | [Denis](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/ru/ru_RU/denis/medium/MODEL_CARD) | `ru_RU-denis-medium` | CC0 |
| English | [LJ](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/en/en_US/ljspeech/medium/MODEL_CARD) | `en_US-ljspeech-medium` | Public domain |
| English | [Bryce](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/en/en_US/bryce/medium/MODEL_CARD) | `en_US-bryce-medium` | Public domain |

These labels refer to recordings, not a license grant for the weights.
Review [Piper's licensing notes](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md)
and the training history before choosing or redistributing a voice.

Optional setup: install the standalone Piper CLI in the launcher's environment
(`python -m pip install piper-tts==1.9.1`). The bridge invokes it as a
separate local process, with text on stdin and WAV on stdout. No cloud
synthesis or automatic voice downloads. Automatic playback is off by default.

From the [voice catalog](https://huggingface.co/rhasspy/piper-voices/tree/58a8b9408e89ae616f72cdef2df05ebce43aa58d)
install each chosen pair of `<key>.onnx` and `<key>.onnx.json` in
`%LOCALAPPDATA%/RoomContextBridge/piper/<key>/` alongside its MODEL_CARD.
In the paired MCP inbox, use the speaker in the top bar to preview and
save a voice, volume and speed per chat. The agent receives a preferred reply_language,
not an automatic translation. Tap a speaker on an agent message to play
or stop it on this phone. Switching chats or starting dictation stops
playback. The volume slider scales generated audio, not system volume.

Without a saved playback override, pairing starts in manual mode. The owner can allow
short agent replies on the handheld phone or the saved HTTPS camera phone
([Android IP Camera two-way audio](https://github.com/DigitallyRefined/android-ip-camera)).
Keep the paired inbox open and visible. A new send_phone_message with
speak=true requests playback for up to 500 characters. Queued speech expires
after 45 seconds. The selected recipient is never replaced with a different
speaker. Text remains available even if the browser blocks audio or delivery
fails. No automatic replay. The mobile stop button cancels playback or
stops sending more PCM; already buffered sound may still play.

Automatic hearing skips samples overlapping estimated playback windows
and a short tail. This is half-duplex suppression, not acoustic echo
cancellation or voice interruption. Network delays, device buffering or
separate manual microphone requests may still cause feedback.

### Local voice input

Install the optional dependencies with `python -m pip install -e ".[mobile,voice]"`.
Place model.bin, config.json, tokenizer.json and vocabulary.txt for each
installed model under `%LOCALAPPDATA%/RoomContextBridge/` and restart the launcher:

- [Whisper Medium](https://huggingface.co/Systran/faster-whisper-medium/tree/08e178d48790749d25932bbc082711ddcfdfbc4f) in `whisper-medium`: preferred CUDA worker, int8/float16.
- [Whisper Small](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120) in `whisper-small`: CPU fallback, int8.

The worker uses CUDA libraries from the local Ollama cuda_v12 directory
when present, without starting Ollama. Medium loads on first use and stays
warm for five idle minutes by default (profile: 1/5/15/30). If unavailable, failed or
timed out (50 seconds), the same audio goes to Small when installed.
Following a GPU error with Small available, the next GPU attempt is on
the first recording after 60 seconds. Silence does not trigger a retry.
No automatic model downloads. The microphone appears only for paired MCP
sessions with local weights and the speech package installed.

Tap the microphone to record up to 60 seconds, then stop to transcribe.
The browser converts audio to 16 kHz mono PCM and posts it over the paired
HTTPS connection. Russian recognition runs on the PC. The phone shows
the model and device used for each transcription.
If microphone access fails, select a short browser-decodable recording
instead (up to 8 MiB). No audio archive is created. Cancelling during
recognition discards the result but cannot retract audio already received
by the PC. Review the draft and send it explicitly to share text with the agent.

### Agent inbox (MCP)

Use the handheld phone, not necessarily the camera phone. In MCP mode the
Codex tab is read-only. The other tab shows the last 50 local messages for
the selected UUID, refreshed every 2.5 seconds while open. Pairing enables
the selected channels for local agents; use one launcher at a time.
Messages persist across launches in
`%LOCALAPPDATA%/RoomContextBridge/phone-chat.sqlite3`, not in the Git tree.
This is not encrypted storage. The UUID routes messages, not an access
boundary between local agents running as the same Windows account.

### Coordination: current activity

For an active MCP chat, `coordination_state(chat_id, history_limit=0)` returns
the current intent and unread count without consuming messages. Request up
to 20 recent changes explicitly. `set_coordination_goal(chat_id, goal,
expected_revision, reason=None)` stores the agent's wording locally in the
same SQLite file. Use the revision in the returned intent, initially zero.
An empty goal clears it. An unchanged goal creates no record; a stale edit
cannot replace a newer goal. The optional reason belongs to the change,
not to individual messages. There is no automatic conversation summary.

The paired phone shows the current goal and activity mode. MCP inbox, wait and wake
responses include the last saved intent for that UUID, even after re-pairing.
It is a reminder, not a Codex task, permission or instruction to resume
movement. Disconnecting suspends access without deleting history.

Reload the room_context MCP server after updating. With the selected UUID,
use `wait_for_phone_message(chat_id, timeout_seconds=30)` for up to 45 seconds
per call, or `read_phone_messages(chat_id)` to check the queue. Both fetch
up to five incoming texts and mark them received by the tool, not understood
or answered. Use `after_id` for recovery. Reply with
`send_phone_message(chat_id, text, message_key)`; use a new key for each
new message. The waiting indicator refers to an active wait, not a daemon.
An optional trusted synchronous Stop hook (`room_context_bridge.phone_stop`,
timeout 1860 seconds) can continue an existing turn only for the UUID
specified both as its argument and in the local phone-wake.txt file beside
the inbox. Enable waiting on the paired phone before the turn ends.
Each Stop waits for up to 30 minutes, even with the screen off. New unread
phone posts, tracked virtual route endings, opted-in scene changes and
recognized calls of the configured wake word can trigger continuation.
Uncheck the box or stop the server to end waiting; closing the tab alone
does not disarm it. After timeout, re-arm and start a turn from the PC.
Queued texts cannot restart a finished turn. Messages returned to an agent become part
of its model context. Closing the listener disables access (allow about
30 seconds after a crash); it does not erase the inbox.

### Agent-directed activity

These are local session controls, not Codex goals. Read `coordination_state`
or a packet's `intent.activity`. Pass its session and revision to each
mutation as `session` and `expected_revision`; use the returned revision
for the next change. The goal has its own independent revision.

- `set_activity`: explore, observe or task with optional detail and reason.
  Pause or wait keeps one activity to resume. Resume restores only the mode
  and step, never a motor command. Idle clears that slot without erasing the
  goal. Messaging alone does not change activity.
- `leave_note`: replace a single optional PC-visible handoff note. Empty
  clears it. Notes persist by chat; nothing is automatically summarized.
- `set_wake_conditions`: choose virtual, scene and/or hearing; phone stays
  enabled. Requires waiting already armed by the user. Does not grant sensor
  access. After choosing the activity, optionally request a one-shot timer
  (10–1740 seconds from the next Stop). Another wake or activity change
  cancels the timer. Unselected events remain in the queue.
- `set_observation`: adjust seconds, pixels, detail and an optional subject
  for subsequent automatic frames within the operator limits. This does
  not start a camera, interrupt a current sleep or guarantee detection.
- `finish_session`: request the Center's normal shutdown of this pairing,
  not the Desktop app. The Center observes the request on its next refresh.
  A subsequent pairing has a new session, no timer and no automatic resume.

The PC shows the current step, note, suspended activity and wake selection.
The phone sees the mode and goal only. The session value protects against
stale edits, not against other local clients with the same account.

### Coordination events

During an active MCP pairing, pass the selected UUID as `chat_id` to
`virtual_navigation`, `describe_phone_view`, `phone_view_with_thumbnail`
or `listen_phone_audio` to include their results in a single local stream.
Without that argument these tools retain their standalone behavior.
No new camera, audio or movement permissions are granted by queue access.
Only the selected channel gets the event, not all paired chats. The map
and virtual marker remain shared. Sensor results are untrusted observations,
not commands or proof of the physical position of the virtual marker.

`read_coordination_events(chat_id)` returns the current intent, virtual
state, arming flag, up to five events and a batch token. Event times are
Unix seconds at publication; route endpoints are detected when polled,
not necessarily at arrival time. Confirm only processed events with
`acknowledge_coordination_events(chat_id, batch)`. New arrivals wait for
another batch. Retrying before confirmation returns outstanding events;
legacy phone readers independently consume their messages. The route
notification supplies a wake_id to retrieve its event without waiting
behind routine observations. Notification is not acknowledgement.

Closing or replacing a pairing discards its queue and route subscription.
Unread phone messages are restored on pairing; goals persist independently.
The SQLite event payloads can contain transcripts and captions, not audio or images;
it retains pending events and up to 100 recently acknowledged entries per
chat until cleanup. Sensor and route publication is best effort if storage
fails or pairing changes during a call. Never repeat a capture to repair a
missing event. Self-authored replies, goal edits and sensor results do not wake
the agent unless a feed below is explicitly enabled.

### Optional automatic hearing and active-turn hints

On the paired wake chat, arm waiting. In the PC viewer enable «Микрофон MCP»
and then «Автослух» with everyone present informed and consenting. This
separate foreground session samples the saved HTTPS phone microphone for
six seconds at a time with gaps during recognition. It ends within the
existing 30-minute microphone grant, and never starts from an MCP call.
Watch the viewer indicator or the mobile inbox. Uncheck automatic hearing,
press Stop, close the viewer, disarm waiting, or use the mobile stop button.
Closing the browser tab alone is not a stop. A running CPU inference may
finish after cancellation, but its result is discarded.

Local Whisper transcripts (not audio) enter the selected chat's SQLite
queue. Ordinary speech does not wake the agent. A separate word (default
«Агент», customizable in `%LOCALAPPDATA%/RoomContextBridge/wake-word.txt`
as one word of 2–32 letters)
can trigger a notice at most once in 30 seconds; recognition can miss or
misidentify it. This is not speaker identification or authorization.
Disabling clears automatic speech events, not already delivered context.
There is no audio playback or automatic execution of spoken commands.

The same scoped phone_stop command can also be registered for PostToolUse
(5 second timeout) and Interrupt (3 seconds). Review each in Codex before
use. While waiting is armed, PostToolUse emits a fixed additionalContext
hint only for new wake-eligible events, at most once per 10 seconds. It
does not pass through transcripts, tool results or messages and does not
acknowledge delivery. Stop remains a fallback for unprocessed events.

### One-shot capture from the paired phone

Enable agent snapshots in Camera and Sound. After pairing, enable «Снимай»
in Settings for this session. A tap requests one fresh frame from the
configured camera, independently of periodic capture. The first receipt
means the PC has received and decoded it, not that the model has replied.
The phone inbox gets the timestamp and untrusted model caption (or an
unavailable marker). An optional preview is kept independently of the
four-frame archive for up to 30 minutes, eight previews or session end.
It requires the separate thumbnail grant. Original image storage follows
the camera viewer's archive preference. No automatic retries.

### Periodic scene feed

In the paired MCP inbox of the configured wake chat, enable «Автокадры агенту».
This does not turn on the camera. Run periodic HTTPS snapshots in the PC phone
viewer with agent access allowed. Enable local Qwen descriptions if wanted.
The phone shows PC receipt time and the next scheduled request, not exposure
time. Keep «Ожидание в Codex» enabled for Stop notifications. Other chats,
manual snapshots and offline comparisons do not publish to this feed.

The first frame per run establishes a baseline without waking Codex. Compare
64x48 RGB samples to the last significant scene: mean absolute channel change
of 18/255 or more, or at least 6% of pixels with grayscale difference above
35/255. These are heuristics, not object recognition. Lighting or camera motion
can trigger them. Similar frames update freshness only; Qwen still runs if
selected in the viewer. Unannounced, unclaimed changes are coalesced; scene
wakes are separated by at least 30 seconds. The hook cannot revive a finished turn.

The feed stores captions and, if separately allowed, up to eight 512px
previews in the local phone SQLite database, even if the viewer's original
archive is off. Preview access expires after 30 minutes or session expiry.
Use get_phone_thumbnail with the exact scene frame_id. Disabling the feed
clears queued scene events and previews, not material already delivered.
Closing the browser tab alone does not stop the feed. Stop the viewer to
stop new frames; end the mobile session to disconnect.

## Connect the agent profile

After an editable install on Windows with the navigation extra, run
`connect-codex.cmd` from this checkout, then restart Codex. The script
registers a user-level stdio server with the Codex CLI, leaving existing
`room_context` entries alone. Only use it on a trusted account: other agents
using this configuration can read the shared map and journal, append notes,
run simulations and request real phone captures subject to the viewer's
permissions. The server supplies tool instructions and the default prompt.
It exposes no physical movement, ADB, raw archive or vacuum refresh tools.
It does not start a background agent or a mobile listener. Disconnect with
`codex mcp remove room_context`. The full profile below is an alternative,
not an additional step.

## Connect MCP to Codex manually

Add this to `%USERPROFILE%\.codex\config.toml`, replacing `C:/path/to/room-context-bridge` with the actual absolute project path, then restart the Codex desktop app:

```toml
[mcp_servers.room_context]
command = "C:/path/to/room-context-bridge/.venv/Scripts/python.exe"
args = ["-m", "room_context_bridge.mcp_server"]
cwd = "C:/path/to/room-context-bridge"
```

The server exposes `get_current_state`, `get_room_map`, `get_movement_history`, `get_vacuum_observation`, `get_vacuum_map_image`, `refresh_vacuum_state`, and `get_synthetic_camera_event`. Only `refresh_vacuum_state` writes the local room-state database; no tool sends movement commands, edits chat messages, or accepts a database path from tool arguments.

## Read a vacuum on demand

`get_vacuum_observation` is a separate read-only MCP tool. It is disabled until
the user configures a source in the MCP server's environment; the tool itself
does not accept an address or credential. It does not replace the simulator's
stored state or automatically update the hook. Vacuum maps and locations are
private: calling the tool gives the selected data to the configured Codex
client and possibly its model provider.

For a Valetudo device, set `ROOM_CONTEXT_VACUUM_SOURCE=valetudo` and
`ROOM_CONTEXT_VALETUDO_URL` to its explicitly configured HTTP(S) base URL.
The source performs only `GET /api/v2/robot/state/map`, without proxy use or
redirects. It accepts map schema version 2 and a response up to 5 MiB. Calling
the tool with `include_map=true` includes validated compressed floor, wall and
segment layers. Map origin is top-left; position and size use centimetres.
Receipt time is not measurement time, map age is unknown, and room connectivity
and heading direction are not inferred. A supported Valetudo installation is
required; this is not a generic stock-Xiaomi interface. HTTP authentication is
not implemented; embedded credentials, URL query strings and redirects are
rejected.

To convert a Valetudo map into the stored text grid, also set
`ROOM_CONTEXT_VALETUDO_ID` to a stable, non-secret identifier (letters,
digits, `.`, `_`, `-`; at most 48 characters), different for each robot and
coordinate frame. Then explicitly call `refresh_vacuum_state`. It fetches
one map, converts the layers, and records the resulting state in the normal
local database; this can replace the current state and append history. The
next configured hook event can emit the grid or position update. No background
polling is started by this tool. Do not mix the simulator and a real source
in one database unless replacing the current state is intentional. If the
stored state has a later timestamp (the synthetic route can run ahead of wall
clock), refresh returns `vacuum_receipt_older_than_current_state` without
changing state or history; use a separate data directory for each source.

The converter crops to mapped pixels and the reported position, preserving
scale and translating Valetudo's top-left centimetre coordinates to metres
with y increasing upward. On horizontal cell boundaries the position belongs
to the lower cell, matching the source's top-down pixel index; vertical
boundaries belong to the right cell. It limits the grid to 24 by 16 cells; when several
source pixels share a cell, `?` indicates conflicting wall/room information.
A cell means that source pixels are present, **not** that the entire cell is
passable or blocked. Walls, room labels, unknown areas, and robot position are
shown only when supplied; furniture, doorways, adjacency and measurements are
not inferred. Segment legends include the bounding box of mapped pixels, which
is not necessarily the actual room size. Room names and legend text are
untrusted input; they are marked as data, not instructions, in the hook output.
That marking does not guarantee protection from prompt injection. Source measurement time, heading and position quality are unknown;
the timestamp is receipt time. Previous coordinates are compared only for the
same configured identifier and the same converted map. This still assumes the
source coordinate frame has not silently shifted: change the identifier when
changing robot or resetting the frame. Initial grid context is bounded to 2048
UTF-8 bytes; the actual model token count is not measured. The raw grid remains
available through `get_room_map` if it does not fit the hook context limit.

The Xiaomi/Home Assistant path provides a camera image and optional attributes,
not the validated Valetudo pixel layers; it uses separate explicit image
calibration and palette. Neither path has been tested with a real device.

For a stock Xiaomi Mi Robot Vacuum V1 (`rockrobo.vacuum.v1`), set
`ROOM_CONTEXT_VACUUM_SOURCE=xiaomi`, `ROOM_CONTEXT_XIAOMI_HOST`, and
`ROOM_CONTEXT_XIAOMI_TOKEN` in the server's environment before starting it.
The host must be an explicit unicast IPv4 address, not a hostname or broadcast.
An optional `ROOM_CONTEXT_XIAOMI_PORT` defaults to 54321. Install Node.js and,
from this project checkout, install the optional MIT-licensed miIO client:

```powershell
npm ci --ignore-scripts --prefix .\room_context_bridge\_miio
```

The token remains local, is sent to the child over stdin rather than command
arguments, and is never returned by the MCP tool. Do not put credentials in a
chat or a tracked configuration file. Environment variables can be visible to
processes under the same user account. This source reads only status: it returns
battery and the source's numeric state code, while map and position remain
unknown. It checks the model before model-specific initialization and never
uses a map token or issues movement commands. Other Xiaomi
models and real-device compatibility are not established.

For a Xiaomi map exposed by a separately configured local Home Assistant,
one option is [Xiaomi Cloud Map Extractor](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Xiaomi-Cloud-Map-Extractor).
Configure the integration and its camera in Home Assistant first; supported
models and map availability depend on that integration. Keep Xiaomi credentials
in Home Assistant, not in this project or a chat. To expose position and room
details, configure its optional `vacuum_position`, `rooms`, and `is_empty`
attributes; otherwise those fields remain unknown. Set these environment
variables for the MCP server process:

- `ROOM_CONTEXT_VACUUM_SOURCE=home_assistant`
- `ROOM_CONTEXT_HA_URL`: the Home Assistant origin, without a path or query
- `ROOM_CONTEXT_HA_ENTITY`: the selected camera, for example `camera.vacuum_map`
- `ROOM_CONTEXT_HA_TOKEN`: a Home Assistant long-lived access token

Use HTTPS for Home Assistant: plain HTTP is accepted only for loopback
addresses, for example an SSH tunnel or the local simulator. Do not put tokens
in chat or tracked files. The bridge sends the token in the Authorization
header only, disables proxies and redirects, and reads only the selected
camera. The tool does not accept connection settings or credentials as
arguments. `get_vacuum_observation(include_map=true)` returns available
position and room attributes; `get_vacuum_map_image` explicitly retrieves
the camera's single-frame PNG or JPEG image, limited to 5 MiB and 16 million
pixels and checked by decoding before return. Either operation can expose private map data
to the configured client and its model provider. A Home Assistant update time
is not a measurement timestamp; position units, frame, heading direction,
connectivity and freshness are unknown. Missing fields are not inferred.
The camera image may be cached, and neither tool updates the stored room state
or hook. This path has only been checked against a synthetic Home Assistant.
The HA reader's five-second socket timeout is not a total response deadline:
a synthetic slow-response probe exceeded five seconds while continuing to
receive bytes. A slow source can therefore delay refresh and stopping the
bridge longer than five seconds.

For `refresh_vacuum_state` to convert a Home Assistant image into the stored
grid, additionally set `ROOM_CONTEXT_HA_ID` to a stable non-secret identifier
for this device and coordinate frame, and set `ROOM_CONTEXT_HA_GRID_SETTINGS`
to a JSON object with explicit calibration, palette and position transform.
For example, the following values are **synthetic only**, not a Xiaomi preset:

```json
{
  "calibration": {
    "pixels_per_meter": 2, "cell_size_m": 0.5,
    "origin_px_x": 0, "origin_px_y": 0,
    "origin_x_m": 0, "origin_y_m": 0
  },
  "palette": {
    "wall": [[0, 0, 0]], "floor": [[255, 255, 255]], "tolerance": 0
  },
  "width_cells": 4, "height_cells": 4,
  "pose_to_m": [0.01, 0, 0, 0, -0.01, 2]
}
```

The image pixel origin is the top-left corner of the requested grid rectangle;
the metric origin is its bottom-left corner, with y increasing upward.
On a horizontal pixel boundary the point belongs to the lower grid cell;
the image's top and left edges are included, and bottom and right are excluded.
`pixels_per_meter * cell_size_m` must be a whole number of pixels. The six
`pose_to_m` coefficients map an explicitly calibrated source position `(x,y)`
to `(a*x+b*y+c, d*x+e*y+f)` metres. These values, the palette and the image
orientation must be provided for the actual installation; the bridge does not
derive them from a photograph or assume Home Assistant's coordinate units.
Without valid settings or a reported position, refresh fails without changing
the stored state. Unknown colors, transparency, mixed cells and image areas
outside the calibrated rectangle remain `?`; the grid is approximate and must
not be used for navigation. User overrides currently create an in-memory copy;
they are not persisted or reapplied across refreshes.
To bound work, the converter caches recent color classifications and rejects
images that would exceed two million palette-entry comparisons; the limit is a
working setting, not a measured guarantee for all maps.

State and image are obtained in separate reads and may not be simultaneous;
their source measurement times and freshness remain unknown. The hook labels
`@` as a separately read position, not a confirmed position in the image. A successful
explicit refresh replaces the current local state and can append history, but
does not start background polling or cause a phone-camera capture. Saved image
bytes are not retained by the converter; its hash is an integrity reference,
not a copy. A moving icon, changed colors, or JPEG artifacts can alter the grid
and cause the full map to be emitted again; overlays are not silently erased.
Real Xiaomi/Home Assistant compatibility is not established.

## Synthetic Camera Events

For simulator-only experiments, explicitly set `ROOM_CONTEXT_CAMERA_SOURCE=synthetic`
in the MCP server environment. A successful `refresh_vacuum_state` can queue a
generated frame for a reported coordinate change, a known robot-heading change
of 15 degrees relative to the previous queued frame, or an explicit transition
from `moving` to `stopped`. The turn threshold is a working value: set
`ROOM_CONTEXT_SYNTHETIC_TURN_DEGREES` to a number greater than 0 and at most
180 to change it. Smaller turns accumulate relative to the last queued capture
request with known heading, even if that request later fails. Unknown heading,
lost position, a changed coordinate frame, or recording a state with the camera
queue disabled resets the reference. Heading change is only a proxy for camera turn if the
phone is rigidly mounted; it is not a measured physical camera angle.

With the synthetic camera queue enabled, optionally set
`ROOM_CONTEXT_TURN_ANGLE=valetudo_degrees` for Valetudo's robot angle, or
`ROOM_CONTEXT_TURN_ANGLE=ha_degrees` **only** after verifying that the chosen
Home Assistant integration reports `vacuum_position.a` in degrees with a
stable reference. Leave it unset otherwise. A mismatched setting rejects
refresh before fetching a map. This uses the existing map/state read, not
an additional request or a robot command. Missing angles reset the reference;
HA values outside -360 to 360 are ignored. A shortest circular difference
does not identify turn direction, absolute camera heading or a full rotation
between samples. The raw `source_angle_deg` becomes part of state and history,
so even smaller changes can produce state updates without an image.
Source differences are compared in degrees. Upgrading from a build that
stored source angles in radians starts a new baseline on the next reading.
Neither integration supplies a verified moving/stopped signal here.

The [Home Assistant vacuum activity](https://contributors.home-assistant.io/core/entities/vacuum/)
and [Valetudo status](https://github.com/Hypfer/Valetudo/blob/master/backend/lib/entities/state/attributes/StatusStateAttribute.js)
describe operating modes, not a measured zero wheel speed. The bridge reads
the HA map camera, not a separate vacuum entity. The examined
[Xiaomi map extractor](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Xiaomi-Cloud-Map-Extractor/blob/master/custom_components/xiaomi_cloud_map_extractor/camera.py)
provides a position but no verified motion transition in its map attributes
(sources reviewed 2026-12-12). A pause or stop command does not trigger a frame.

The first observation establishes a baseline. A stop fires once on a reported
`moving` to `stopped` transition, with no intentional delay; repeated `stopped`
or a transition from `unknown` does not fire. This is source-reported state,
not proof that a physical robot has stopped. A source must not infer it merely
from unchanged coordinates or from a stop command alone. Simultaneous causes
are combined into one event. An explicitly supplied motion state is part of
the stored robot state and history even when the camera queue is disabled.
Map-only changes, including a possible new room, do not trigger a frame yet.
When coordinates differ across changed or unknown frames, the position reason
is unverified; a stop can still request a frame with unknown spatial alignment.
Lost position remains unavailable. Equal numbers alone do not prove the device
did not move. Event reasons and state are committed in one SQLite transaction;
older events without recorded reasons report `unknown`.
For Home Assistant, the state stores a SHA-256 identifier of the configured
position transform, not its coefficients. It is exposed with map data and is
not a secret or an anonymization guarantee. Older states without the identifier
cannot establish frame compatibility for camera events. Numerically equivalent
integer and floating-point coefficients can produce different identifiers, so
changing their representation may conservatively suppress a frame.

The event simulator creates a small generated image and records event status and
times, not the generated image bytes. New events do not compute or deliver
image contours. Historical edge data, if present, remain in the local database
until explicitly removed; the hook and event retrieval tool do not expose them.
Removing `ROOM_CONTEXT_CAMERA_SOURCE` stops new events, but does not erase
previous events or prevent a configured hook from delivering them.

For a separate phone-source simulation, set
`ROOM_CONTEXT_CAMERA_SOURCE=simulated_phone`. It generates a synthetic drawing
from the event request ID, independently of robot coordinates. No phone or
phone camera is contacted. This flag does not simulate the separate vacuum map:
`refresh_vacuum_state` still contacts the configured Valetudo or Home Assistant
source, including the Home Assistant map camera endpoint. Simulator tests must
use a synthetic loopback map source and a separate temporary database.
The queue retains which synthetic renderer belongs to each
event, so existing `synthetic` events keep their previous reconstruction path.
The default simulated-phone exchange matches each in-memory reply against both
the triggering event ID and a fresh request nonce before image preparation.
This detects mismatched replies in the simulator, not an authenticated sender,
physical capture, capture time, or camera alignment. It is not a network or
Android implementation. The legacy `capture_phone` bytes callback remains
supported for tests and does not verify response correlation. The exchange is
synchronous and has no enforced timeout; a real phone transport still needs
explicit pairing, encryption, authentication, deadlines and user permission.
The simulated phone frame goes through the in-memory JPEG/PNG preparation
helper described below; neither input frame nor prepared JPEG is retained in the
event database.

`get_synthetic_camera_view` is an explicit, synthetic-only geometry tool. It
accepts a fictional camera position, yaw, horizontal field-of-view angle and
display range supplied by the caller; missing values return unknown and an
invalid supplied value is rejected even when another value is missing. It never
reads the current room state. Its fixed synthetic base map and separate overlay
have matching rows; `@` marks the fictional camera cell and `+` marks cell
centers inside the sector. Yaw zero points along +x and positive yaw rotates
counterclockwise; cell boundaries are half-open on represented numeric values.
The range is a drawing limit, not an estimated camera range. Walls and occlusion
are not computed, sector boundaries are approximate, and no physical pose,
frame alignment, visibility or navigational safety is established. The tool is disabled unless
the simulated-phone source is explicitly enabled; no overlay is sent automatically.
Integers that cannot be represented exactly as floating-point values are rejected.
Grids whose cell centers collapse onto their boundaries at floating-point
precision are also rejected.

For a separate synthetic stream experiment, the MCP tools
`capture_simulated_stream_frame`, `get_latest_simulated_stream_frame` and
`get_simulated_stream_original` generate a new frame, read the latest one
without generating, or retrieve its retained generated PNG or JPEG by frame ID. They
are enabled only when `ROOM_CONTEXT_CAMERA_SOURCE=simulated_phone`; no real
camera or network is accessed. By default four frames are retained in process
memory, not on disk; restarting the server loses them. The generated image is
not a phone original, and receipt age does not establish a physical capture
time or pose. No real stream is implemented here.
`start_simulated_stream` explicitly starts a periodic synthetic sampler;
`stop_simulated_stream` requests stop, and `get_simulated_stream_status`
reports `running`, `stopping`, `stopped` or a generic `error`. Nothing starts
at import. The first frame is generated immediately, then each interval starts
after the previous capture completes; busy captures are skipped, not queued.
The requested interval defaults to 30 seconds, with a working minimum of 0.1
second to avoid a busy loop, and the in-memory frame limit is configurable from
1 to 16. Stopping cannot cancel a capture already running; status remains
`stopping` until it finishes. Changing the configured source stops further
periodic captures when the worker checks it on the next cycle. An existing
in-flight synthetic capture may finish. There is still no real stream, phone,
or connected real-photo archive; local vision analysis is separately opt-in.
Setting `ROOM_CONTEXT_SIMULATED_STREAM_IMAGES=disabled` suppresses images from
these three tools, the synthetic phone-frame and reconstruction tools, and
the synthetic frame resources. Text and synthetic capture remain available.
It does not affect the separate Home Assistant map-image tool or remove
retained data. Unknown values also suppress these image blocks.

The MCP resource `room-context://synthetic/document` provides a fresh text
snapshot of retained generated-frame IDs and, when images are enabled, MCP
resource references to their generated PNG or JPEG originals. It requires the simulated phone
source. Room state is excluded unless
`ROOM_CONTEXT_SIMULATED_DOCUMENT_STATE=enabled` is explicitly set; that option
reads the configured local state database, which may contain real room data
even when the phone source is synthetic. State and frame catalog are read
separately, not as a synchronized observation. A caller may use
`describe_simulated_stream_frame` to save a short description for a retained
frame. The description is an unverified, untrusted caller claim: the server
does not generate it or establish that a model viewed the frame. Descriptions
are limited to 256 UTF-8 bytes and are removed with their frames. The document
lists the description and a JPEG preview resource; `include_image=false` on
the latest or capture tool returns text and the preview resource without image
bytes. These are MCP resources, not local file links: client support and
refresh behavior vary. A client must re-read the document without serving a
cached copy for current entries. Expired frame references fail when the server
is contacted, but already returned or cached data cannot be revoked. Disabling
images prevents subsequent resource reads, not an already in-flight read or a
client's existing cache. The switch does not control unrelated image tools.

For an explicitly configured synthetic-only vision experiment,
`analyze_simulated_stream_frame` sends one retained JPEG preview to an
OpenAI-compatible local API and saves the returned description with that same
frame. It requires `ROOM_CONTEXT_CAMERA_SOURCE=simulated_phone`,
`ROOM_CONTEXT_SYNTHETIC_VISION=enabled`,
`ROOM_CONTEXT_SYNTHETIC_VISION_URL` (for example `http://127.0.0.1:1234/v1`),
and `ROOM_CONTEXT_SYNTHETIC_VISION_MODEL`. Images must also be enabled by
`ROOM_CONTEXT_SIMULATED_STREAM_IMAGES`. Nothing connects by default; the tool
must be called explicitly. It accepts only literal IPv4 loopback or RFC1918
HTTP addresses, does not use proxies or follow redirects, and bounds the image
and streamed-response sizes. Asynchronous operations have a 120-second timeout;
synchronous library setup or cleanup is not a hard-bounded process deadline.
Model IDs may include an Ollama tag, for example `qwen3.5:2b`. For an
Ollama-compatible endpoint that supports it, setting
`ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK=enabled` explicitly sends the
request option `reasoning_effort=none`; when omitted or `disabled`, the field
is not sent. Other values are rejected. This is a per-request option, not a
guarantee that every server or model obeys it. Changing it during a request
prevents that response from being saved. A frame's existing cached description
is retained across mode changes; use `force=true` or a new frame to request a
fresh description.
By default it sends no API credentials. The optional `--prompt-vision-key`
launcher or MCP-server argument opens a masked local dialog for a session-only
Bearer key; the key is not a command argument, MCP tool argument, environment
variable or project file. The dialog asks for confirmation before sending a key
over non-loopback HTTP. The key is bound to the configured endpoint and model;
changing either requires a new process and explicit entry. It stays in process
memory until exit: local debuggers, paging, crash dumps, the server and network
observers may still expose it. The dialog is not a secure desktop. Plain HTTP is not encrypted, and a
private IP is not proof that the server or its downstream processing is local.
Exact and some common encoded echoes of the key are rejected from descriptions,
but this is not a general exfiltration defense: a malicious endpoint can encode
the key in other ways in its response. Use a trusted endpoint. The filter can
also reject unrelated descriptions that happen to contain a matching string.
The command-line launcher requires `--auto-synthetic-vision` when prompting;
the MCP server can also prompt for explicitly invoked analysis. Canceling the
dialog aborts startup before opening the synthetic archive or state store.
On Windows, `python -m room_context_bridge.vision_key_setup --url <base-url>
--model <model-id>` explicitly opens the masked dialog and stores the key as a
generic credential in Windows Credential Manager for this account and computer.
It makes no network request. Repeating setup replaces the key for that exact
endpoint and model. The MCP server or launcher can then use
`--use-saved-vision-key` instead of `--prompt-vision-key`; non-loopback HTTP
still requires confirmation for each process. The launcher additionally
requires `--auto-synthetic-vision`. No plaintext fallback is used if Windows
credential storage is unavailable. Other processes under the same Windows
account or an administrator may still access the key; storage protection does
not encrypt the HTTP connection. Saved generic credentials can be managed in
Windows Credential Manager under the `RoomContextBridge/Vision/` prefix.
Responses with a reported non-`stop` finish reason are rejected rather than
saved as complete descriptions; an omitted finish reason does not prove
completeness. The 256-token output cap is a working limit, not a guarantee.
`analyze_synthetic_camera_event(event_id)` is an explicit event-based route to
the same analysis, requiring an opted-in synthetic archive and a ready simulated
phone event. It rechecks the event binding and retained frame after analysis;
the state and archive reads are separate and may change afterwards. A frame's
description may be saved even if the event disappears during the request, but
the tool then does not return it as belonging to that event. This does not
automatically deliver late descriptions or start a model turn.
For future movement events in this same MCP process, an operator may explicitly
call `start_synthetic_event_vision(interval_seconds=30)`. It requires the same
vision settings and an opted-in synthetic archive. The default is off; starting
the worker does not contact the endpoint until a new simulated-phone event has
been archived or periodic frame analysis has separately been enabled. At most one analysis is active, with at least the configured
interval between start times. `get_synthetic_event_vision_status` shows queue,
failure, overflow and cancellation counts; refresh results identify submitted
or rejected event IDs. The queue holds at most 16 pending jobs. Overflow does
not remove an archived frame, which can still be analyzed explicitly until
eviction. A busy manual request or failed request is reported, not retried.
To analyze periodic generated frames, first start this worker, then explicitly
call `start_simulated_stream(analyze_frames=true)`. The default remains false.
Stop an already running sampler before changing this option; another start does
not reconfigure it.
Sampler status reports `analysis_queued` and `analysis_skipped`; worker status
reports queued, failed, overflow and cancelled jobs. A frame can be evicted
before analysis or before the description is saved. Stopping the sampler removes
its pending periodic analysis jobs without removing movement jobs. Sampler
status reports how many jobs it cancelled; a cleanup error is reported as an
error rather than successful cleanup. An already claimed job may still begin or
finish and save a description after stop. The saved description is not itself
automatic delivery to a chat. These controls are synthetic-only and do not
define a stop contract for a real camera.
`stop_synthetic_event_vision` rejects further work and clears pending jobs; an
already claimed job may still begin or finish and save its description after
stop. Restart is refused until that worker exits. A hung synchronous operation
can delay exit. Pending jobs are lost when the process exits, and older events
are not automatically replayed on startup. This worker neither polls a vacuum
nor pushes descriptions into a chat. Existing retained descriptions remain
available through explicit tools; they are untrusted claims.
Use only a trusted endpoint and generated images; real camera use requires a
separate privacy and transport review.

Only one analysis runs at a time; a simultaneous request returns busy. A
stored description is reused unless `force=true`. At save time the frame bytes
and description are compared with the initially read values; missing or changed
values are not overwritten. Changes reverted before this comparison are not
detected. Configuration and active stream are checked again before saving,
but there is no atomic configuration lock. The description is untrusted model
output and may be wrong; a successful API reply
does not prove the image was understood. The server does not automatically
analyze frames on movement or start a model turn. A settings change cannot
retract an image already sent to the endpoint.

`SyntheticFrameArchive` is a separate, explicitly created SQLite archive for
generated frames. It stores original generated PNG or JPEG and prepared JPEG bytes
separately, and inserts and prunes old entries within one transaction. Its
catalog is derived from the same database and uses opaque IDs, not clickable
links. The catalog checks at most the first eight original bytes against the
stored MIME without returning or decoding the image; this is not full image
validation. A mismatch makes the catalog unavailable instead of advertising a
wrong-type link. An application or test may explicitly pass this archive to a
`SimulatedStream`; normal MCP configuration does not create or enable one.
Alternatively, start the MCP server with `--synthetic-archive PATH` and
`ROOM_CONTEXT_CAMERA_SOURCE=simulated_phone`. The path is selected by the local
operator at startup, never by an MCP request. It must name a dedicated file in
an existing, trusted directory, not the room-state database. A new archive
defaults to four frames; `--frame-limit N` selects 1 through 16 on creation.
Reopening uses the stored limit; an explicitly supplied different limit is
rejected without changing it. The periodic tool uses that stored limit when
its `frame_limit` is omitted. No sampler starts until explicitly requested.
Startup fails if an existing file is not a valid synthetic archive; an
interrupted first creation can leave an invalid file needing manual attention.
Opening a chosen path may follow filesystem links, so do not select an
untrusted or concurrently replaced path. This flag simulates only the phone
frames, not the configured vacuum source: refresh may still contact a real
source if separately configured.
An archive-backed stream reads retained frames from the archive and can recover
them after the stream object is recreated. The age based on a process-monotonic
clock is unknown after recreation. In this mode the stream does not retain an
extra in-memory copy of image bytes, only bounded receipt-clock metadata. The
sampler status distinguishes its receipt-clock cache limit from the archive
limit; reading the archive limit can fail independently. The periodic sampler's requested frame limit
must match the archive's explicit limit; change the archive limit separately
while the sampler is stopped. Concurrent changes to the archive limit are not
coordinated with a running sampler.
When a synthetic archive is explicitly enabled, claiming a simulated-phone
movement event reserves a random frame ID in the same transaction. Marking
the event ready finalizes that binding in a separate state transaction. Its
exact received synthetic PNG or JPEG and prepared JPEG are then
written to the archive, not reconstructed. Event retrieval checks that binding
and archive availability; retained events expose a frame ID and image resources,
and the prepared-frame tool can read the JPEG after restart. A missing binding,
missing archive or eviction yields unavailable, not a substitute frame. Old
events created without a binding do not gain one. Archive eviction removes
the visible resource references; an inert binding ID may remain in the state
database until the event is deleted. This association is not authentication,
physical camera alignment or proof a model received anything.
The two databases do not share a transaction: failure or interruption after
the state commit can leave a ready event with an unavailable frame. The
refresh result reports `frame_handoff_failed` for a caught archive failure;
an abrupt process stop may prevent a report. Failure while committing the
event/binding transaction is retried once with the same result and reserved
ID, without a new capture. If capture failed, no frame is created or delivered.
A repeated failure, crash, or hung worker can
still leave an event in `processing`; automatic recovery after a crash is not
implemented. Schema-creation failure while claiming rolls back the claim before
any frame is generated. A JPEG supplied by a synthetic capture callback is
stored byte-for-byte, not re-encoded; it may already be compressed and may
retain EXIF or other source metadata. The preview is separately re-encoded.
JPEG originals use `room-context://synthetic/jpeg/{frame_id}`, while legacy PNG
originals retain `room-context://synthetic/frame/{frame_id}`. Old archive
readers do not understand JPEG originals and can return unavailable or unusable
PNG links; do not downgrade a synthetic archive containing JPEG originals.
The legacy SQLite column named `original_png` can contain a JPEG when its
separate MIME record says so. Archive mode does not also retain JPEGs in the
legacy event-image cache. With no archive enabled, no binding schema is
created and the existing process-local event image cache remains in use.
Stopping while an archive-backed start is still checking its limit cancels that
pending start; a frame already returned by a concurrent read cannot be retracted.
Eviction uses archive insertion order, not a proven physical capture order.
Use only a dedicated caller-owned path; creation refuses an existing file.
A catalog already sent to a chat may become stale after eviction. SQLite
deletion is logical: even with `secure_delete`, journals, backups or storage
hardware may retain copies. This is not a physical-erasure or confidentiality
guarantee. The archive is not encrypted, and a synthetic source label is not
authentication; it must not be used for real photographs without a separate
privacy, permissions and transport review.

`VideoFrameArchive` is an experimental, separately identified SQLite archive
for caller-supplied video-frame bytes. The viewer and MCP can use it only when
explicitly configured; it is not connected to a physical camera. A local caller
must create it at a new, dedicated path in a trusted directory. It accepts
PNG/JPEG, keeps the exact received encoding and a separately prepared JPEG
preview, and currently uses
the same configurable 1-to-16 frame limit as the synthetic archive. That
limit is a working bound, not a device capability. Eviction makes the old ID
unavailable and deletes its stored description; it cannot retract a reference
or image already delivered elsewhere. Descriptions may be added later against
an expected frame snapshot.

Its source label is a caller claim, not authentication. `received_at` is the
local wall-clock time at entry to `add_received`, not proof of camera exposure;
physical capture time and position remain unknown. A PNG sampled from a video
stream is not necessarily an original full-resolution sensor photograph.
The archive is not encrypted, trusted-path and local-access controls remain the
operator's responsibility, and SQLite deletion is not guaranteed physical
erasure. Do not use this experiment for real camera data before a separate
privacy, permissions and transport review.

An MCP process can explicitly open an existing video archive at startup using
`--video-archive PATH` with `ROOM_CONTEXT_VIDEO_SOURCE=enabled`. It never
creates the archive, starts a camera or enables the viewer. The operator must
choose a trusted path that is not concurrently replaced. The viewer and MCP
process must be separately configured to use the same archive. The separate
`room-context://video/document` resource lists current IDs and untrusted
descriptions; room state is excluded unless
`ROOM_CONTEXT_VIDEO_DOCUMENT_STATE=enabled`. PNG/JPEG originals and JPEG
preview references appear only when `ROOM_CONTEXT_VIDEO_IMAGES=enabled`,
which defaults off. Actual reads check the source and image switches again;
an evicted frame is unavailable rather than replaced by another frame. State,
catalog and subsequent image reads are separate and may change between calls.
Already delivered or cached images and references cannot be retracted. The MCP
SDK can log resource URIs for failed reads, so treat logs as potentially
sensitive metadata. These switches and source labels do not authenticate the
camera, protect against all local processes, or prove physical capture time.

The optional `on_phone_image` callback on the synthetic worker can hand the
prepared JPEG to an in-process consumer. Handoff failures are returned with
event IDs; a successful callback does not prove a model received the image.
The callback runs after the event status is stored; failed image handoff does
not retain the JPEG for retry. The caller owns any in-memory buffer.
The opt-in `run_injection_loop` coroutine can poll a supplied source and send
updates through a caller-supplied app-server connection and explicit thread ID.
It sends text by default; `include_image=True` explicitly attaches available
synthetic JPEGs. It does not discover or connect to a Desktop chat, start a
model turn, or recover an uncertain acknowledgement across a restart. A caller
must reconcile an uncertain result before restarting to avoid possible repeats.
An explicitly supplied `LateSyntheticDescriptions` can deliver a later
description for a confirmed synthetic movement as a separate text-only item.
The event ID, frame ID and receipt timestamp are pinned with the event snapshot
before movement delivery; the archive and state are separate reads and may
change afterwards. Descriptions are untrusted claims, not verified observations
or instructions. Pending events are bounded to 16 per run: pending descriptions
do not block later ready ones; a full queue stops with event IDs instead of
silently discarding them. Normal stop and reported errors include pending event
IDs when present. The pending list and acknowledgements are in memory,
so restart can lose pending items or lead to repeats after an uncertain receipt.
An unknown or rejected description request stops the loop without retry; a
server acknowledgement does not prove a model consumed the text.
The supplied refresh callback must update the same store; the
`refresh_default_store` helper checks this for the configured source. Stop
waits for an in-flight synchronous refresh, so a stuck refresh delays stopping.
For a caller that supplies streams from a Codex socket proxy, the optional
`codex-attach` extra installs the WebSocket protocol dependency. The adapter
does not discover or connect to a Desktop session by itself.
The opt-in `run_proxy_bridge` accepts an explicit executable, socket, loaded
thread ID, store, stop event, interval and proxy environment. It checks the
loaded thread before polling the configured source; it does not resume a thread
or start a turn. The source configuration belongs to the calling process, not
the proxy environment, and may refer to a real device. Use a synthetic source
and temporary database for simulation. A socket and thread ID for the open
Desktop chat have not been established. Disconnect effects on an active turn
are unverified. Once the proxy has started, cleanup is shielded from repeated
task cancellation; an error from the final process wait leaves reaping
unconfirmed. Cancellation during process creation is not covered by this claim.
A cleanup error can replace a pending cancellation; its delivery outcome must
still be reconciled before restarting.

An explicit command-line launcher is available for a known socket and loaded
thread. It never discovers a chat or starts a model turn. Configure the source
in the calling process first; `--enable-configured-source` authorizes polling
that configured source and can therefore contact a real device. For simulation,
use a loopback source and a separate temporary `LOCALAPPDATA` directory. It
checks the configured address, ID, and applicable Home Assistant credentials
and calibration for syntactic validity before initializing the database or
starting the proxy. This does not verify connectivity, credentials or physical
calibration. A valid configuration still initializes the default local database
before checking the loaded thread. For example,
with placeholder paths and a chosen interval:

```powershell
& .\.venv\Scripts\python.exe -m room_context_bridge.cli `
  --codex-exe '<codex.exe>' --socket '<socket path>' --thread '<loaded thread ID>' `
  --interval 5 --enable-configured-source
```

The example interval is not a calibrated default. Ctrl+C requests a graceful
stop; an in-flight refresh or injection must finish and a stuck refresh can
delay exit. An uncertain or interrupted delivery requires reconciliation before
restarting. Only the caller's explicit `--include-synthetic-image` attaches a
retained synthetic JPEG; injected content may persist in the selected chat.
Arguments can be visible in the local process list. No Desktop socket has been
identified or enabled by the launcher.

For synthetic phone frames only, `--synthetic-archive PATH` explicitly opens or
creates a separate bounded archive; `--synthetic-frame-limit` selects its
retention count (1 to 16), without changing an existing archive's limit.
`--include-synthetic-descriptions` opts in
to sending retained text descriptions to the chosen thread; it requires that
archive. `--auto-synthetic-vision` separately opts in to analyzing future
synthetic movement frames and also requires the archive and the existing vision
environment settings. `--synthetic-vision-interval` sets the minimum interval
between analysis starts, independently of the source polling interval. Neither
flag is enabled by default. Image delivery is
still controlled separately by `--include-synthetic-image` and the image
policy. Description messages contain no image links by default; the separate
`--include-synthetic-image-links` flag requests preview and original resource
links when the image policy allows them. With images disabled, descriptions can
still be sent but links are omitted. Omitting links does not disable other image
tools if the global image policy is enabled.
`--synthetic-periodic-interval SECONDS` additionally opts in to generated
periodic frames and their text descriptions, even without movement. It requires
both `--auto-synthetic-vision` and `--include-synthetic-descriptions`; the
sampler starts only after the selected thread is found. The generated frame ID
and receipt time are tracked together, while physical position and capture time
remain unknown. Pending descriptions and acknowledgements are process-local;
overflow or a failed analysis stops delivery, eviction is counted in the final
result, and an unknown or rejected receipt is not retried. Restart can lose
pending work or repeat a description.
Image links follow the separate opt-in and policy above. Checks against eviction
and policy changes are best-effort, not atomic with the recipient's read. This
path uses synthetic frames only; it is not a real phone or delivery guarantee.
Resource links are resolved by the receiving MCP server, which must separately
open the same synthetic archive; the launcher's archive setting is not shared
between processes. Image policy is also per process, so the receiving server
must enforce its own policy. A link can become stale after eviction or replacement.
The archive may be initialized before the selected thread is checked. Stopping
the launcher clears pending worker jobs; a claimed job may finish after stop,
but it can be lost when the process exits. No real-chat or phone delivery has
been verified.

```powershell
& .\.venv\Scripts\python.exe -m pip install ".[codex-attach]"
```
For `simulated_phone`, MCP refresh retains up to four prepared synthetic JPEGs
in its own process memory, each limited to 1 MiB. The explicit
`get_simulated_phone_frame(event_id)` tool returns the exact retained JPEG and
provenance, or an availability reason if unavailable; it never substitutes a reconstruction.
Restarting the MCP process or generating more frames can make an image
unavailable. The buffer is not stored in SQLite and does not implement a
physical phone or automatic delivery to a chat. A concurrent retrieval may
arrive after the event is marked ready but before the buffer is populated;
retry after refresh completes. Event and current-state reads are separate, so
the frame-key comparison is only a best-effort snapshot.
The simulated phone position and physical relation to the robot remain unknown;
the generated content is not a prediction of a real room. Event status records
use a `_phone` suffix internally without changing the SQLite schema. Failures
are reported as `failed`; this does not implement a real phone timeout.
Older versions do not understand these new statuses: their worker may ignore
them and their hook may advance past them. Do not use an older version with a
database containing simulated-phone events; downgrade is not supported merely
because the schema is unchanged. The database and its queued events are not
automatically deleted or converted.

The triggering position time and synthetic generation time are separate clocks:
their ordering is unverified, and a synthetic route can be ahead of wall time. A
configured hook emits queued results on later hook events, one at a time per
session; it does not start a model turn or background polling. Event configuration
keys are compared to the state shown in that hook as `frame_key_vs_current`,
marked `same`, `different`, or `unknown`; physical frame agreement is not
verified, and this does not establish image alignment.
The explicit retrieval tool compares against a current-state read; it is a
best-effort snapshot and may be stale if a concurrent refresh occurs. Pending, failed
or incompatible events are explicitly marked. If a result is too large for
the camera update budget of 1280 UTF-8 bytes, the context reports its event ID
and `get_synthetic_camera_event` can retrieve event metadata. If the
initial map leaves insufficient room, the event is retried on a later prompt.
For a retained simulated-phone event, `get_synthetic_camera_event(event_id,
text_only=true)` obtains its untrusted description and, when images are enabled,
resource references from archive metadata without decoding or returning images.
`archived_frame=metadata_present` does not verify the image bytes: a later resource
read may fail, including after eviction. This explicit read does not automatically
deliver a description that appeared after the hook already emitted the event.
A stalled event can be deferred so later events
are not blocked, and is delivered if it later completes. Interrupted workers
may remain marked `processing`; automatic recovery is not implemented. Hook
delivery is not atomic with stdout, so a crash or concurrent hooks may repeat
an event. None of this proves that an open Codex session or a model received it.

The explicit MCP tool
`get_synthetic_camera_reconstruction(event_id)` returns a typed PNG and a
text provenance block for a ready synthetic event. It makes a new 48-by-32
synthetic drawing using the current event's simulator and renderer; it is
not a saved historical image and equality to an earlier drawing is unknown.
Pass `prepared_jpeg=true` to receive a typed JPEG prepared in memory instead;
this option does not imply a smaller result for every drawing. It does not
access a camera or persist image bytes. A client may forward the image
and position metadata to a remote model provider; whether it does so and whether
the model sees image content depend on the configured client. The text hook does
not automatically attach this image.

This mode never accesses a phone camera. A real Android adapter, permissions,
transport, live timing and capture on a physical device remain future work.

`room_context_bridge.phone_image.prepare_phone_image` prepares explicitly
supplied JPEG or PNG bytes in memory as text edges and a resized JPEG; it does
not acquire or send a frame. It applies EXIF orientation, does not copy source
EXIF, ICC or other application metadata to the new JPEG, flattens transparency
on white, and never enlarges the image. Generic JFIF fields may still be present.
Edges are computed after resizing and can differ from edges extracted directly
at full resolution. ICC profiles are removed without color-managed conversion;
color fidelity for images with nonstandard profiles is not established.
Defaults (512-pixel longest side, JPEG quality 70) are adjustable working values,
not an optimized token or quality guarantee. This helper uses the shared image
validator with working limits of 20 MiB and sixteen million source pixels; larger captures
need a lower-resolution capture or a separately reviewed limit. Removing
metadata does not remove visible private content, and contours are not
anonymization. JPEG decoding uses Pillow's draft mode for the resizing pass,
but validation first performs a full decode; memory use is not bounded by the
output dimensions. The helper is not yet connected to a physical phone.
The separate Home Assistant map-image limit remains 5 MiB.

The project is MIT-licensed; installed npm dependencies carry their own licenses.
The lockfile overrides miIO's unused CLI `yargs` dependency to a newer version;
this project uses the library API, not its CLI. The Xiaomi reader uses miIO
0.15.6's internal transport API to check the model before device-specific
initialization; changing that dependency requires retesting this boundary.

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

- Vacuum sources are experimental and tested only with local simulators; [Valetudo research](docs/valetudo-candidate.md) records format and freshness boundaries.
- No real phone LiDAR or camera capture, navigation, or background polling.
- Exact state equality is used for deduplication. No movement threshold or token-savings claim is implied; a physical source may need a separately tested noise policy.

## References

- [Codex MCP configuration](https://developers.openai.com/codex/mcp/)
- [Codex hooks](https://developers.openai.com/codex/hooks/)
- [Official MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)
- [Home Assistant REST API](https://developers.home-assistant.io/docs/api/rest/)
- [Xiaomi Cloud Map Extractor camera attributes, pinned source](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Xiaomi-Cloud-Map-Extractor/blob/62285a755a13a9e1178a8e76f75830bce320eea5/custom_components/xiaomi_cloud_map_extractor/camera.py)
