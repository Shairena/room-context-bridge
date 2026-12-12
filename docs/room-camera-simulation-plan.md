# Room and Camera Context Plan

## Scope

Build a simulator-first bridge that supplies a textual room map at session start,
position changes with times, and camera observations on a configurable schedule
or request. Work with the collaborating chat on code and architecture;
verify the resulting code locally and independently. Do not access physical
devices, live maps, credentials, or the user's existing state during simulation.

## Agreed Direction

- The phone is intended to be mounted on the vacuum. Show the camera position,
  viewing direction and approximate field of view on the map when their
  calibration is known. A field-of-view sector indicates possible visibility,
  not proof that an object is visible; walls and furniture can obstruct it.
  Preserve unknown position, direction, timing and calibration rather than
  assigning an exact world location from a single image.
- Generate position updates independently of the camera schedule. The desired
  camera route transfers frames to the PC periodically, with an adjustable
  interval (30 seconds is an example, not a fixed decision). A ready-made phone
  video stream with frame sampling is the selected approach; its application and
  safe connection remain unverified. Sampling a stream is not the same as
  triggering a fresh full-resolution camera photo. Capture on a model
  or user request remains desirable. Pair
  each frame with capture time when available, otherwise receipt time and an
  unknown capture time, plus the nearest known pose. Mark unverified timing or
  spatial alignment.
- The primary model interface is text plus reduced images; image delivery must
  be switchable off so text-only use remains possible. Textual descriptions
  should also be available for spatial memory. The user chose a small image
  with text or text with a reference to the small image, not image contours.
  Image delivery is explicit and
  must not silently upload real photos or enable access to a real chat during
  simulation. Investigate an on-PC local vision model,
  initially using a ready-made runner such as llama.cpp rather than an external
  image-analysis service. Compare candidate models and resolutions on synthetic
  or permitted images, including accuracy, missed objects, false statements,
  Russian output, latency and resource usage. Model choice, image size and
  quality remain open; image byte size is not a model-token estimate.
- Keep full-resolution photos locally with a configurable count. Remove the
  oldest photos and their links when the limit is exceeded, including any
  derived copies managed by this project. The exact count and retention policy
  remain to be chosen. A bounded processing queue must not grow indefinitely
  when analysis is slower than capture; any skipped analysis must be visible.
- Keep a stable reference in context to an updateable document containing the
  map, observations and links to available photos. The assistant may explicitly
  retrieve a reduced image, full image or relevant crop when needed; no full
  image is sent automatically merely because a link exists. Deleting a local
  file or link cannot retract content already sent to a model or chat history.
- Use explicit camera start/stop and permissions, restrict photo access, and
  avoid external photo transfer unless explicitly authorized. Physical phone,
  vacuum, Home Assistant and the user's data remain off limits during simulation.
  Test expiry, unavailable images, failures, timestamps, retention and any
  interrupted deletion on synthetic inputs before connecting devices.

The specific stream application and transport, retention count, and mechanism
for granting access to the document are not yet selected. The current local
model and event triggers are working choices, not claims about device support.
The shared
Telegram guide was read: it describes VDO.Ninja as a video source and Xiaomi
Home Assistant control for one E5, not a verified map source, timed snapshots,
local captions or this project's delivery pipeline. Its movement instructions
are not authorization to control a device. Streaming can use external signaling
or relays, and the incoming video frame is not necessarily the phone camera's
original still photo; assess locality, freshness, privacy and quality before
choosing a transport.

## Status

States: pending, in progress, completed, negative result, blocked.

1. **completed** — Baseline and map converter. `bf3b8ad` baseline passed
   56 Python and 5 Node tests. The collaborating chat's image-to-grid prototype
   was adapted and integrated as `84bc184`, with 56/56 independent scoped tests.
   Published snapshot `a0d1d43` has the same tree. Real devices, live model
   delivery and real HA calibration were not tested.
2. **completed** — Synthetic camera pipeline. Installed `08dc124` and published
   `a8a676b` share tree `e52b576`. Earlier frozen `39735cc` passed 87/87 Python
   tests; final `08dc124` passed 62/62 independent targeted tests, including
   synthetic HA/MCP/store/hook and a separate output-budget probe. These do not
   prove live delivery, physical alignment, or real phone-camera operation.
3. **completed** — Synthetic preview and caption evaluation. See
   [the comparison](camera-representation-evaluation.md): 256/512/1024 px
   gave 84/228/804 total prompt tokens on one chart. All outputs were cut
   short. No accuracy or optimal resolution claim follows.
4. **completed** — Simulator frame exchange, retention and Android transport
   research. The synthetic viewer exchange at `505ffb5` matched both event
   previews. Physical hardware, live VDO.Ninja and strict browser acceptance
   remain unverified. A received stream frame is not a sensor original.
5. **completed** — Automatic delivery to an explicitly selected simulated
   recipient. See [delivery limits](codex-delivery-research.md). Periodic
   descriptions, shutdown and failure handling were checked separately
   at `953787a` and `adfe801`. No live chat or device is enabled.
6. **completed** — Simulator acceptance on installed `7f0454b`. MIT snapshot
   `d57731c` has the same program, launcher, README and license.

## Current

On 2026-12-12 an independent run of
`python -B -m room_context_bridge.full_simulator --events --images` exited 0.
The map and timed x update (2.25 to 2.75 m) reached the fake recipient.
Events 2 (position), 4 (15-degree turn) and 5 (reported stop) matched three
JPEG previews and their fixture descriptions. No frame fired at 10 degrees.
Heading remained unknown. The periodic record was separate. No image bytes
were printed. This verifies event binding, not semantic interpretation.
The separate local vision demonstration used a generated image, not a
physical camera. Live delivery and hardware use require separate approval.

