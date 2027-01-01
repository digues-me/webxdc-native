# Agent Guidelines for webxdc-native

## Architecture & Ecosystem parity
- This repo is the **WebXDC / Delta Chat transport binding** for `/Volumes/development/projects/agent-chat-controls` (`digues-me/agent-chat-controls`), plus Delta Chat-specific messaging cards (`poll`, `sticker-pack`, `sticker-catalog`, `html`).
- Transport-agnostic primitive specs, schemas, fixtures, and pure reducers live in `/Volumes/development/projects/agent-chat-controls` — never duplicate them here.
- Whenever you change transport behavior, canonical `.xdc` packs, or envelopes here, bump the release tag (`v0.x.y`) and update downstream consumers:
  - `/Volumes/development/projects/webxdc-native-bridge`
  - `/Volumes/development/projects/minai` (deploy with `./scripts/deploy-vm.sh --install` when dependency changes)
  - `/Volumes/development/projects/digues` (Swift WebXDC client)

## Verification
- Always run `npm run typecheck && npm run build && npm test`.
- Never silently rebuild `packs/presence-v1.presence.xdc`: changing its bytes rotates Iroh gossip topics on live chats.
- **Transport rule for bots/bridges:** whenever a card type requires an opening status update (`seq: 1`), bots and bridges MUST bundle the opening update into the `.xdc` message using the Delta Chat draft flow (`miscSetDraft` -> `getDraft` -> `sendWebxdcStatusUpdate` -> `miscSendDraft`, serialized per `chatId`) rather than `sendMsg` + `sendWebxdcStatusUpdate`, so clients receive the `.xdc` and `seq: 1` in a single email without flashing the raw attachment.
