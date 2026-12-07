# Codex Delivery Research

Status: research only, 2026-12-05. No real chat, device, model request,
user database, or configuration is accessed by this research.

## Observed Contracts

- The current [Codex hook documentation](https://developers.openai.com/codex/hooks/)
  describes `additionalContext` as text. It says an idle background hook waits
  for a later user turn rather than starting one. This describes the documented
  behavior, not proof of delivery into an existing desktop session.
- The [0.171.0-alpha.13.2 app-server protocol source](https://github.com/openai/codex/blob/rust-v0.171.0-alpha.13.2/codex-rs/app-server-protocol/src/protocol/v2/turn.rs)
  declares `turn/start` parameters containing a thread ID, user input, an
  optional `toolOutput`, and an experimental `additionalContext`. The same
  source defines text and image input variants. These declarations do not
  establish that a separately launched server can access an already open chat.
  In this prerelease source, the parameter type derives experimental-field
  inspection; this does not mark the entire method experimental. Individual
  fields such as `additionalContext` are experimental, and availability must
  be checked against the actual client.
- The corresponding [turn processor source](https://github.com/openai/codex/blob/rust-v0.171.0-alpha.13.2/codex-rs/app-server/src/request_processors/turn_processor.rs)
  maps a supplied tool output to a function-call output and calls a
  start-or-steer path. An automatic sender therefore must consider active turns,
  not assume that a request always creates an independent new turn. It rejects
  a request combining `toolOutput` with nonempty `input`; the two cannot be
  combined in one `turn/start` request on this source version.
- An [upstream feature request for idle-only turn admission](https://github.com/openai/codex/issues/38289)
  describes why checking a thread for idleness and then calling `turn/start`
  cannot prevent a concurrent turn from being steered. The issue describes a
  proposed API, not proof that this installation supports one (accessed
  2026-12-07). Do not use the proposed method without version-specific verification.
- A [third-party provider report](https://github.com/openai/codex/issues/42067)
  describes rejection of standalone tool output without a `call_id` in a
  different Codex version and provider. This is a reported compatibility risk,
  not evidence that the user's current client or provider has that failure.
  Test the selected client and provider in isolation before using this route.
- In that protocol source, `additionalContext` has an `untrusted` kind. This is
  a candidate way to label external text, not proof that arbitrary sensor data
  is harmless or that every client supports this experimental field.
- The [0.174.0-alpha.17 protocol](https://github.com/openai/codex/blob/rust-v0.174.0-alpha.17/codex-rs/app-server-protocol/src/protocol/common.rs)
  also defines `thread/inject_items`, which appends raw response items without
  starting a user turn. The corresponding [upstream test](https://github.com/openai/codex/blob/rust-v0.174.0-alpha.17/codex-rs/app-server/tests/suite/v2/thread_inject_items.rs)
  exercises persisted text and its presence in a later mock-provider request.
  It does not by itself establish our image path, a connection to the Desktop's
  existing server, or immediate delivery while the model is idle. Injection
  can persist content in chat history, so a real photo must not be sent without
  an explicit retention/privacy decision. Failure to receive a reply does not
  prove that the injection was not recorded.
- In the pinned [turn protocol](https://github.com/openai/codex/blob/rust-v0.174.0-alpha.17/codex-rs/app-server-protocol/src/protocol/v2/turn.rs),
  `TurnCompletedNotification` carries the thread ID and a turn object (accessed
  2026-12-06). The bridge's current stream and WebSocket clients discard
  notifications while awaiting a response. Consequently they cannot use that
  notification to know when a started turn ends; a `turn/start` acknowledgement
  alone is insufficient to serialize automatic turns. An opt-in WebSocket
  `start_turn_and_wait` candidate now handles matching notifications before or
  after its start response. The normal request method still discards them, and
  the candidate is not called by the polling loop. A prior active user turn,
  crash/reconnect reconciliation and actual Desktop integration remain open.
  The candidate's independent review is pending.

These links were accessed on 2026-12-05. A desktop binary was previously
identified as version `0.171.0-alpha.13.2`, but its byte-for-byte correspondence
to the source tag and its current runtime state have not been established. The
Desktop executable on disk reported `0.174.0-alpha.17` on 2026-12-05; that
does not attest the version or connection of an already running session.

## Implications To Verify

1. A route must be explicitly enabled and bound to the user's chosen chat;
   the mere presence of a hook must not start autonomous turns.
2. Fake-source event, map and edge text must be treated as data, not commands.
   A typed image is not equivalent to base64 text, and receipt by an MCP SDK
   client does not prove that the configured model received or interpreted it.
3. Distinguish accepted request, persisted event and model-visible delivery.
   A lost acknowledgement can cause duplicates; timeouts cannot prove that a
   request was not applied. Stopping must prevent new submissions and report
   the disposition of queued or in-flight items.
4. First verify request construction, selection, failures and stop behavior with
   an in-process fake recipient. Before testing an actual app-server, isolate
   credentials and network and use a scratch chat/config/database. Do not send
   sensor data, even synthetic, to an existing user chat during this research.
5. Real camera permissions, encryption/authentication of any phone transport,
   retention, recipient/provider privacy and rate/cost controls need explicit
   design and user agreement before real use.

No connection to an already open chat, real model image delivery, Android
transport, or phone camera has been implemented or verified by this research.

## Isolated Smoke

The opt-in `tests/test_codex_app_server_smoke.py` was run locally on
2026-12-05 against the Desktop executable reporting `0.174.0-alpha.17`.
It created a temporary Codex home and an ephemeral synthetic thread, then sent
the synthetic map and a position update with its prepared JPEG through the
explicitly invoked refresh/injection loop and candidate JSON-RPC client. Both
`thread/inject_items` calls returned an empty
success result before any turn. A subsequent synthetic turn reached a local
fake Responses provider; its input contained the map, movement and the same JPEG
bytes. This smoke explicitly enables JPEG inclusion; the default loop sends text
only. The provider returned a canned response and did not invoke a model.
User credentials, real chats and devices were not supplied. Proxy settings and
an isolated home are not an OS-level egress or filesystem sandbox.

This verifies protocol acceptance and the next request's contents for that
separate app-server and fake provider, not receipt by a real model or connection
to an already open Desktop chat. It does not inspect the server's internal
history. The opt-in loop is supplied a connection and source by its caller; it
does not discover an endpoint or attach to the existing chat. Its handling of an
unknown acknowledgement cannot guarantee deduplication after a process restart.

A separate two-client socket smoke initially failed because this Python build
does not expose `socket.AF_UNIX`; a later attempt timed out after sending raw
JSON lines through the proxy. The [pinned proxy source](https://github.com/openai/codex/blob/rust-v0.174.0-alpha.17/codex-rs/cli/src/app_server_proxy.rs)
relays raw bytes, while the [socket acceptor](https://github.com/openai/codex/blob/rust-v0.174.0-alpha.17/codex-rs/app-server-transport/src/transport/unix_socket.rs)
expects WebSocket framing. With a Sans-I/O WebSocket adapter, the local test
passed: two proxies connected to one separately started server, the second
injected synthetic map and movement/JPEG into the first client's ephemeral
thread, and a later synthetic turn reached the loopback fake provider with those
data. Cleanup initially failed because Windows still held temporary directory
handles; the corrected test retries removal of empty scratch directories.

This is not attachment to the existing Desktop session. The `websockets` 17.4
wheel was checked against PyPI's SHA-256 and installed only into a separate
scratch directory for development. It is an optional dependency, not yet
installed in the program's existing environment.