The offline simulator's optional `--events` route uses fictional reports for
movement, a turn in place and an immediate stop. It does not infer a stop
from a command. Test results below refer to historical snapshots; the former
test suite is not included in the current source tree.

An experimental loopback viewer can sample a configured VDO.Ninja iframe and,
only when explicitly given a video archive, retain the received PNG or JPEG
and a separate preview. The MCP video document opens an existing archive only
with an explicit source opt-in; image references and room state have separate
opt-ins. Viewer and MCP processes must be configured for the same archive.
The source claim, physical capture time and position remain unverified; the
local session is not an authentication boundary against same-host processes.
Physical devices and real camera data were not used.

Independent synthetic review passed 30 archive/viewer checks at `2bb2271`
and 31 document/resource checks at `91e82c9`. The latter found an in-flight
policy-change race; child `eb01211` added final checks and its new targeted
test passed independently. Changes after the final check, ABA changes, and
previously delivered or cached data are not revoked. These checks do not prove
real stream compatibility, MCP stdio behavior or actual chat delivery. A
browser probe passed internal synthetic assertions but its sanitized receipt
omitted a required field, so strict browser acceptance remains incomplete.

Synthetic event candidate `0a941875` passed 122/122 independent targeted tests:
position changes, an adjustable 15-degree turn threshold and an immediate
source-reported moving-to-stopped transition can request one combined frame.
The map/new-room trigger remains deferred. Actual phone heading, robot stop
status and a real video stream are not connected. A separate local-model probe
delivered two generated-frame descriptions to a fake recipient; on the same
blue-triangle/red-square image the model swapped the attributes once and got
them right once. This is not a general accuracy rate or a safety guarantee.
Temporary resource-link strings matched frame IDs, but resource reads and live
chat delivery were not exercised in that probe.

Tagged model IDs and an explicit short-response option were independently
checked at `984d531` (35/35 targeted tests). Existing provider behavior remains
the default, in-flight option changes reject the response, and cached frame
descriptions are retained until explicitly refreshed or evicted. A separate
local synthetic-image probe exercised the bridge with a vision model; it does
not establish real-photo accuracy, physical-camera operation or live chat
delivery.

The reference Qwen3-VL image-budget documentation was checked at upstream
`96588727`: `camera-representation-evaluation.md` records conditional grid
arithmetic and explains why processor minimums, runner behavior and model
usage must be measured before treating it as an actual token count. This is
source analysis, not a model or image-quality experiment.

The offline demo connects a fake description to each movement event's exact
preview. Independent frozen verification at `2e2fb975` passed 45/45 targeted
tests and checked both CLI modes, mismatches, eviction and duplicates. The
description is a SHA-256 fixture, not natural language, model inference or
anonymization. No physical source, real model or chat was used.

An opt-in image variant of the offline full simulator passed 35/35 independent
targeted tests at `04f8481`: generated JPEG previews went only to a fake
recipient, with matching event/frame bindings, while the default remained
text-only. A stuck-refresh cleanup issue found during that gate was fixed in
child `1bebe61` and passed 6/6 focused tests and a Windows synthetic SQLite
probe. A genuinely stuck thread can still leave temporary files; it is not
forcibly terminated. Periodic fixture descriptions are separate and do not
claim to describe movement frames. No physical device, real chat, model
endpoint, credential or user database was used.

A synthetic-only JPEG original-retention path passed 70/70 independent targeted
tests at `cfc9795`, followed by 5/5 at `914aa2b` and 6/6 at `a58d519` for
invalid or missing MIME metadata. It preserves generated JPEG bytes and source
metadata, retains legacy PNG access, exposes MIME-specific resources and removes
expired metadata with its frame. Missing JPEG MIME no longer advertises a PNG
link; the catalog checks only a signature, not full image validity. A
byte-identical received JPEG is not an uncompressed RAW image. No physical phone,
real photo or user database was used.

A synthetic-only camera-view overlay was independently checked at `59bd18c`
(26/26 targeted tests) and final numeric-boundary child `d900e33` (5/5 focused
tests). It uses explicitly supplied fictional camera pose, direction,
field-of-view angle and range on a fixed synthetic grid. Missing geometry is
unknown; physical pose, visibility and occlusion are not established. The
final check rejected collapsed cell centers and lossy integer input while
accepting the adjacent representable grid.

One local synthetic preview-detail run compared five size/quality combinations
using generated black lines. On this fixture, reducing dimensions reduced the
measured peak contrast of the thinnest line; JPEG quality changed the measured
value, while alignment was not independently varied. The experiment is in
`camera-representation-evaluation.md`. This is not a recognition or token-cost
measurement and has not been independently reproduced.

One local Qwen3-VL attempt on the periodic synthetic pipeline produced the
fictional map and both expected movements, but its single vision job reported
`local_vision_request_failed` and no description was delivered. The server log
was not captured, so the cause and whether inference started are unknown; this
was not an incorrect model description. The receipt is a transcription of the
tool output, not a separately captured raw log. The attempt was not retried.

An offline end-to-end synthetic demo was independently checked at `7e96714`:
10/10 targeted tests and a CLI smoke produced a fictional map, two movements
and a fixed description fixture delivered to a fake recipient. A cleanup
cancellation issue found during review was addressed in child `2ada901`;
its 3/3 focused tests and synthetic cancellation/failure probes passed. The
fixture is not model inference. The demo must run in a dedicated process because
it temporarily replaces environment and bridge globals. No credentials, real
device, chat or external request were used.

