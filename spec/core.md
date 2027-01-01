# WebXDC Transport Binding (`webxdc-native` v1)

This document specifies how [Chat Primitives](https://github.com/digues-me/agent-chat-controls/blob/main/spec/core.md) are carried over [WebXDC](https://webxdc.org) and Delta Chat without modifying the Delta Chat core.

## 1. Package format (`.xdc`)

A `webxdc-native` file is a normal WebXDC zip archive with these files at the root:

- `manifest.toml` (standard WebXDC manifest)
- `index.html` (working web fallback for clients that ignore `native.json`)
- `native.json` (UTF-8 JSON, max 1,024 bytes)
- optional assets (`icon.png`, `reduce.js`, etc.)

Unless a primitive binding overrides it (such as `bot-avatar` or `html`), keep the uncompressed archive under 64 KB so clients can inspect it synchronously without layout shift.

- Interactive durable types (`ask`, `bot-config`, `assistant-task`, `poll`, `form`) ship full interactive `index.html` fallbacks using the same pure reducer as native clients
- Native-only (`secret`, `screen`, `terminal`) or silent anchor/asset types (`presence`, `bot-avatar`) ship a static status or notice page

### Filename hints

A type may suggest a filename suffix (`.ask.xdc`, `.config.xdc`, `.task.xdc`, `.presence.xdc`, `.avatar.xdc`). Clients may use it to reserve layout space on the first frame before opening the zip, and must inspect `native.json` to decide whether to render natively.

## 2. `native.json` manifest

Schema: [`schemas/native-manifest.v1.schema.json`](../schemas/native-manifest.v1.schema.json).

```json
{
  "schema": 1,
  "type": "ask",
  "version": 1
}
```

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `schema` | integer | yes | must be `1`. Any other value disables native rendering |
| `type` | string | yes | lowercase ASCII matching `^[a-z][a-z0-9-]{0,31}$` |
| `version` | integer | yes | integer `>= 1`. Reject anything higher than what the client supports |

- `native.json` only declares format compatibility; it grants no network, file, contact, or account access
- A type may require extra top-level fields in `native.json`, such as `aspectRatio` in `html` v1
- Every client MUST ignore unknown top-level fields, including fields for types it does not support (preserving forward compatibility for extensions such as `signer_pk`)
- When a breaking change bumps `version` (`1` -> `2`), older clients see an unsupported version and fall back to `index.html`
- Never duplicate package revision (`rev`) into `native.json`; keep `rev` inside the type's own payload manifest (`avatar.json`, `stickers.json`) and republish silently only when `localRev > lastPublishedRev`
- If `native.json` is missing, over 1,024 bytes, invalid JSON, or fails validation, treat the message as a normal WebXDC attachment

## 3. Durable channel: status updates

Durable primitive snapshots and actions travel via `send_webxdc_status_update` / `get_webxdc_status_updates`:

- Envelope fields: `{ payload, summary?, document?, notify? }`
- **Ordering and deduplication**: Delta Chat deduplicates incoming updates by `uid` and assigns each device a local monotonically increasing `serial` cursor based on IMAP arrival order (`get_webxdc_status_updates`). Because `serial` is local, single-authority controls rely on `seq` and terminal-state precedence (not `serial`) for convergence
- **Byte budget**: the complete serialized JSON passed to `send_webxdc_status_update` MUST fit within **8,192 UTF-8 bytes**
- For `ask`, senders must verify both the opening snapshot and worst-case terminal echo fit within 8,192 UTF-8 bytes before sending
- For `bot-config` and `assistant-task`, senders apply the primitive's degradation order so every emitted envelope stays `<= 8,192` UTF-8 bytes

## 4. Trust boundaries (Delta Chat)

Delta Chat does not attach a core-verified sender to individual WebXDC status updates or realtime frames:

- For **single-authority bot** primitives, clients MUST render natively only when all four checks pass:
  1. The message is incoming (not sent by the local user) and its actual sender is the bot contact
  2. The chat is either:
     - a 1:1 (`Single`) chat, or
     - a strictly 2-member private group (`Group`) containing only the local user (`self`) and 1 bot (`isBot == true`), accepted and encrypted, with zero other members
  3. The peer contact is a bot (`isBot == true`)
  4. `native.json` is valid and matches a supported `(type, version)`
- **Irreversible downgrade on 3rd member**: if a 3rd member ever joins a 2-member private bot group, both client and bot MUST immediately revoke single-authority trust, suspend pending bot operations/presence, and fall back to ordinary group presentation. Clients MUST NOT automatically restore single-authority trust or subbot presentation if membership later shrinks back to 2 (former members may still hold historical updates and realtime anchors)
- **Explicit subbot presentation**: a 2-member private bot group enters subbot presentation mode (hiding group chrome, sender prefixes, and group actions while attributing the parent bot in chat info) only when the bot explicitly signals it in that chat via a per-chat `bot-avatar` v1 pack or an optional `"subbot": true` field on `bot-config` snapshots. Clients cache the verified per-chat association per `(accountId, chatId)` so the first frame renders without layout shift
- Outside those conditions (e.g. multi-human group chats without signed updates), v1 clients fall back to the normal WebXDC bubble
- Bots MUST independently authorize every incoming mutation against an authorized, encrypted 1:1 chat or strictly 2-member single-owner private group, and never infer identity from `sid`, `voter`, `by`, or presence frames
- Planned v1-compatible extensions: signed updates (`signer_pk` in `native.json` + `sig` on updates) for bot-authored group cards only (note: `signer_pk` cannot authenticate individual human voters in groups; verified multi-party voting requires upstream Delta Chat core sender attribution)

## 5. Ephemeral channel: `webxdc_realtime` (Iroh)

Ephemeral primitives (`presence`, `assistant-task` ticks, `screen`, `terminal`) travel over Delta Chat's `webxdc_realtime` (Iroh) gossip channel. The core strips sequence numbers and sender identity, may drop messages under load, and never replays them.

All `webxdc_realtime` types share the 21-byte binary framing below. Session-based types (`screen`, `terminal`) use the `connect`/`hello` session binding and 5 s `ping` heartbeat; broadcast types (`presence`) skip the handshake and heartbeat and define their own TTL rules in their primitive spec.

### Binary framing (21-byte header)

Every `webxdc_realtime` message has a 21-byte header followed by the body (total message `<= 128,000` bytes):

- `type` (1 byte): `0x01` UTF-8 JSON control, `0x02` PTY output bytes (bot only), `0x03` PTY input bytes (client only), `0x04` one complete JPEG frame (bot only)
- `sid` (16 raw bytes; 32 lowercase hex chars in JSON)
- `n` (uint32 big-endian, strictly increasing per sender and `sid`, starting at `0`)
- `body` (0 to 127,979 bytes)

Drop unknown types, wrong-direction types, malformed headers, and duplicate or out-of-order `n`.

### Session binding (`sid`) & heartbeat (`screen`, `terminal`)

- Each client connection attempt generates a fresh `sid`: 16 random bytes (32 lowercase hex chars in JSON status updates, 16 raw bytes in realtime frames). `sid` tells overlapping or stale sessions apart; it does not authenticate the user
- The bot transitions a card to `active` only after receiving a realtime `{"t":"hello"}` with the matching `sid` within 30 s of handling `connect`. Until then, the bot attaches nothing and accepts no input
- `active` snapshots carry the current `sid`. Only one controller can be active at a time; a newly completed handshake replaces the previous one, and a client closes its viewer if it sees a different `sid`
- Both sides drop any frame or action whose `sid` does not match the current session
- Both sides send `{"t":"ping"}` (`0x01`) every 5 s while connected (over the WebRTC `input` data channel when WebRTC is active, otherwise over `webxdc_realtime`)
- If no valid frame arrives for 15 s, or on `disconnect`, the bot transitions `active` back to `waiting`, releases any held keys or pointer buttons, and keeps automation paused until `release`, `dismiss`, or `expiresAt` (so switching to a 2FA app does not abort the session)

### Anchor rules (`presence` and `capabilities`)

- **Realtime anchors do not rotate:** NEVER re-send `.presence.xdc` for additive changes or rebuild its bytes silently, because a new message creates a new Iroh gossip topic and disconnects peers until they receive and join it. Evolve `presence` and `capabilities` inside `0x01` JSON frames while keeping the anchor's `native.json` fixed at `{schema: 1, type: "presence", version: 1}` and its canonical pack bytes frozen
- **Capability advertisement (`capabilities` v1):** in **1:1 bot chats only**, a native client may send an ephemeral `0x01` control frame (`{"v":1,"t":"capabilities","controls":{...},"ttlMs":300000}`) over the existing `.presence.xdc` realtime topic when joining the topic and periodically while active. Because each device uses its own `sid`, bots cache advertised capabilities per `(accountId, chatId, sid)` with TTL expiry. Capabilities are strictly advisory (never an authorization boundary) and MUST NOT be broadcast in group chats or to human contacts
- **Breaking realtime upgrades (`v1` -> `v2`):** send a separate `version: 2` anchor and dual-bind both topics, sending v1 frames on the old topic and v2 frames on the new one until the peer shows v2 support (for example via `capabilities` v1). Clients that understand v2 bind to v2 and ignore v1 frames from the same peer
- Never combine `bot-avatar` and `presence` into one attachment

## 6. Asset & legacy binding rules

- **`bot-avatar`**: archive decompression limits, zip-slip path checks, uncompressed video storage, and syncing Delta Chat's profile photo from `flat` (falling back to `poster`) are WebXDC/Delta Chat binding rules. In a 1:1 DM, the bot syncs account-wide `selfavatar`; in a 2-member private subbot group, the bot MUST sync only that group's chat profile image (`setChatProfileImage`) and MUST NOT overwrite the bot account's global `selfavatar` or global cached pack
- **Legacy detection (binding-only)**:
  - `poll` v1: legacy detection via `source_code_url` until `native.json` is adopted
  - `sticker-pack`: legacy `*.stickers.xdc` + valid `stickers.json`
  - `sticker-catalog`: legacy `*.catalog.xdc` + internal `index.json` v2
  - Legacy detectors must never leak into the transport-agnostic primitive registry
