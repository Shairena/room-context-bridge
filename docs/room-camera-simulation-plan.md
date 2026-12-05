# Room and Camera Context Plan

## Scope

Build a simulator-first bridge that supplies a textual room map at session start,
position changes with times, and a camera observation associated with each
accepted change. Work with the collaborating chat on code and architecture;
verify the resulting code locally and independently. Do not access physical
devices, live maps, credentials, or the user's existing state during simulation.

## Status

States: pending, in progress, completed, negative result, blocked.

1. **completed** — Baseline and map converter. `bf3b8ad` baseline passed
   56 Python and 5 Node tests. The collaborating chat's image-to-grid prototype
   was adapted and integrated as `84bc184`, with 56/56 independent scoped tests.
   Published snapshot `a0d1d43` has the same tree. Real devices, live model
   delivery and real HA calibration were not tested.
2. **in progress** — Camera pipeline. Owner: Luna; active goal: simulator-backed
   room/camera context; worktree:
   `C:/Users/lalel/.codex/worktrees/camera-context-events/room-context-bridge`.
   On each accepted changed-position event,
   request a frame from a synthetic source, correlate it with position and time,
   and prepare bounded output. Unchanged positions must not trigger captures;
   unavailable frames and failures must remain explicit. Completion requires an
   end-to-end synthetic map/movement/frame/context test.
3. **pending** — Representation research and evaluation. Compare compact
   contours/text with resized images on synthetic fixtures, recording size,
   errors and information lost. Do not assert that edges identify objects or
   imply a fixed token cost. Preserve an explicitly chosen image fallback.
4. **pending** — Phone integration design. Assess a permission-based Android
   camera source for the intended Redmi 9, with explicit start/stop, privacy,
   local transport, and version-specific background restrictions. Device model,
   installed Android version, permissions, and live compatibility remain unverified.
5. **pending** — Independent final acceptance, user-facing documentation,
   coordinated installation, and MIT publication of the reviewed snapshot.

## Current

Stage 2. Map conversion was integrated and published; camera events and
synthetic frame rendering are in progress. Frozen `39735cc` passed 87/87
independent Python tests, but a separate review found that changed HA position
calibration could be mistaken for movement. A fix and clock/opt-out clarifications
are pending independent review and integration. Real phone-camera integration
is not yet implemented. Android/image-processing sources were researched below.

## Next

Finish the synthetic camera event path and its independent verification. Existing
hooks cannot attach images directly; test text output without claiming that a
model has received live data. Then compare representation sizes and information
loss on synthetic fixtures.

## Research Notes

- Android camera access requires runtime permission and can have foreground
  service restrictions depending on the device and OS version:
  https://developer.android.com/develop/background-work/services/fgs/restrictions-bg-start
  and https://developer.android.com/codelabs/camerax-getting-started
  (accessed 2026-12-05).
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