An opt-in relay for periodic synthetic frame descriptions was independently
checked at `953787a`: 51/51 targeted tests passed using a fake recipient and
generated data, including delivery without movement. A cleanup race found in
that parent was addressed in child `adfe801`; 8/8 targeted proxy tests and a
separate replacement probe passed for the child. Pending work is bounded but
not persistent, unknown receipts are not retried, and the result does not prove
delivery to a real chat or interpretation by a model. No real device, model
endpoint or credential was used.

A Windows launcher runs the isolated offline simulator after dependencies are
installed. Periodic synthetic frames can optionally be analyzed through the
bounded vision queue. Independent checks at `5efa5be` passed 32/32 targeted
tests; the sampler-stop improvement at `0cfad6c` passed 17/17 targeted tests
and synthetic race probes. Stopping a sampler removes its pending periodic jobs,
but already claimed work may still complete. These checks do not establish
physical-camera behavior or automatic delivery of periodic descriptions.

An explicit Windows
Credential Manager setup and saved-key use path passed 42/42 independent
targeted tests at `ba4770e`, using a fake credential store; its metadata-only
child `a934403` was source-reviewed. A separate local dummy credential was
written, read and removed using the real Windows API. The
credential is bound to the configured endpoint and model; non-loopback HTTP
still requires per-process consent and remains unencrypted. These tests used
fake or dummy credentials and do not establish authenticated model delivery.

A local synthetic pipeline probe at installed `981b93a` sent a generated
frame through the Qwen3-VL-2B CPU worker and returned a correct short
description to an in-process fake recipient after a map and movement event.
The probe took 78.5 seconds after movement including cold model load, and did
not separately assert numeric coordinates in that run. It did not use a real
camera, vacuum, user database or live chat; the temporary server was stopped.

An opt-in session-only API-key dialog and authenticated synthetic vision path
were independently checked: 42/42 targeted tests at `d1366e2`, then a 1/1
focused encoded-echo check at `663d77a`. Installed `0dd9084` and public
`a3d8042a` share tree `ae5fab4b`. The key is not intentionally stored in project files or exposed as an
MCP tool; non-loopback HTTP needs explicit confirmation for each process. The
endpoint receives the key, can encode it in untrusted output, and must be
trusted; the common-echo filter is not a general defense. Local process memory
is not a secure vault. A reported incomplete response is rejected. A real
authenticated program-path test remains pending.

After the user enabled vision on the existing configured model route, two
user-authorized one-off direct API probes used locally generated images and a
key entered in a temporary masked dialog. The first response ended mid-sentence;
its finish reason was not recorded. With a larger cap the second response
correctly described a blue triangle and red square, with `finish_reason=stop`,
231 prompt and 73 completion tokens. This was not the program's authenticated
path, did not use a real photo, and the key was not intentionally saved.

Late synthetic descriptions were connected to the explicit injection loop
and launcher. A per-run bounded tracker pins the event/frame binding from the
movement snapshot, then sends untrusted text only after a confirmed movement
receipt. Unknown receipts stop without a blind retry. Independent gate `1b50346`
passed 67/67; a separate binding-replacement probe refused to send a mismatched
frame. The README-only child `3788c6b` received source review. Installed
`0dd9084` and public `a3d8042a` share tree `ae5fab4b`. This path
uses separate state/archive reads and has no restart recovery or live-delivery
claim.

On 2026-12-07 official Qwen3-VL-2B Q4_K_M plus Q8_0 vision projector correctly
described two generated shape images through an isolated CPU-only Ollama server.
On this host a fresh request took about 61 s after loading; the former 60 s
limits timed out. Both limits were raised to 120 seconds, reviewed source-only,
installed at `bd4d60d` and published at `cf71addf` (tree `c9065878`). The
unpatched candidate adapter described a fresh generated image after a cold
start in 81.5 seconds. These simple fixtures do not establish room-scene or
physical safety performance or a general deadline. The server was stopped; no
real images were used. The detailed receipt remains in a local probe directory.

An opt-in bounded background worker for future synthetic movement events was
installed at `71447ca` and published at `474f452d` (tree `b0b18e48`). Its
combined synthetic gate passed 18/18, plus an interval/failure probe. The parent
gate recorded 17 passes and one timing-sensitive failure; its duplicate-frame
finding was fixed in a child, and the earlier failure remains separate evidence.
The worker is not started by default and does not push descriptions to a chat.
Queue overflow, process restart, stop during a request, and separate state/archive
reads remain limitations; Qwen was not used in that worker gate.

On 2026-12-07 a manually generated image was sent through an existing Strata
API-model route. That server returned HTTP 400 saying its vision encoder was
not enabled; no image description was produced. A separate text-only prompt
received a response. This observes the Strata route, not the bridge's direct
API connection or a successful multimodal inference. No real photo was used.

An event-ID-based explicit synthetic vision route was independently checked
at `7003234` (14/14 targeted tests and a stream-replacement probe), installed
at the same commit, and published at `00fa7475` (tree `b852eba4`). It joins a
ready event to its retained archive frame, analyzes the preview and rechecks
the binding before returning a text description. This does not automatically
deliver descriptions or prove Qwen, model delivery, or real-camera behavior.

The event metadata text-only option was installed at `b865d74` and published at
`12e5e257` (tree `1fc6c4e6`). One local focused test passed; an independent
source-only review found no scoped issue. It retrieves a retained synthetic
frame description without decoding image bytes, but does not automatically
deliver descriptions added after the event was emitted. Archive metadata and
the state event are separate reads; resource availability may change afterwards.

