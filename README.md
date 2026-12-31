# webxdc-native

Send interactive [agent-chat-controls](https://github.com/digues-me/agent-chat-controls) over Delta Chat as [webxdc](https://webxdc.org) mini-apps

A bot sends one `.xdc` file. Any client that implements the spec (such as [Digues](https://digues.me) on iOS and macOS, with Android in early alpha) reads `native.json` and renders the card natively. Other Delta Chat clients open the bundled `index.html`, where you can answer the exact same card

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/one-pack-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/one-pack-light.svg">
    <img src="assets/one-pack-light.svg" width="820" alt="One ask-v1.ask.xdc archive contains native.json, manifest.toml, reduce.js and index.html. Digues reads native.json to render a native card; other Delta Chat clients run index.html in the webxdc viewer to show the same approval">
  </picture>
</p>

Writing your own bot? Start with [`docs/bot-guide.md`](docs/bot-guide.md) and [`examples/`](examples/) (TypeScript and Python)

## How a card travels

A background task can report a new step and stream live progress updates. If you lose your connection, the last saved step arrives when you reconnect while live ticks are simply dropped

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/channels-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/channels-light.svg">
    <img src="assets/channels-light.svg" width="820" alt="Comparison of Delta Chat's two delivery channels when offline: 8 KB status updates are saved and delivered after reconnecting, while 21-byte webxdc_realtime frames are dropped and never replayed">
  </picture>
</p>

- **Status updates** carry questions, answers, settings and task checkpoints. Each complete JSON envelope must fit within 8,192 UTF-8 bytes
- **Realtime frames** carry live status and progress ticks over `webxdc_realtime` with a 21-byte header + body. Frames can be dropped and are never replayed
- **Presence anchor:** send `packs/presence-v1.presence.xdc` once per chat and never rebuild or replace its bytes unless the user triggers an explicit sync (changing the file creates a new realtime topic). In 1:1 bot chats, native clients also send an advisory `capabilities` v1 `0x01` frame on this same topic so bots can detect support for native-only controls such as `secret` v1

## Trust

Delta Chat does not attach a verified sender to individual webxdc status updates or realtime frames

- Native bot cards require an incoming message in a 1:1 chat with a bot (`isBot == true`) and a valid, supported `native.json` manifest
- Bots must independently verify that the encrypted 1:1 chat is authorized before accepting any action
- Never rely on `presence` frames or `ask` cards in group chats for authorization decisions

Full packaging, validation and framing rules live in [`spec/core.md`](spec/core.md)

## Cards

### From agent-chat-controls

[agent-chat-controls](https://github.com/digues-me/agent-chat-controls) defines the JSON schemas and pure reducers. This repository ships the ready-to-send Delta Chat packs and zero-dependency HTML fallbacks

| Card | Canonical pack | Channel | In other clients | Spec |
| --- | --- | --- | --- | --- |
| `ask` | [`ask-v1.ask.xdc`](packs/ask-v1.ask.xdc) | Status updates | Interactive `index.html` | [ask v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/ask/v1.md) |
| `assistant-task` | [`assistant-task-v1.task.xdc`](packs/assistant-task-v1.task.xdc) | Status updates + realtime | Interactive `index.html` | [assistant-task v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/assistant-task/v1.md) |
| `bot-config` | [`bot-config-v1.config.xdc`](packs/bot-config-v1.config.xdc) | Status updates | Interactive `index.html` | [bot-config v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/bot-config/v1.md) |
| `presence` | [`presence-v1.presence.xdc`](packs/presence-v1.presence.xdc) | Realtime frames | Limited `index.html` | [presence v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/presence/v1.md) |
| `bot-avatar` | Built with [`tools/bot-avatar/`](tools/bot-avatar/README.md) | Asset pack | Static image, also set as profile photo | [bot-avatar v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/bot-avatar/v1.md) |
| `secret` | [`secret-v1.secret.xdc`](packs/secret-v1.secret.xdc) | Status updates (sealed) | Static notice (native required) | [secret v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/secret/v1.md) |
| `form` | [`form-v1.form.xdc`](packs/form-v1.form.xdc) | Status updates | Interactive `index.html` | [form v1](https://github.com/digues-me/agent-chat-controls/blob/main/spec/form/v1.md) |

### Delta Chat messaging cards

These cards are specific to Delta Chat and webxdc clients and live directly in this repository

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/messaging-cards-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/messaging-cards-light.svg">
    <img src="assets/messaging-cards-light.svg" width="820" alt="Four Delta Chat messaging cards defined in webxdc-native: poll with vote bars, sticker-pack with preview grid, sticker-catalog with search, and sandboxed html snapshot">
  </picture>
</p>

| Card | Status | How clients recognise it | Spec |
| --- | --- | --- | --- |
| `poll` | Shipped | Legacy `source_code_url` (`native.json` planned) | [`spec/types/poll/v1.md`](spec/types/poll/v1.md) |
| `sticker-pack` | Shipped | Legacy `*.stickers.xdc` (`native.json` planned) | [`spec/types/sticker-pack/v1.md`](spec/types/sticker-pack/v1.md) |
| `sticker-catalog` | Shipped | Legacy `*.catalog.xdc` (`native.json` planned) | [`spec/types/sticker-catalog/v1.md`](spec/types/sticker-catalog/v1.md) |
| `html` | Shipped | `native.json` (`type: "html"`, `aspectRatio`) + `card.html` | [`spec/types/html/v1.md`](spec/types/html/v1.md) |

## TypeScript SDK

Requires Node.js 22.18 or later

```json
{
  "dependencies": {
    "agent-chat-controls": "github:digues-me/agent-chat-controls#v0.6.0",
    "webxdc-native": "github:digues-me/webxdc-native#v0.6.0"
  }
}
```

```ts
import {
  buildOpenApprovalSnapshot,
  buildStatusUpdateEnvelope,
  getAskXdcBuffer,
} from "webxdc-native";

const card = buildOpenApprovalSnapshot({
  title: "Send email",
  prompt: "Send reply to ana@example.org?",
  details: "Friday at 7 works great!",
  approveLabel: "Send it",
  denyLabel: "Don't send",
});
if (!card.ok) throw new Error(card.error);

const pack = getAskXdcBuffer();
const update = buildStatusUpdateEnvelope(card.snapshot, { isOpening: true });
// Attach `pack` as a webxdc message, then send `update` via send_webxdc_status_update
```

- **Packs:** `getAskXdcBuffer`, `getAssistantTaskXdcBuffer`, `getBotConfigXdcBuffer`, `getPresenceXdcBuffer`, `getSecretXdcBuffer`, `getFormXdcBuffer`
- **Envelopes:** `buildStatusUpdateEnvelope`, `checkWorstCaseAskEnvelopeBytes`, `fitBotConfigSnapshot`, `fitAssistantTaskEnvelope`, `buildSecretEnvelope`, `buildFormEnvelope`
- **Realtime:** `encodeControlFrame`, `decodeControlFrame`, `reducePresenceFrames`, `encodeCapabilitiesFrame`, `decodeCapabilitiesFrame`, `reduceCapabilitiesFrames`
- **HTML cards:** `parseHtmlManifest`, `validateHtmlArchiveEntries`, `extractHtmlSpokenText`
- **Avatars:** `validateBotAvatarXdcFile`, plus the pack builder in [`tools/bot-avatar/`](tools/bot-avatar/README.md)

## How the repos fit

```text
agent-chat-controls   how an agent asks, reports and hands control to a human, for any chat app
webxdc-native         how those controls travel over Delta Chat, as webxdc (.xdc) messages
webxdc-native-bridge  a CLI and MCP server so an agent you already use can send them
minai                 a complete personal agent built on them
```

- Transport-agnostic specs, schemas and reducers: [agent-chat-controls](https://github.com/digues-me/agent-chat-controls)
- Connect an existing agent (Claude Code, Codex, Hermes, OpenClaw): [webxdc-native-bridge](https://github.com/digues-me/webxdc-native-bridge)
- Self-hosted personal agent: [minai](https://github.com/digues-me/minai)
- Native client: [Digues](https://digues.me) (iOS and macOS; Android in early alpha)

## Repo layout

- `spec/core.md` and `spec/types/`: Delta Chat / webxdc binding spec and messaging cards
- `schemas/` and `fixtures/`: manifest, realtime frame and archive test fixtures
- `src/`: TypeScript webxdc binding (depends on `agent-chat-controls`)
- `packs/`: canonical `.xdc` packs (with SHA-256 lock on `presence-v1.presence.xdc`)
- `reference/` and `scripts/`: zero-dependency HTML/JS fallbacks and pack scripts
- `tools/bot-avatar/`: animated avatar pack builder
- `docs/` and `examples/`: end-to-end bot guide and TypeScript/Python examples
- `tests/`: binding conformance and pack SHA-256 test runner (`npm test`)

## Credits

Made by Marc Güell Segarra in Valls with ❤️ and the help of AI ([ondori.dev](https://ondori.dev/))

Built on [agent-chat-controls](https://github.com/digues-me/agent-chat-controls), [webxdc](https://webxdc.org) and [chatmail core](https://github.com/chatmail/core) by the chatmail and [Delta Chat](https://delta.chat) contributors. webxdc-native is independent and not affiliated with Delta Chat

## License

Licensed under the [MIT License](LICENSE)
