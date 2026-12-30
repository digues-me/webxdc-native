<h1 align="center">webxdc-native</h1>

<p align="center">
  <strong>Interactive bot cards for Delta Chat</strong><br>
  Questions, approvals, task progress, settings and live status as webxdc apps. Digues renders them natively, and other Delta Chat clients run the bundled HTML version
</p>

<p align="center">
  <a href="#what-lives-here">What lives here</a> &nbsp;·&nbsp;
  <a href="#how-the-repos-fit">How the repos fit</a> &nbsp;·&nbsp;
  <a href="#cards">Cards</a> &nbsp;·&nbsp;
  <a href="#sdk">SDK</a> &nbsp;·&nbsp;
  <a href="#repo-layout">Repo layout</a> &nbsp;·&nbsp;
  <a href="#credits">Credits</a>
</p>

Writing your own bot? Start with [`docs/bot-guide.md`](docs/bot-guide.md) and [`examples/`](examples/) (TypeScript and Python)

## What lives here

On Delta Chat, each card is a webxdc (`.xdc`) mini-app message whose state updates in place. This repo defines how [chat-primitives](https://github.com/digues-me/chat-primitives) cards travel over Delta Chat ([`spec/core.md`](spec/core.md)):

- Packaging `chat-primitives` cards as `.xdc` files, with a `native.json` manifest so clients know which card they hold
- Fitting card updates into Delta Chat's 8 KB status-update limit
- A compact frame format for live status over webxdc realtime (peer-to-peer, not stored in chat history; the presence anchor is sent once per chat and only replaced on an explicit sync)
- An `index.html` fallback in every pack, so [Parla](https://github.com/trufae/parla) (a GTK Delta Chat client) and other Delta Chat clients without native support still show a working card
- Delta Chat / webxdc messaging cards (`poll`, `sticker-pack`, `sticker-catalog`, `html`) for clients like [Digues](https://github.com/digues-me/digues-ios)
- Ready-to-send `.xdc` packs in `packs/` (including the presence pack, whose bytes must never change; see spec) and the animated avatar pack builder in [`tools/bot-avatar/`](tools/bot-avatar/README.md)

## How the repos fit

```text
chat-primitives       what an interactive card contains and how its state changes, for any chat app
webxdc-native         how those cards travel over Delta Chat, as webxdc (.xdc) messages
webxdc-native-bridge  a CLI and MCP server so an agent you already use can send them
minai                 a complete personal agent built on them
```

- Transport-agnostic specs, schemas and reducers: [chat-primitives](https://github.com/digues-me/chat-primitives)
- Connect an existing agent (Claude Code, Codex, Hermes, OpenClaw): [webxdc-native-bridge](https://github.com/digues-me/webxdc-native-bridge)
- Self-hosted personal agent: [minai](https://github.com/digues-me/minai)

## Cards

### Cards from chat-primitives

| Card | Canonical pack | How clients recognise it | In other clients | Primitive spec |
| --- | --- | --- | --- | --- |
| `ask` | `packs/ask-v1.ask.xdc` | `native.json` | Interactive `index.html` | [chat-primitives `ask` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/ask/v1.md) |
| `assistant-task` | `packs/assistant-task-v1.task.xdc` | `native.json` | Interactive `index.html` | [chat-primitives `assistant-task` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/assistant-task/v1.md) |
| `bot-config` | `packs/bot-config-v1.config.xdc` | `native.json` | Interactive `index.html` | [chat-primitives `bot-config` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/bot-config/v1.md) |
| `presence` | `packs/presence-v1.presence.xdc` | `native.json` (`webxdc_realtime`) | Limited `index.html` | [chat-primitives `presence` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/presence/v1.md) |
| `bot-avatar` | Built with `tools/bot-avatar/` | `native.json` | Static image, also set as the bot's profile photo | [chat-primitives `bot-avatar` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/bot-avatar/v1.md) |

### Delta Chat / webxdc messaging cards

| Card | Status | How clients recognise it | Spec |
| --- | --- | --- | --- |
| `poll` | Shipped | Legacy `source_code_url` (`native.json` planned) | [`spec/types/poll/v1.md`](spec/types/poll/v1.md) |
| `sticker-pack` | Shipped | Legacy `*.stickers.xdc` (`native.json` planned) | [`spec/types/sticker-pack/v1.md`](spec/types/sticker-pack/v1.md) |
| `sticker-catalog` | Shipped | Legacy `*.catalog.xdc` (`native.json` planned) | [`spec/types/sticker-catalog/v1.md`](spec/types/sticker-catalog/v1.md) |
| `html` | Proposal | Sandboxed `card.html` snapshot | [`spec/types/html/v1.md`](spec/types/html/v1.md) |

## SDK

```json
{
  "dependencies": {
    "chat-primitives": "github:digues-me/chat-primitives#v0.3.0",
    "webxdc-native": "github:digues-me/webxdc-native#v0.3.0"
  }
}
```

- `webxdc-native`: 8 KB status-update envelope builders and fitters, realtime frame codec, `bot-avatar` ZIP validator and canonical `.xdc` pack loaders (`getAskXdcBuffer`, `getPresenceXdcBuffer`, `getBotConfigXdcBuffer`, `getAssistantTaskXdcBuffer`)

## Repo layout

- `spec/core.md` and `spec/types/`: Delta Chat / webxdc binding spec and messaging cards (`poll`, `sticker-pack`, `sticker-catalog`, `html`)
- `schemas/` and `fixtures/`: manifest, realtime frame and archive test fixtures
- `src/`: TypeScript webxdc binding (depends on `chat-primitives`)
- `packs/`: canonical `.xdc` packs (with SHA-256 lock on `presence-v1.presence.xdc`)
- `reference/` and `scripts/`: zero-dependency HTML/JS fallbacks and pack scripts
- `tools/bot-avatar/`: animated avatar pack builder
- `tests/`: binding conformance and pack SHA-256 test runner (`npm test`)

## Credits

Made by Marc Güell Segarra in Valls with ❤️ and the help of AI ([ondori.dev](https://ondori.dev/))

Built on [chat-primitives](https://github.com/digues-me/chat-primitives), [webxdc](https://webxdc.org) and [chatmail core](https://github.com/chatmail/core) by the chatmail and [Delta Chat](https://delta.chat) contributors

webxdc-native is independent and not affiliated with Delta Chat

## License

Licensed under the [MIT License](LICENSE)