An opt-in adapter sends a retained synthetic JPEG preview to a
caller-configured OpenAI-compatible API on a literal local IPv4 address and
stores a bounded untrusted text response only if the frame and prior description
are still current. Local loopback testing used a fake server, not a vision
model. API access to the user's other computer was unavailable; actual Qwen
image support and semantic quality remain unverified. The adapter is off by
default, does not start a model turn, and is not authorized for real photos.
Independent review passed 31/31 on `c8dbb7d`, then 2/2 on `e1ee8b2` and
2/2 on `537cfc3` for stream replacement and strict URL delimiters. Configuration
ABA and memory already allocated by the MCP/JSON parser remain outside these
guards. Installed `2d1cd54` and public `1077501a` share tree `be73fa14`.

The synthetic event path reserves a frame ID while claiming
the event, before frame generation. Claim and reservation roll back together if
the binding schema cannot be created. A state-finalization error triggers one
same-process retry with the exact same frame ID, timestamp and bytes; an
already committed matching result is treated idempotently; a failed capture is
also finalized without fabricating a frame. Repeated failure,
process crash and a hung worker can still leave an event in processing; no
blind reset or physical-camera recovery is claimed. Local synthetic checks
passed. The parent `297164b` received an independent partial gate and a
negative failed-capture observation; child `87aff76` fixed it and passed
16/16 targeted tests. Installed `af03655` and public `0c851ee6` share tree
`6775cd45`.

The synthetic movement route connects events to the explicitly
enabled frame archive. At `64d0ae3`, a random frame ID was committed with the
ready event in the state database; the exact generated PNG and JPEG were subsequently stored
in the separate bounded archive. Reads pair the event and ID in one state
snapshot, then verify archive availability. Failure between commits leaves an
explicitly unavailable frame, not a reconstructed substitute. Local synthetic
checks covered restart, retention, disabled images and another database with
the same event ID. Independent review passed 74/74 on `64d0ae3`, including a
synthetic loopback/stdio restart probe; child `6712cf4` passed 2/2 and removed
the duplicate legacy JPEG cache in archive mode. A state-schema failure leaves
the event in processing, with no automatic recovery. Installed `3946ff0` and
public `b789fd54` share tree `f9fbf566`.

The user chose small images and text descriptions, optionally text plus an
image reference, instead of image contours. A synthetic path
accepts a bounded untrusted caller-supplied description, associates it with a
retained frame, exposes a JPEG preview resource, and stops generating or
delivering contours in camera-event and stream paths. The old edge helper and
historical database values remain for compatibility; no old data are deleted.
The server does not itself generate a description or prove that a model viewed
an image. Independent verification passed 81/81 on `19d4391`; a description
input allocation fix in `4a3758f` passed its focused independent test, while
the MCP/JSON parser's input allocation is not bounded by that fix. The changed
Home Assistant synthetic-loopback integration case passed locally. Installed
`a910474` and public `961403f6` share tree `c059282e`.

An MCP startup option explicitly connects a dedicated synthetic
archive. A new archive has a configurable limit; reopening preserves its limit
and refuses a conflicting setting. The default sampler uses the stored limit.
No archive or sampler is started by default. Local temp-fixture startup,
reopen and sampler check passed. Independent verification of `9a8de19` passed
27/27 and exercised a real MCP subprocess across restart with a temporary
synthetic archive. Installed `9a8de19` and public `7632385` share tree
`eba1f1b6`. Symlink behavior was source-reviewed but could not be exercised on
the test host, and concurrently replacing the archive path is not prevented.
This is a command-line opt-in, not the planned graphical setup.

An MCP document resource combines an explicitly opted-in room
state with a synthetic frame catalog. The document omits room state by default;
opting in can read the user's configured state database, even with a synthetic
phone source. Frame references resolve only while retained and while synthetic
images are enabled. The room state and catalog are separate reads, and cached
client responses may be stale. This is not a local document link, automatic
context delivery, a physical camera, or a semantic photo description. Independent
synthetic/temp verification passed 25/25 on `d7bfc00`; the installed snapshot
and public `cbae41e` share tree `0655a51b`. Arbitrary client caching and live
delivery remain unverified.

An explicitly created, separate SQLite archive candidate stores generated
frame bytes and preview bytes independently, with insertion, retention and
catalog data in the same transactional database. Opaque frame IDs are not
clickable links, and previously delivered catalog text can become stale. The
archive can be explicitly passed to the synthetic stream by application code;
normal MCP configuration does not enable it and no files are created on
import. After recreating the stream object, frame age based on the previous
process's monotonic clock is unknown. The archive is restricted by contract to
synthetic inputs, and eviction uses insertion order rather than claiming real
capture chronology. A review of `983f108` identified that old image bytes could
remain in the stream's in-memory cache after archive eviction and that the
status could report the memory limit as if it were the archive limit. A child
candidate avoids caching image bytes when an archive is attached, separates
the two status values, and cancels a pending start if stop arrives during an
archive-limit read. Archive-backed MCP read failures return a generic
unavailable result without image data; they do not fall back to old memory
images. Independent review of `241cf2d` passed 21/21 and found that the sampler
still held one frame object until its next wake or stop. A child releases that
reference before waiting; `94403bd` passed the focused independent test and
a separate probe confirmed the persisted PNG/JPEG remained readable. This does not claim
that already returned data or interpreter/SQLite buffers are physically erased.
Deletion is logical and does not prove physical erasure from journals, backups
or storage media. Installed `8bb0fbf` and public `1a0801c` share tree
`973024f`; default MCP configuration still does not activate the archive.

The goal is active again. Candidate `ad7d8f1` adds explicit start, stop and
status for periodic synthetic frames with a configurable in-memory count and interval.
It captures immediately, waits the interval after completion and skips busy
captures without queueing. Stop cannot interrupt an in-flight capture, so it
reports `stopping` until the worker ends. Independent verification passed
13/13 tests and a synthetic thread probe. A capture error can briefly be
reported while the worker is still exiting; a second start still checks that
the worker is no longer alive. No thread remained after the probe. There is
no physical camera or timer-enabled real stream in that version. Installed
`711b8a4` and public `fb5d058` share tree `1c460e6`.

