# Valetudo Adapter Candidate

Status: an experimental read-only HTTP source and partial parser are implemented.
They have been tested with a synthetic local HTTP simulator, not a physical
robot. No robot, broker, account, or user map is needed to run the simulator.

## Why This Candidate

Valetudo describes a local REST interface, MQTT integration, and a unified map
format for its supported robots. Compatibility requires a listed robot with
Valetudo installed; this is not a generic Xiaomi or vacuum protocol. The MQTT
map topic is retained and contains deflated JSON. See the [newcomer guide](https://valetudo.cloud/pages/general/newcomer-guide/),
[supported robots](https://valetudo.cloud/pages/general/supported-robots/), and
[MQTT reference](https://valetudo.cloud/pages/integrations/mqtt/).

The upstream source inspected on 2026-12-03 is pinned to commit
`08162e53081682d56c9e1b053a2df6e579851f9e`. That pin is an investigation
target, not a promise of compatibility with any particular installed release.

## Source Facts

- [ValetudoMap](https://github.com/Hypfer/Valetudo/blob/08162e53081682d56c9e1b053a2df6e579851f9e/backend/lib/entities/map/ValetudoMap.js)
  describes integer map coordinates and dimensions in centimetres, origin at
  the top-left, and `pixelSize` in centimetres.
- [RawMapData](https://github.com/Hypfer/Valetudo/blob/08162e53081682d56c9e1b053a2df6e579851f9e/frontend/src/api/RawMapData.ts)
  represents layers and entities; segment IDs and names may appear in layer
  metadata. Its map metadata includes a version and nonce, not a measurement
  timestamp in the documented type.
- [MapLayer](https://github.com/Hypfer/Valetudo/blob/08162e53081682d56c9e1b053a2df6e579851f9e/backend/lib/entities/map/MapLayer.js)
  expands compressed pixels as triples: starting x, y, and run length.
- [PointMapEntity](https://github.com/Hypfer/Valetudo/blob/08162e53081682d56c9e1b053a2df6e579851f9e/backend/lib/entities/map/entities/PointMapEntity.js)
  defines `robot_position` and an optional angle in degrees, with zero north.
  The cited declaration does not specify the direction of positive rotation.
- The pinned [RobotRouter](https://github.com/Hypfer/Valetudo/blob/08162e53081682d56c9e1b053a2df6e579851f9e/backend/lib/webserver/RobotRouter.js)
  returns `robot.state.map` for its read-only `/state/map` route. Unlike the
  nearby `/state` route, that handler does not call `pollState`. A community
  [usage example](https://github.com/Hypfer/Valetudo/discussions/2438)
  shows the full `GET /api/v2/robot/state/map` path. This establishes neither
  the age of a returned map nor compatibility with every installed version.

## Proposed Boundary

The following describes the intended boundary; not all points are implemented
or validated on hardware:

1. Treat map bytes and labels as untrusted, potentially sensitive home data.
   Bound network response and decompressed sizes and validate structured input
   before allocating pixel grids. The adapter must not read credentials from
   arbitrary files or directly transmit the map to a vendor or cloud service.
   If a user enables the existing Codex MCP or hook, selected room data may be
   delivered to the configured Codex client and model provider; this is a
   separate, explicit data path, not a local-only privacy guarantee.
2. Read only the configured device or broker. Do not send control commands,
   discover unrelated devices, modify firmware, or enable Valetudo for a user.
3. Preserve source coordinate frame and units explicitly. A centimetre-to-metre
   conversion alone does not establish a Cartesian frame or angle convention.
   Do not conflate receive time with the sensor's measurement time.
4. Preserve unknown fields as unknown. Do not infer sensor accuracy, quality,
   room adjacency, heading, or position from an absent field. Current `Pose`
   requires heading, quality, and an observation timestamp, so its contract must
   be resolved before adapting data that lacks them.
5. Segment labels do not establish doorways or connectivity. A graph may contain
   only edges supported by an explicitly tested extraction method; an empty or
   unavailable graph must not be presented as a verified floor plan.
6. Handle stale retained MQTT messages, map replacement, duplicate segment IDs,
   missing robot position, unsupported versions, malformed/truncated data, and
   decompression limits explicitly. Preserve the last valid state on rejection.

## Validation Before Claiming Support

- Use a small synthetic fixture derived from the pinned public schema, marked
  synthetic. Add a real sample only when its owner permits use and its privacy
  and provenance have been reviewed.
- Verify centimetres, axes, cardinal headings, optional values and timestamps
  against the pinned source and fixture, including absent/malformed cases.
- Verify each map layer representation, size limit, and rejection path; test that
  rejected input does not replace persisted state.
- Test read-only ingestion, repeat delivery/deduplication, and source disconnects
  against an isolated mock transport. A real device and supported Valetudo
  version require a separate integration test before any compatibility claim.
- Review how missing heading/quality and timestamp origin are represented in the
  application before treating a successfully decoded map as a complete pose.

The proposed checks are not a completed test report and do not claim that
Valetudo or any hardware has been exercised.

## Proposed Partial-Observation Contract

The standalone `room_context_bridge.valetudo_partial` parser returns an offline
partial observation without reading a device or writing state. Its inclusive
edge check is a local policy, not a confirmed upstream boundary convention.
A future adapter should return a partial observation rather than constructing the current
`RoomState` directly:

| Field | Proposed meaning |
| --- | --- |
| `position_cm` | The single valid robot point as integer x/y in the upstream top-left map frame, or unknown if missing or ambiguous. |
| `angle_degrees` | The upstream angle as a number, or unknown if absent; do not silently substitute zero or assume a rotation direction. |
| `source_observed_at` | An upstream measurement timestamp only when that source actually provides one, otherwise unknown. The inspected map DTO does not declare one. |
| `received_at` | A timezone-aware timestamp supplied when the adapter receives the payload, explicitly distinct from measurement time. |
| `quality` | Upstream-supported quality only when available; otherwise unknown, not automatically `ok`. |
| `map` | A separately validated map payload and source version. Distinguish an absent map, unknown connectivity, and a known graph with no edges. |

`RoomState` currently requires a numeric heading, a quality value from a fixed
set, and `observed_at`. Therefore the partial observation must not be written
as a complete `RoomState` until an explicit, tested representation for those
unknowns and the distinction between observation and receipt time exists.
Retained MQTT delivery can be old: `received_at` does not prove freshness.

For acceptance, synthetic tests must distinguish a real zero angle from a
missing angle; a missing point from a point at `[0, 0]`; absent or ambiguous
robot points from a valid single point; and source timestamp from receive
timestamp. Test non-integer or non-pair coordinates, a point outside the stated
map bounds, and angles that are non-finite or outside the documented range;
do not silently clamp, and make any rejection or partial-result policy explicit.
Test that an absent map, unknown connectivity and a verified empty edge set do
not collapse into the same representation. The current `RoomMap.edges` field
alone cannot express that distinction.

A retained payload with no source timestamp must leave measurement freshness
unknown even when receipt time is known; it must not replace the last valid
complete state without an explicit, tested policy. A rejected or incomplete
payload must not overwrite that state. Any future model change must also test
serialization, history ordering/deduplication, MCP output, and hook output with
unknown fields.

## Synthetic Research Fixture

`tests/fixtures/valetudo_synthetic_map_v2.json` is hand-authored from the pinned
source above. All coordinates, labels, and its nonce are invented; it is not a
capture from a home or robot. It contains one three-pixel segment and a robot
point at the middle pixel's coordinate, with north-facing angle zero. It has
no measurement timestamp. The accompanying fixture test checks internal
arithmetic only; it is not an upstream conformance or adapter test.
