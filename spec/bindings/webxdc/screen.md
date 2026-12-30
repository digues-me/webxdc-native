# WebXDC Binding: `screen` v1

Delta Chat / WebXDC transport binding for [`agent-chat-controls` `screen` v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/screen/v1.md).

## 1. Package and manifest

- Canonical pack: `packs/screen-v1.screen.xdc` (<= 64 KB uncompressed)
- Filename hint: `*.screen.xdc`
- `native.json`:

```json
{
  "schema": 1,
  "type": "screen",
  "version": 1
}
```

- Trust boundary: follow [`spec/core.md §4`](../../core.md#4-trust-boundaries-delta-chat). Render natively only for incoming messages in encrypted 1:1 chats with a bot (`isBot == true`) and a valid `native.json`. Never send `screen` cards in groups or broadcasts.
- The bot must re-check that the chat is the expected encrypted 1:1 chat with an allowlisted contact before sending the card and before handling any action (`connect`, `requestControl`, `returnControl`, `release`, `dismiss`).

## 2. Durable status updates

- Snapshots and lifecycle actions travel as WebXDC status updates and must fit within 8,192 UTF-8 bytes.
- Never place video frames, SDP/ICE payloads, or keystrokes in persistent status updates.
- Client actions carry a non-empty `summary` and no `notify`.

## 3. Ephemeral channel (`webxdc_realtime` + WebRTC)

All realtime messages on the `screen` message's own `webxdc_realtime` topic use the shared 21-byte binary header (`type: u8 | sid: 16 bytes | n: u32 BE | body`, total <= 128,000 bytes):

- `type = 0x01`: UTF-8 JSON control, WebRTC signaling (`hello`, `offer`, `answer`, `ping`, `pong`, `bye`, `mode`, `meta`, `ack`), and fallback input events.
- `type = 0x04`: Complete JPEG frame (bot -> client only, body <= 127,979 bytes). Never split across packets; clients display only the newest valid frame.

### Transport negotiation

1. After sending durable `connect` with a fresh 32-hex `sid`, the client sends `0x01` `{"t":"hello","v":1,"caps":["webrtc","jpeg"],"maxW":1280,"maxH":800}` (or `["jpeg"]` in `index.html`).
2. **WebRTC (primary for native clients):** when both sides support `"webrtc"`, the bot gathers full ICE (no trickle) using chatmail core `ice_servers` (including TURN) and sends `0x01` `{"t":"offer","sdp":"..."}` with one `sendonly` video track (H.264/VP8) and one ordered, reliable `input` data channel, repeating every 2 s up to 30 s until answered. The client gathers full ICE and replies `0x01` `{"t":"answer","sdp":"..."}`. Input events travel as UTF-8 JSON over the `input` data channel.
3. **`iroh-frames` (fallback & `index.html`):** when the client advertises only `"jpeg"` or WebRTC fails to establish within the handshake window, the bot streams JPEG frames on `0x04` (adapting quality/scale to stay <= 127,979 bytes, max 2 frames in flight via `ack`) and accepts input events on `0x01`.

## 4. Fallback `index.html`

Because `iroh-frames` runs over `window.webxdc.joinRealtimeChannel()`, the bundled `index.html` (< 20 KB) renders the current snapshot state, streams live JPEG frames, and offers basic click/text/Enter/Tab/Esc control plus "Return control" and "Dismiss" actions for non-Digues Delta Chat clients.