An MCP synthetic-stream candidate (`dfa94ba`) passed 27/27 independent tests
across the stream, MCP, synthetic-phone and image-preparation modules. It adds
distinct generate-new, latest and original-by-ID calls. The generated PNG and prepared JPEG are kept separately
in a four-entry process-memory buffer; that revision has no real stream,
persistent document, phone, periodic timer or local vision captioning. Image blocks
can be suppressed for these tools while text and synthetic capture remain
available; the setting is not a global switch for existing tools. A locally
generated frame is not an original phone photograph. Process restart behavior
was reviewed as in-memory source behavior but not independently exercised in a
restart probe. Installed `80d9c1e` and published `7dad584` share tree
`b1a5742`. Do not treat this as completed delivery to a model.

The optional WebSocket client has a
`start_turn_and_wait` candidate (`0eeaf7a`) that passed 8/8 independent tests;
its code is included in the installed/public tree above. It attempts to match a terminal notification by thread and
turn ID, including one received before the start response, with bounded early
IDs and a single request deadline. The normal polling loop and CLI do not call
it. A completion does not prove model comprehension, and this does not detect
another already-active turn, reconcile a lost receipt, or establish that a
Desktop connection is safe to use. Its `close()` does not immediately interrupt
an already-blocked read. No real turn was started by the tests.

An offline user-facing `python -m room_context_bridge.simulator` demonstration
passed independent test 1/1 and CLI execution at `871bc80`. It generates a fictional Valetudo-format map and
receipt times, converts it through the existing map parser, emits the initial
grid and two position/contour updates, and uses a temporary database. It does
not connect to a model or write ordinary bridge state. The earlier persistent
synthetic route is separate and can replace the ordinary current state.

An in-process synthetic wake experiment passed 5/5 independent tests at
`3a3aa4d`, plus an error-shape probe. It pairs the existing inject operation with a fake `turn/start` after an accepted
injection, with no wake on a duplicate or after stop. It does not connect to
Codex, launch a model, validate a real protocol response, or enable automatic
turns in the application. Wake rejection or uncertain receipt leaves the
already accepted injection marked; it is not retried automatically. The
fake recipient simulates accumulated inputs; it is not an app-server and
does not establish that a real model received or interpreted them.

Stage 5. The phone transport remains undecided. Transport-independent
simulated-phone reply correlation candidate
`1452b6e` passed 87/87 independent synthetic tests. It checks matching event ID
and nonce before image preparation; the legacy bytes callback intentionally
does not check correlation. Installed `1b185c0` and public `1e2316b3` share
tree `c2224fe`. It must not be confused with authentication, a real
camera, verified capture time or a network protocol. Explicit command-line
launcher candidate `3babc30` passed 3/3
independent tests; `893dd2f` was source-reviewed. The local synthetic
app-server smoke passed through its `_run` function, not CLI argument parsing.
The launcher is not enabled or connected to a live chat. Preflight candidate
`0feff19` passed 53/53 independent tests and checks configured source syntax
before database creation; syntactic checks do not prove source connectivity or correct
physical calibration. Installed `f80d6e1` and public `fa3b825f` share tree
`e9c6e69`. Installed `ee17153` and public `b3cef171` share
tree `29ef4b9`. Map
conversion and synthetic camera events are integrated and
published; `docs/camera-representation-evaluation.md` records an initial
synthetic comparison independently verified on `ad335fa` (probe exit 0).
An additional generated-frame comparison of raw edge grids and text RLE was
independently verified at `446e230` (2/2 tests and offline cache race probes).
It found RLE used more `o200k_base` tokens on all 64 synthetic frames despite
using fewer bytes. It does not change the production context format; other
models, real images and visual comprehension remain untested. Installed
`2455e2b` and public `f43454db` share tree `1f4d7aa`.
The labelled edge-border alternative was independently repeated at `d93ba71`:
four full synthetic camera contexts saved 2, 1, 2 and 2 `o200k_base` tokens.
The production grid remains unchanged; model comprehension was not tested.
An explicit typed-image fallback for synthetic reconstructions passed 43/43
independent scoped tests at `1c76f61`; installed `e6961e5` and public
`35df96a` share tree `c4a5832`.
It renders a new image rather than recovering the original, and does not prove
delivery to a model. The event-ID-based simulated phone source passed 102/102
independent Python tests at `b6b82e4`; installed `ba79262` and public `6281a19`
share tree `35a4f110`.
It never contacts a device. Further comparison remains. Real
phone-camera integration is not yet implemented. Android/image-processing
sources were researched below.

