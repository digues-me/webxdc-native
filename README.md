<h1 align="center">webxdc-native</h1>

<p align="center">
  <strong>WebXDC / Delta Chat transport binding for <a href="https://github.com/digues-me/chat-primitives">chat-primitives</a></strong><br>
  <code>native.json</code> manifests, 8 KB status-update envelopes, <code>webxdc_realtime</code> framing, canonical <code>.xdc</code> HTML fallbacks, animated avatar tooling, and Delta Chat messaging cards (polls, sticker packs, HTML)
</p>

<p align="center">
  <sub>Binding Spec v1 &nbsp;·&nbsp; TypeScript SDK &nbsp;·&nbsp; Canonical <code>.xdc</code> Packs &nbsp;·&nbsp; MIT</sub>
</p>

<p align="center">
  <a href="#what-lives-here">What lives here</a> &nbsp;·&nbsp;
  <a href="#types">Types</a> &nbsp;·&nbsp;
  <a href="#typescript-sdk">SDK</a> &nbsp;·&nbsp;
  <a href="#repo-layout">Repo layout</a> &nbsp;·&nbsp;
  <a href="#credits">Credits</a>
</p>

- **Looking for the transport-agnostic primitive specs, schemas, and pure reducers?** See [chat-primitives](https://github.com/digues-me/chat-primitives)
- **Want to connect an existing AI agent (Claude Code, Codex, Hermes, OpenClaw) to Delta Chat?** Use [webxdc-native-bridge](https://github.com/digues-me/webxdc-native-bridge)
- **Want a complete self-hosted personal AI agent over Delta Chat?** Use [minai](https://github.com/digues-me/minai)

## What lives here

`webxdc-native` is the **WebXDC / Delta Chat transport layer**:

1. **Transport binding for `chat-primitives`** ([`spec/core.md`](spec/core.md)): `.xdc` packaging, `native.json` manifest validation, 8,192-byte status-update fitting, 21-byte `webxdc_realtime` (Iroh) framing, non-rotating anchor rules, Delta Chat trust boundaries, and zero-dependency `index.html` fallbacks for Parla and Delta Chat.
2. **Delta Chat / WebXDC-native messaging cards**: `poll`, `sticker-pack`, `sticker-catalog`, and `html` (messaging-app interop formats built specifically for WebXDC clients like [Digues](https://github.com/digues-me/digues-ios)).
3. **Tooling & canonical `.xdc` packs**: pinned `.xdc` packs in `packs/` (including the frozen `presence-v1.presence.xdc` Iroh anchor) and the model-agnostic animated avatar pack builder in [`tools/bot-avatar/`](tools/bot-avatar/README.md).

## Types

### Bound `chat-primitives` v1 types

| Type | Canonical pack | Detection in Digues | Fallback in Parla / Delta Chat | Primitive spec |
| --- | --- | --- | --- | --- |
| `ask` | `packs/ask-v1.ask.xdc` | `native.json` | Interactive `index.html` | [chat-primitives `ask` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/ask/v1.md) |
| `assistant-task` | `packs/assistant-task-v1.task.xdc` | `native.json` | Interactive `index.html` | [chat-primitives `assistant-task` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/assistant-task/v1.md) |
| `bot-config` | `packs/bot-config-v1.config.xdc` | `native.json` | Interactive `index.html` | [chat-primitives `bot-config` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/bot-config/v1.md) |
| `presence` | `packs/presence-v1.presence.xdc` | `native.json` (`webxdc_realtime`) | Limited `index.html` | [chat-primitives `presence` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/presence/v1.md) |
| `bot-avatar` | Built with `tools/bot-avatar/` | `native.json` | Static poster (`selfavatar` synced) | [chat-primitives `bot-avatar` v1](https://github.com/digues-me/chat-primitives/blob/main/spec/bot-avatar/v1.md) |

### Delta Chat / WebXDC messaging types

| Type | Status | Detection in Digues | Spec |
| --- | --- | --- | --- |
| `poll` | Shipped | Legacy `source_code_url` (`native.json` planned) | [`spec/types/poll/v1.md`](spec/types/poll/v1.md) |
| `sticker-pack` | Shipped | Legacy `*.stickers.xdc` (`native.json` planned) | [`spec/types/sticker-pack/v1.md`](spec/types/sticker-pack/v1.md) |
| `sticker-catalog` | Shipped | Legacy `*.catalog.xdc` (`native.json` planned) | [`spec/types/sticker-catalog/v1.md`](spec/types/sticker-catalog/v1.md) |
| `html` | Proposal | Sandboxed `card.html` snapshot | [`spec/types/html/v1.md`](spec/types/html/v1.md) |

## TypeScript SDK

```json
{
  "dependencies": {
    "chat-primitives": "github:digues-me/chat-primitives#v0.3.0",
    "webxdc-native": "github:digues-me/webxdc-native#v0.3.0"
  }
}
```

- `webxdc-native` — 8 KB WebXDC envelope builders & fitters, 21-byte realtime frame codec, `bot-avatar` ZIP validator, and canonical `.xdc` pack loaders (`getAskXdcBuffer`, `getPresenceXdcBuffer`, `getBotConfigXdcBuffer`, `getAssistantTaskXdcBuffer`).
- Implementer guide for custom Delta Chat bots: [`docs/bot-guide.md`](docs/bot-guide.md) and [`examples/`](examples/).

## Repo layout

- `spec/core.md` & `spec/types/`: WebXDC binding spec + Delta Chat messaging types (`poll`, `sticker-pack`, `sticker-catalog`, `html`)
- `schemas/` & `fixtures/`: WebXDC manifest, realtime frame, and archive conformance vectors
- `src/`: TypeScript WebXDC binding SDK (depends on `chat-primitives`)
- `packs/`: canonical `.xdc` packs (with mandatory SHA-256 lock on `presence-v1.presence.xdc`)
- `reference/` & `scripts/`: zero-dependency HTML/JS fallbacks and pack scripts
- `tools/bot-avatar/`: animated avatar pack builder
- `tests/`: binding conformance & pack SHA-256 test runner (`npm test`)

## Credits

Made by Marc Güell Segarra in Valls with ❤️ and the help of AI ([ondori.dev](https://ondori.dev/))

Built on [chat-primitives](https://github.com/digues-me/chat-primitives), [WebXDC](https://webxdc.org) and [chatmail core](https://github.com/chatmail/core) by the chatmail and [Delta Chat](https://delta.chat) contributors

webxdc-native is independent and not affiliated with Delta Chat

## License

Licensed under the [MIT License](LICENSE)
