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
- A [third-party provider report](https://github.com/openai/codex/issues/42067)
  describes rejection of standalone tool output without a `call_id` in a
  different Codex version and provider. This is a reported compatibility risk,
  not evidence that the user's current client or provider has that failure.
  Test the selected client and provider in isolation before using this route.
- In that protocol source, `additionalContext` has an `untrusted` kind. This is
  a candidate way to label external text, not proof that arbitrary sensor data
  is harmless or that every client supports this experimental field.

These links were accessed on 2026-12-05. A desktop binary was previously
identified as version `0.171.0-alpha.13.2`, but its byte-for-byte correspondence
to the source tag and its current runtime state have not been established.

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

No app-server client, autonomous chat sender, actual image delivery, Android
transport, or phone camera has been implemented or verified by this document.