An isolated `--phone` route demo passed 20/20 scoped tests and both CLI modes
on `08c04a1`; installed `2611c68` and public `d58e481` share tree `616183fd`.
It uses a temporary database and does not exercise a live Codex session.
An in-process fake-recipient delivery experiment passed 3/3 independent tests
and a CLI check at `5bce108`; installed `64831bf` and public `58d1719` share
tree `8e0f4f0e`. The first demo calls the fake recipient after each synthetic
observation, not through an independent watcher. An async-queue consumer passed
6/6 independent scoped tests and both CLI modes at `6c42098`; installed `f6b2ad6`
and public `38592d8` share tree `3ad95685`. Its demo supplies synthetic inputs and a fake recipient.
Neither connects to Codex or a model. If the recipient
accepts but its acknowledgement fails,
the same context may be delivered again; exactly-once delivery is not claimed.
An opt-in fake-recipient experiment hands over the exact prepared synthetic
JPEG from memory by event ID. Full Python tests passed 128/128 at `4b1fadd`;
the context-comparison correction passed 14/14 scoped tests at `898c873`.
Installed `a3ca2fb` and public `3f26f31` share tree `6c65f7a4`.
The image is removed from the fake buffer after
acknowledgement; if the buffer is lost, the recipient gets `image_not_retained`,
not an image reconstructed and mislabeled as the original. It does not enable a
live recipient or physical camera. The demo
caller owns the buffer; it is not bounded or persistent and is not a production
delivery queue. A failed worker handoff reports event IDs but does not store the
image for retry; stored edges remain available. Image metadata refers to the
frame-key comparison already present in the accompanying context instead of
repeating a comparison against a later state read.
`docs/codex-delivery-research.md` records a source-only candidate route and its
unverified boundaries; it does not select or enable a live recipient.
An in-memory JPEG/PNG preparation helper passed 34/34 independent scoped
tests at `92f2609`; installed `fce476c` and public `2d384bd` share tree
`ef1f27ec`. No physical camera
input or user data is used in its synthetic tests. It computes edges
after resizing, and removes ICC profiles without color-managed conversion;
neither output is claimed equivalent to the original image.
A larger-input revision passed 30/30 independent scoped tests at `5960f62`;
its synthetic JPEG fixture has about 13 megapixels. Installed `7ce99aa` and
public `ecd0636` share tree `2bbc439a`. A phone-only 20-MiB encoded-input
revision passed 58/58 independent scoped tests at `2ce471f`, plus a focused
valid-image boundary test at `d148ee2`; installed `10dfd9c` and public
`eb62d67` share tree `00ec54aa`.
Map images retain their 5-MiB limit. Validation
still fully decodes the image, and actual phone compatibility remains unverified.
One independently measured 13-megapixel synthetic JPEG had a child process
peak working set of 81,723,392 bytes; see `camera-representation-evaluation.md`
for baseline and limits. It is not a worst-case memory bound.
The simulated phone source was connected to image preparation with an optional
typed JPEG reconstruction at `c27cfc8`; its frozen full Python suite passed
120/120. Installed `2b7bd89` and public `3b6170f` share tree `c201b0cc`.
The default reconstruction remains PNG, and real camera input remains absent.
MCP refresh retains a bounded set of exact prepared synthetic phone JPEGs
in process memory for explicit event-ID retrieval; unlike the reconstruction
tool, it does not draw a replacement when a frame is unavailable. Candidate
`0bcac45` passed 129/129 independent Python tests; installed in `9777535`.
A concurrent lookup can briefly report unavailable after the event is ready
and before the image reaches the buffer. This does not connect to a real chat,
device or model.

## Next

With explicit consent, verify the installed authenticated path using only a
generated image. The earlier one-off probes do not prove this path. Evaluate more varied permitted images
before relying on descriptions. Develop graphical setup and investigate actual
client refresh behavior; the verified fake recipient is not live delivery.
Consider sampling the video transport
described in the reviewed Telegram guide without assuming original-still quality
or local-only routing. Continue the bounded, explicit
opt-in delivery route, including the reviewed turn-wait candidate's stop and
reconciliation limits; the existing fake recipient is not live delivery.
Evaluate locally run image description and photo resizing on permitted inputs
before choosing a model or quality settings. Phone transport and retention
count remain open. The one uniform-frame peak is not a general memory bound;
do not claim a real model received live data.

An integration candidate from the collaborating chat builds a
`thread/inject_items` request from the existing hook output and matching
synthetic JPEG. Its caller supplies the initialized RPC connection and a
store-bound frame lookup (or uses the same-process cache); neither connection
nor automatic scheduling is implemented by the candidate. Installed `13a0e27`
passed 8/8 independent targeted tests; live delivery remains pending. A rejected or
uncertain request is not marked delivered; an accepted request whose local
marker fails must not be blindly repeated. The candidate does not check that
`thread_id` and `session_id` identify the intended user-selected chat; a live
caller must establish that binding. A caller-supplied frame lookup is trusted;
its labels alone do not prove physical origin. Cancellation propagates and its
delivery outcome must be treated as uncertain.
The collaborating chat also supplied a bounded JSON-RPC stream client. Its
locally adapted version passed a loopback synthetic route test with the real
queue, map, movement and prepared JPEG. An additional opt-in local smoke
against a separate Desktop `0.174.0-alpha.17` app-server accepted both the
synthetic map and movement/JPEG injections into an ephemeral thread. A later
synthetic turn sent those exact data to a loopback fake provider, not a model.
This is not a test of the already open chat or model interpretation; see
`codex-delivery-research.md` for isolation limits. The app-server smoke was run
locally and reviewed independently as source, but was not independently rerun.
An opt-in polling loop supplied by the collaborating chat is installed in
`423d8a9`. Its synthetic route produced both updates automatically through
the separate app-server and fake provider with image inclusion explicitly
enabled; the loop defaults to text-only updates. Candidate `d2908d5` passed
14/14 independent targeted tests. The caller must
provide an explicit connection and a source bound to the same store. An
in-flight synchronous refresh can finish after stop or delay it indefinitely
if stuck, and unknown acknowledgements require reconciliation before restart.
An optional WebSocket-over-proxy client is in local development. A separate
two-client server smoke passed through a synthetic route and fake provider;
this does not identify an endpoint for the already open Desktop chat. The
adapter at installed `e21a9b6` and public `7882afd` passed 19/19 independent
scoped tests on `e21a9b6`; both share tree `97f8113`. Its
optional `websockets==17.4` dependency is installed in the project environment
from the verified wheel. The two-proxy app-server smoke remains a local result,
not an independent rerun. An explicit-socket bridge candidate `ce8e49a` passed
2/2 independent scoped tests. Cleanup fix `ef6f594` passed a 3/3 recheck; a
repeated cancellation could interrupt cleanup, and a final wait error does not
confirm reaping. Shielded cleanup candidate `47bd8d7` passed 6/6 independent
tests; a cleanup error can replace a pending cancellation. Cancellation during
process creation and final wait failure remain outside its guarantee. Installed
`b5b1748` and public `714fc44` share tree `4859dbd`. Child
`64b97b8` locally passed the same isolated app-server
smoke through that bridge with synthetic refresh and image lookup. Its smoke
was source-reviewed but not independently run. Installed `c1da139` and public
`5820561` share tree `12491ce`. The bridge does not discover a Desktop
endpoint. Its caller's source configuration can contact real devices and must
be synthetic for simulation.

