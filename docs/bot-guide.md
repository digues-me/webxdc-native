# implementer guide (`webxdc-native` binding: `ask`, `presence`, `bot-avatar` v1)

send inline `ask` v1 cards, ephemeral `presence` v1 activity, and animated `bot-avatar` v1 packs directly from a custom Delta Chat or Chatmail bot or channel plugin over JSON-RPC using the [agent-chat-controls](https://github.com/digues-me/agent-chat-controls) `webxdc-native` transport binding (Node.js/TypeScript bots can import `agent-chat-controls/primitives` and `agent-chat-controls/webxdc` directly). if you just want to connect an existing agent (Claude Code, Codex, Hermes, OpenClaw) to your device, use [webxdc-native-bridge](https://github.com/digues-me/webxdc-native-bridge) instead

clients that support `webxdc-native` (like [Digues](https://github.com/digues-me/digues-ios)) draw the card in the message bubble. every other Delta Chat client (including [Parla](https://github.com/trufae/parla) and Delta Chat) falls back to the bundled `index.html`

## security and trust boundary

Delta Chat does not attach a core-verified sender to WebXDC status updates returned by `get_webxdc_status_updates`

- never send `ask` v1 cards in group chats or broadcasts. any member in a group can send a status update and approve a command for someone else. use plain text outside 1:1 chats until signed v2 updates exist
- only send `ask` v1 cards in a 1:1 chat with an authorized user, and enforce your framework's allowlist or approval policy before accepting an answer
- set `bot = "1"` on the bot account (`set_config("bot", "1")`). native v1 clients only draw `ask` cards inline when the message is incoming, the chat is 1:1, the peer has `isBot == true`, and `native.json` at the zip root is valid UTF-8 <= 1,024 bytes
- keep `(accountId, msgId, toolCallId)` paired on the bot. for approvals, never execute from free text alone, and treat `dismiss`, `cancelled`, or timeout (`expired`) as deny

## pack `ask-v1.ask.xdc` once

pack the supplied HTML and JS once and reuse the same ~7 KB `.ask.xdc` file for every prompt

```sh
./scripts/pack-ask-v1.sh
# writes dist/ask-v1.ask.xdc
```

keep `ask-v1.ask.xdc` next to your bot or channel plugin. every prompt sends this same file as a `Webxdc` attachment and updates its state with WebXDC status updates

## sending a prompt and handling the reply

### 1. send `.ask.xdc` and the opening snapshot (`seq: 1`)

validate the snapshot and its UTF-8 byte length (<= 8,192 bytes) before sending the message. then send the file with `viewtype: "Webxdc"` and send `seq: 1` with `state: "open"`:

```json
{
  "payload": {
    "v": 1,
    "seq": 1,
    "state": "open",
    "kind": "question",
    "title": "Timezone test failure",
    "prompt": "2 tests fail under UTC+1. How should I proceed?",
    "selection": "single",
    "options": [
      { "id": "fix", "label": "Fix the tests", "style": "primary" },
      { "id": "skip", "label": "Skip for now" }
    ],
    "allowFreeText": true
  },
  "summary": "2 tests fail under UTC+1. How should I proceed?",
  "document": "Timezone test failure",
  "notify": { "*": "2 tests fail under UTC+1. How should I proceed?" }
}
```

### 2. listen for `WebxdcStatusUpdate` and check the reply

when the user answers, the client sends `payload.action == "answer"`:

```json
{
  "payload": {
    "v": 1,
    "action": "answer",
    "options": ["fix"],
    "text": "Pin UTC in CI too"
  },
  "summary": "Answered"
}
```

if the user cancels without picking an option, the client may send:

```json
{
  "payload": {
    "v": 1,
    "action": "dismiss"
  },
  "summary": "Dismissed"
}
```

validate each action on the bot. drop the whole action if it fails a check

- serialize handling per `(accountId, msgId)` so concurrent events or timeouts never resolve the same card twice
- ignore all updates once a card is terminal (`answered`, `cancelled`, `expired`), and ignore the bot's own echoed updates
- reject `options` that are not a non-empty array of unique, known option IDs (max 1 when `selection == "single"`)
- reject `text` when `allowFreeText == false`, or if stripping control/bidi marks leaves < 1 or > 500 Unicode code points (never truncate)
- allow both `options` and `text` together when `allowFreeText == true`
- only advance `lastSerial` after the terminal echo succeeds, so a failed RPC call can be retried without losing the answer

### 3. echo the terminal snapshot (`seq: 2`)

right after accepting an answer, send `seq: 2` with `state: "answered"`, the sanitized `answer` object, a non-empty `summary`, and no `notify`:

```json
{
  "payload": {
    "v": 1,
    "seq": 2,
    "state": "answered",
    "kind": "question",
    "title": "Timezone test failure",
    "prompt": "2 tests fail under UTC+1. How should I proceed?",
    "selection": "single",
    "options": [
      { "id": "fix", "label": "Fix the tests", "style": "primary" },
      { "id": "skip", "label": "Skip for now" }
    ],
    "allowFreeText": true,
    "answer": {
      "options": ["fix"],
      "text": "Pin UTC in CI too"
    }
  },
  "summary": "Answered: Fix the tests"
}
```

on `dismiss`, cancellation, or timeout, send `seq: 2` with `state: "cancelled"` or `state: "expired"` and leave out `answer` and `notify`

## framework notes

### OpenClaw (TypeScript, `@deltachat/jsonrpc-client`)

- `ask_user` takes 1-3 questions per call: send a single root `ask` card for 1 question, or a batch `questions[]` card for 2-3 questions (generate IDs like `o0`, `o1` and map them back to the original labels)
- tool approvals map to `kind: "approval"`, `selection: "single"`, `primary` and `destructive` buttons, enforcing OpenClaw's approval policy on the authorized 1:1 chat
- subscribe with `dc.getContextEvents(accountId).on("WebxdcStatusUpdate", ({ msgId }) => ...)` and use [`examples/ask-v1-typescript/ask-bot.ts`](../examples/ask-v1-typescript/ask-bot.ts)

### Hermes (Python, `deltachat-rpc-client`)

- Hermes calls its tool `clarify` (1-5 questions, optional choices, long labels). send open-ended questions with no choices as plain text, and group 2-4 choice questions into a batch `questions[]` card (or split 5 questions into two cards) with labels <= 60 code points
- subscribe with `@hooks.on(events.RawEvent(EventType.WEBXDC_STATUS_UPDATE))`, never block inside the hook, and offload sync RPC calls with `asyncio.to_thread` in asyncio gateways
- use [`examples/ask-v1-python/ask_bot.py`](../examples/ask-v1-python/ask_bot.py)

### PicoClaw (Go, raw JSON-RPC)

- PicoClaw's Delta Chat channel (`pkg/channels/deltachat`) is in Go and currently polls `wait_next_msgs`, which does not deliver `WebxdcStatusUpdate`
- add a background `get_next_event_batch` loop watching for `WebxdcStatusUpdate` (`msgId`), then call `get_webxdc_status_updates` and `send_webxdc_status_update` over the same JSON-RPC connection

### long approvals and restarts

- never silently shorten what the user is approving. if a command or diff is over 500 code points, send the full text or file as a normal message first and put a clearly marked excerpt in `details`
- persist `(accountId, msgId, snapshot, lastSerial, toolCallId)` across restarts. on startup, poll every open card and either deliver its answer or close it as `expired`
- JSON Schema alone does not enforce all cross-field and byte-size rules: check unique option `id`s, `approval` only with `selection: "single"`, non-empty `summary` on every snapshot, `notify` only on `seq: 1`, and serialized update <= 8,192 UTF-8 bytes (always use `ensure_ascii=False` in Python)

## live `presence` v1 over `webxdc_realtime`

1. pack the ~3 KB silent anchor once with `./scripts/pack-presence-v1.sh` (writes `dist/presence-v1.presence.xdc`)
2. send the `.presence.xdc` attachment once per 1:1 chat and persist its `msgId` per `(accountId, chatId)`. never reuse a large `.avatar.xdc` as the realtime anchor
3. warm-join persisted anchors on startup (`send_webxdc_realtime_advertisement`), and broadcast `0x01` 21-byte binary control frames (`type | sid | n | utf8-json`) with `send_webxdc_realtime_data`
4. send a short same-`n` retransmit burst (+0.5 s, +1.5 s, +3 s) after state transitions or incoming `WebxdcRealtimeAdvertisementReceived` events, refresh periodic keep-alives at most once every 3 s, and send `kind: "idle"` as soon as a turn finishes or a message goes out

## animated `bot-avatar` v1 packs

1. package `manifest.toml`, `index.html`, `native.json` (`type: "bot-avatar", version: 1`), `avatar.json` (`v: 1`, strictly increasing `rev`), a static `.png`/`.webp` `poster` (`<= 512 KB`, `<= 512x512` px), and 1..8 flat root state files (`.tgs`/`.json` Lottie, `.webp` up to 32 frames, or static `.png`, each `<= 256 KB`), keeping total uncompressed and compressed sizes `<= 1 MB`
2. send the `.avatar.xdc` attachment in the 1:1 chat with `viewtype: "Webxdc"` and update the bot's Delta Chat `selfavatar` from `poster` (best-effort) so chat lists, profile screens, and fallback clients match

## helpers

- Python helper (`deltachat-rpc-client`): [`examples/ask-v1-python/ask_bot.py`](../examples/ask-v1-python/ask_bot.py)
- TypeScript helper (`@deltachat/jsonrpc-client`): [`examples/ask-v1-typescript/ask-bot.ts`](../examples/ask-v1-typescript/ask-bot.ts)

## troubleshooting

if a card shows up as a normal WebXDC bubble instead of a native card:

1. check `get_config("bot") == "1"` on the bot account
2. check that you sent it in a 1:1 chat. groups open `index.html` and should never be used for approvals
3. check `native.json` is at the zip root, valid UTF-8, <= 1,024 bytes, with `schema: 1`, `type: "ask"`, `version: 1`
4. check `seq: 1` passes all validation rules and fits in 8,192 UTF-8 bytes
5. check the bot echoes `seq: 2, state: "answered"` when it accepts `action: "answer"`. until the echo arrives, native cards stay on `Sent`