Test-only `6863892` connects a loopback Valetudo fixture to the actual
`refresh_default_store`, SQLite, simulated-phone worker/cache, and injection.
Its focused test passed independently in default text-only and explicit JPEG
modes. The revised two-proxy smoke also uses that actual refresh path: locally
it delivered the grid, old/new coordinates and exact retained synthetic JPEG
to a loopback fake provider. It was source-reviewed, not independently run;
environment proxies do not provide OS-level egress isolation. Cleanup child
`e4fb94e` passed the focused recheck and a synthetic failure probe. Installed
`8d53343` and public `61e6d6e5` share tree `3f61a50`. None of these results
demonstrate real model delivery or physical-device compatibility.

A local opt-in app-server smoke now launches the actual CLI as a separate
process twice on Windows, with separate temporary databases and ephemeral threads. Its
loopback Valetudo fixture supplies two positions then intentionally returns an
error, so both CLI runs exit `unavailable`. A later synthetic turn to a fake
provider sees the map, old/new positions and phone-edge event in both modes;
only the explicit image mode includes a JPEG matching the deterministic
simulator output for event 2. That equality does not independently prove
retention of a particular captured frame. The test uses a real separate Codex
app-server binary but no real model or chat; proxy settings are not an OS-level
egress barrier. The CLI runs inside a test-owned Windows Job Object: the wrapper
joins it before spawning, and disarms kill-on-close only after the job reports
the wrapper as its sole active process. Local synthetic process tests cover
wrapper termination and a surviving descendant; OS errors and unexpected job
policies still prevent an unconditional cleanup guarantee. A first wrapper
attempt checked active-process count immediately and failed because Windows had
not yet released an exited process; the revised version waits at most two
seconds before failing closed. Candidate `9f99fb1` passed 2/2 independent
synthetic Windows process tests, including nested-job assignment on this host;
its app-server smoke passed locally but was not independently run. The job
tests do not establish behavior under every outer job policy or OS failure.
Installed `15bef63` and public `8cd86b6f` share tree `aabda76`.

## Research Notes

- A frame sampled from a live video track is not necessarily a separate
  full-resolution still capture: [MDN's `grabFrame`](https://developer.mozilla.org/en-US/docs/Web/API/ImageCapture/grabFrame)
  describes a snapshot of the track. Android's
  [CameraX `ImageCapture`](https://developer.android.com/media/camera/camerax/take-photo)
  can request a still and return it to memory or a file. These APIs alone do not
  specify a remote phone-to-PC command, authenticated pairing, original-frame
  transport or device-specific behavior. CameraX's experimental
  [zero-shutter-lag mode](https://developer.android.com/media/camera/camerax/take-photo/zsl)
  may select a buffered frame closest to the request time; request time alone
  therefore does not prove a new exposure after the request. Sources accessed
  2026-12-10.
- CameraX documentation describes JPEG capture, which is already a compressed
  encoding; retaining the exact received JPEG avoids *additional* recompression
  but is not equivalent to RAW or an uncompressed sensor image. Supported RAW
  output depends on device capability: see the
  [CameraX format API](https://developer.android.com/reference/androidx/camera/core/ImageCapture)
  and [release notes](https://developer.android.com/jetpack/androidx/releases/camera)
  (accessed 2026-12-10). No hardware capability or actual capture was checked.
- A browser camera flow requires a secure context and user permission according
  to [MDN `getUserMedia`](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia);
  a plain HTTP page served from a different LAN IP is not equivalent to
  `localhost`. [VDO.Ninja's relay documentation](https://docs.vdo.ninja/common-errors-and-known-issues/relay-candidate-being-selected)
  describes fallback through TURN, and its
  [privacy details](https://docs.vdo.ninja/help/privacy-and-security-details)
  note signaling/STUN/TURN dependencies even for a self-hosted web page unless
  configured otherwise. Neither a LAN nor a self-hosted page alone proves that
  every connection stays local. Sources accessed 2026-12-10.
- Home Assistant documents an [Android IP Webcam integration](https://www.home-assistant.io/integrations/android_ip_webcam/)
  using a separate Android app. Its documented setup starts a local MJPEG
  stream when the user starts the app's server; this is not evidence that the
  phone captures only when a movement event arrives. Compatibility, background
  behavior, encryption and authentication for the user's phone and app version
  have not been verified. A Home Assistant camera image request can return a
  still image, but this alone does not establish when the frame was captured or
  whether it was cached. See [Home Assistant camera image source](https://github.com/home-assistant/core/blob/dev/homeassistant/components/camera/__init__.py)
  (moving `dev` branch, accessed 2026-12-05). The HA integration page displayed
  version 2026.12.0 during independent review on 2026-12-06. The existing bridge camera-image reader has a 5-MiB
  response cap; it is currently a map-image reader, not a phone integration.
- The Companion [Camera Stream sensor](https://companion.home-assistant.io/docs/core/sensors/)
  described in the cited iOS section is not evidence of an Android feature.
  The user's choice of Home Assistant for the Xiaomi map does not by itself
  select a phone-camera transport. Direct phone-to-PC transport would need its
  own pairing, encrypted/authenticated channel and permission lifecycle; no
  choice or real connection has yet been made (accessed 2026-12-05).
- A local `experiments/slow_home_assistant_probe.py` run on 2026-12-06 used only
  a loopback server and 26 synthetic bytes. The existing HA `_request` returned
  after 6.06 seconds, and a repeat with a response assertion took 6.09 seconds,
  despite its 5-second socket timeout when bytes arrived slowly. These runs
  establish that this timeout is not a total response deadline; timings vary.
  This does not test a real phone or Home Assistant.
  Independent reproduction at `04efa8c` returned in 6.08 seconds (exit 0).
  The probe and documentation are installed at `db485de` and published at
  `9b5f03d`, sharing tree `ac4c343`.
  Python documents this timeout for blocking socket operations, not as a
  total deadline: https://docs.python.org/3.12/library/urllib.request.html#urllib.request.urlopen
  (accessed 2026-12-06). A future phone path needs a
  total deadline and explicit cancellation/cleanup semantics; wrapping an
  arbitrary blocking callback in a timed thread alone would not stop it.
- `experiments/isolated_ha_probe.py` explores a test-owned Windows subprocess
  deadline without changing the HA reader. One local synthetic run stopped the
  slow response after 3s from spawn, while small successful isolated requests
  took roughly 0.58-0.63s versus a direct mean of 0.063s. See
  `ha-deadline-probe.md` for limits, including unbounded parent buffering before
  its size check. It is not a production or physical-device implementation and
  passed independent synthetic reproduction and 3/3 owned-job tests at
  `9d2e9cd`; the independent small-response samples were 0.64-0.91s. Installed
  `c1543fb` and public `6767e5c` share tree `03c49f7`.
- `experiments/bounded_ha_probe.py` explores chunked parent-side reading with a
  limit on its own bytearray, a post-spawn async timeout, and shielded cleanup.
  A local synthetic smoke passed small/1-MiB replies, slow timeout and overflow;
  two focused boundary/cancellation tests passed locally and independently at
  `040a9ac`. Independent fake-process probes also covered repeated cancellation,
  overflow without a partial body, and surfaced kill/wait errors. The buffers
  outside that bytearray, process creation and OS cleanup
  are not covered by a hard memory or total-time guarantee; see
  `ha-deadline-probe.md`. Production HA and phone paths are unchanged.
- Android camera access requires runtime permission and can have foreground
  service restrictions depending on the device and OS version:
  https://developer.android.com/develop/background-work/services/fgs/restrictions-bg-start
  and https://developer.android.com/codelabs/camerax-getting-started
  (accessed 2026-12-05).
- The collaborating chat proposed a request/response phone adapter with an
  event ID echoed in the response, authenticated requests, bounded input and
  output, a total deadline, and an explicit stop. Its example code was not
  accepted as production code: pairing, encryption, server authentication,
  cancellation and cross-device transport remain unresolved. Phone loopback
  is not computer loopback. A token alone does not encrypt image data. No
  Android application or emulator connection was tested.
- For apps targeting Android 14 or later, the documented camera foreground
  service requires the relevant service type and permissions; while-in-use
  permission restrictions generally require starting it while the activity is
  visible, subject to documented exceptions. See
  https://developer.android.com/develop/background-work/services/fgs/service-types#camera
  and https://developer.android.com/develop/background-work/services/fgs/restrictions-bg-start
  (accessed 2026-12-05). This does not establish behavior on a specific device.
- As a sizing example, a [regional Redmi 9 specification](https://www.mi.com/es/redmi-9/specs/)
  lists a 13-megapixel main camera (accessed 2026-12-05). This is not a
  supported-device claim. A native frame may exceed the current
  phone-image input limits; a future adapter needs to request a suitable capture
  size or revisit those limits before real-device use.
- [CameraX resolution selection](https://developer.android.com/reference/kotlin/androidx/camera/view/CameraController)
  treats the requested capture resolution as a hint; actual output may differ.
  [CameraX JPEG quality](https://developer.android.com/reference/androidx/camera/core/ImageCapture.Builder)
  can be configured, but neither a quality setting nor a size hint alone proves
  a frame fits a byte budget. [Pillow draft](https://pillow.readthedocs.io/en/stable/reference/Image.html#PIL.Image.Image.draft)
  can request reduced JPEG decoding. These sources were accessed 2026-12-05;
  real device behavior and peak validation memory remain unverified.
- Browser camera access requires a secure context and user permission:
  https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia
  (accessed 2026-12-05).
- Edge contours can be approximated as polygons, but they are not semantic
  object labels: https://docs.opencv.org/4.x/da/d0c/tutorial_bounding_rects_circles.html
  (accessed 2026-12-05).
- The installed Pillow dependency offers `FIND_EDGES`; its output is a contrast
  image, not object recognition or anonymization:
  https://pillow.readthedocs.io/en/stable/reference/ImageFilter.html
  (accessed 2026-12-05).
- Vision input costs depend on the model, dimensions, and detail level:
  https://developers.openai.com/api/docs/guides/images-vision
  (accessed 2026-12-05). This does not establish costs for every Codex client.
- Current Codex hook documentation describes `additionalContext` as text and
  states that an idle background hook waits for a later user turn rather than
  starting one: https://developers.openai.com/codex/hooks/ (accessed
  2026-12-05). This is documentation, not proof about an already open session.
