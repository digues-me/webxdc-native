import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { validateSchema } from "./json-schema.mjs";
import { validateBotAvatarArchive } from "../reference/bot-avatar/v1/parse.js";
import {
  buildAssistantTaskSnapshot,
  buildOpenSecretSnapshot,
  buildWaitingScreenSnapshot,
  buildWaitingTerminalSnapshot,
  parseFormSnapshot,
  utf8ByteLength,
} from "agent-chat-controls";
import {
  buildAssistantTaskEnvelope,
  buildBotConfigEnvelope,
  buildFormActionEnvelope,
  buildFormEnvelope,
  buildOpenQuestionSnapshot,
  buildScreenActionEnvelope,
  buildScreenEnvelope,
  buildSecretEnvelope,
  buildStatusUpdateEnvelope,
  buildTerminalActionEnvelope,
  buildTerminalEnvelope,
  checkWorstCaseFormEnvelopeBytes,
  decodeJpegFrame,
  decodeTerminalInputFrame,
  decodeTerminalOutputFrame,
  encodeControlFrame,
  encodeJpegFrame,
  encodeTerminalInputFrame,
  encodeTerminalOutputFrame,
  fitBotConfigSnapshot,
  generateSecretHandoffKeyPair,
  getAskXdcBuffer,
  getAssistantTaskXdcBuffer,
  getBotConfigXdcBuffer,
  getFormXdcBuffer,
  getPresenceXdcBuffer,
  getScreenXdcBuffer,
  getSecretXdcBuffer,
  getTerminalXdcBuffer,
  REALTIME_MAX_BODY_BYTES,
  reducePresenceFrames,
  sealSecretValues,
  unsealSecretValues,
} from "../dist-ts/index.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const primitivesRoot = path.dirname(fileURLToPath(import.meta.resolve("agent-chat-controls/package.json")));

function sha256Hex(buf) {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function assertMatchesSchema(schema, value, label) {
  const errors = validateSchema(schema, value);
  assert.deepEqual(errors, [], `Schema validation failed for ${label}:\n  ${errors.join("\n  ")}`);
}

// 1. Load & parse all WebXDC binding schemas + primitive schemas from agent-chat-controls.
const schemas = new Map();
for (const file of fs.readdirSync(path.join(root, "schemas"))) {
  if (!file.endsWith(".json")) continue;
  schemas.set(file, JSON.parse(fs.readFileSync(path.join(root, "schemas", file), "utf8")));
}
const manifestSchema = schemas.get("native-manifest.v1.schema.json");
const presenceSchema = JSON.parse(
  fs.readFileSync(path.join(primitivesRoot, "schemas/presence.v1.schema.json"), "utf8"),
);
const avatarSchema = JSON.parse(
  fs.readFileSync(path.join(primitivesRoot, "schemas/bot-avatar.v1.schema.json"), "utf8"),
);

// 2. Validate reference/*/v1/native.json manifests.
for (const expected of [
  { dir: "reference/ask/v1", type: "ask", version: 1 },
  { dir: "reference/presence/v1", type: "presence", version: 1 },
  { dir: "reference/bot-avatar/v1", type: "bot-avatar", version: 1 },
  { dir: "reference/bot-config/v1", type: "bot-config", version: 1 },
  { dir: "reference/assistant-task/v1", type: "assistant-task", version: 1 },
  { dir: "reference/secret/v1", type: "secret", version: 1 },
  { dir: "reference/screen/v1", type: "screen", version: 1 },
  { dir: "reference/form/v1", type: "form", version: 1 },
  { dir: "reference/terminal/v1", type: "terminal", version: 1 },
]) {
  const raw = fs.readFileSync(path.join(root, expected.dir, "native.json"));
  assert.ok(raw.byteLength <= 1024, `${expected.dir}/native.json exceeds 1024 bytes`);
  const manifest = JSON.parse(raw.toString("utf8"));
  assertMatchesSchema(manifestSchema, manifest, `${expected.dir}/native.json`);
  assert.equal(manifest.schema, 1);
  assert.equal(manifest.type, expected.type);
  assert.equal(manifest.version, expected.version);
}

// 3. Unconditionally lock all 4 canonical .xdc packs (especially presence-v1 Iroh anchor).
assert.equal(
  sha256Hex(getPresenceXdcBuffer()),
  "3e0f944be4e96f53f20a92141e36a96fc5ce23fa727b04594e29d19315bf7f57",
  "packs/presence-v1.presence.xdc bytes changed! Never rebuild presence-v1 anchor silently.",
);
assert.equal(
  sha256Hex(getBotConfigXdcBuffer()),
  "2ad359e6dc5c881282574a67ca30ae5554608281a6a50d0c8ec4941a16c72bee",
);
assert.equal(
  sha256Hex(getAssistantTaskXdcBuffer()),
  "7a0811a82c20adce37a3612ef4ff75a16d37cd6908be9968b281e3f4c75ad9ff",
);
assert.equal(
  sha256Hex(getAskXdcBuffer()),
  "9ec4299f02c3f04c0986a7ad3d59536511ff749dbaf79017e0fafaef9e382ada",
);
assert.equal(
  sha256Hex(getSecretXdcBuffer()),
  "34e14a528a78b72419852156b7a0c43dca640e1f430f3ea73579a8661c4fbfc6",
);
assert.equal(
  sha256Hex(getScreenXdcBuffer()),
  "cacaef7b665302e2825ec42c81db85ad741f96f12a7f90b98e5ece7d3e82128f",
);
assert.equal(
  sha256Hex(getFormXdcBuffer()),
  "75fc4e2a15f8fd4c02c3f85c3ed947bc62e81b2ac4fbb546a5ef7d68a67ae3db",
);
assert.equal(
  sha256Hex(getTerminalXdcBuffer()),
  "091766bd00711f196bdb4691140454432394ff760f9ac3aaa87a96f3707fbde0",
);
console.log("PASS  all 8 canonical .xdc pack SHA-256 locks");

// 4. Auto-discover and run all WebXDC binding fixtures.
let passed = 0;
const fixturesDir = path.join(root, "fixtures");
const topFiles = fs.readdirSync(fixturesDir).filter((f) => f.endsWith(".json")).sort();
for (const file of topFiles) {
  const f = JSON.parse(fs.readFileSync(path.join(fixturesDir, file), "utf8"));
  if (file === "presence-binary-frame.json") {
    for (let i = 0; i < f.frames.length; i += 1) {
      assertMatchesSchema(presenceSchema, f.frames[i].payload, `fixtures/${file} frames[${i}]`);
    }
    const encoded = f.frames.map((fr) => encodeControlFrame(fr.sid, fr.n, fr.payload));
    assert.deepEqual(reducePresenceFrames(encoded, f.opts), f.expected);
  } else if (file === "native-manifests.json") {
    for (let i = 0; i < f.valid.length; i += 1) {
      assertMatchesSchema(manifestSchema, f.valid[i], `fixtures/${file} valid[${i}]`);
    }
    for (let i = 0; i < f.invalid.length; i += 1) {
      assert.ok(validateSchema(manifestSchema, f.invalid[i]).length > 0);
    }
  } else {
    assert.fail(`Unhandled WebXDC binding fixture: fixtures/${file}`);
  }
  console.log(`PASS  fixtures/${file}: ${f.name}`);
  passed += 1;
}

const avatarArchiveDir = path.join(fixturesDir, "bot-avatar-archive");
for (const file of fs.readdirSync(avatarArchiveDir).filter((f) => f.endsWith(".json")).sort()) {
  const f = JSON.parse(fs.readFileSync(path.join(avatarArchiveDir, file), "utf8"));
  if (Array.isArray(f.invalidCases)) {
    for (const c of f.invalidCases) {
      assert.equal(validateBotAvatarArchive(c.manifest, c.entries), null, `Expected rejection in ${file}: ${c.reason}`);
    }
  } else if ("manifest" in f && "entries" in f) {
    assertMatchesSchema(avatarSchema, f.manifest, `fixtures/bot-avatar-archive/${file}`);
    assert.deepEqual(validateBotAvatarArchive(f.manifest, f.entries), f.expected);
  } else {
    assert.fail(`Unknown bot-avatar archive fixture shape: ${file}`);
  }
  console.log(`PASS  fixtures/bot-avatar-archive/${file}: ${f.name}`);
  passed += 1;
}

// 5. Verify 8,192-byte WebXDC envelope caps across ask, bot-config, and assistant-task.
{
  const q = buildOpenQuestionSnapshot({
    title: "Check",
    prompt: "Continue?",
    details: "x".repeat(3900),
    options: [{ id: "yes", label: "Yes", style: "primary" }],
    allowFreeText: true,
  });
  assert.equal(q.ok, true);
  if (q.ok) {
    assert.ok(utf8ByteLength(buildStatusUpdateEnvelope(q.snapshot, { isOpening: true })) <= 8192);
  }

  const fitted = fitBotConfigSnapshot(
    {
      v: 1,
      seq: 1,
      state: "open",
      title: "Settings",
      documents: [
        { id: "d1", name: "SOUL.md", rev: "r1", editable: true, content: "a".repeat(3800) },
        { id: "d2", name: "MEMORY.md", rev: "r1", editable: true, content: "b".repeat(3800) },
        { id: "d3", name: "STYLE.md", rev: "r1", editable: true, content: "c".repeat(3800) },
      ],
      routines: [],
      settings: [],
    },
    { isOpening: true, silent: false },
  );
  assert.equal(fitted.ok, true);
  if (fitted.ok) {
    assert.ok(utf8ByteLength(buildBotConfigEnvelope(fitted.snapshot, { isOpening: true, silent: false })) <= 8192);
  }

  const heavyTask = buildAssistantTaskSnapshot(1, {
    title: "🚀".repeat(80),
    statusLine: "🚀".repeat(160),
    phrases: Array.from({ length: 8 }, (_, i) => `${i}${"🔥".repeat(159)}`),
    steps: Array.from({ length: 12 }, (_, i) => ({
      id: `s${i}`,
      label: "✨".repeat(80),
      state: "running",
    })),
    resultSummary: "🎉".repeat(500),
    canStop: true,
  });
  assert.equal(heavyTask.ok, true);
  if (heavyTask.ok) {
    assert.ok(utf8ByteLength(buildAssistantTaskEnvelope(heavyTask.snapshot, { notify: true })) <= 8192);
  }
  console.log("PASS  8,192-byte WebXDC envelope caps (ask, bot-config, assistant-task)");
}

// 6. Verify secret v1 sealing/unsealing and envelope cap.
{
  const kp = generateSecretHandoffKeyPair();
  assert.equal(kp.publicKey.length, 43);
  const open = buildOpenSecretSnapshot({
    title: "API Key",
    prompt: "Enter your API token",
    url: "https://example.com/tokens",
    retention: "task",
    handoff_pk: kp.publicKey,
    fields: [
      { id: "email", label: "Email", kind: "text" },
      { id: "token", label: "Token", kind: "secret" },
    ],
    expiresAt: 1798395600,
  });
  assert.equal(open.ok, true);
  if (open.ok) {
    const env = buildSecretEnvelope(open.snapshot, { isOpening: true });
    assert.ok(utf8ByteLength(env) <= 8192);
  }
  const sealed = sealSecretValues(kp.publicKey, { email: "marc@example.org", token: "sk-test-123" });
  const unsealed = unsealSecretValues(kp.publicKey, kp.privateKey, sealed);
  assert.equal(Object.getPrototypeOf(unsealed), null);
  assert.deepEqual({ ...unsealed }, { email: "marc@example.org", token: "sk-test-123" });
  // Tamper check
  const tampered = sealed.slice(0, -2) + (sealed.endsWith("AA") ? "BB" : "AA");
  assert.throws(() => unsealSecretValues(kp.publicKey, kp.privateKey, tampered));
  kp.privateKey.fill(0);
  console.log("PASS  secret v1 X25519 + HKDF-SHA256 + ChaCha20-Poly1305 seal/unseal & tamper check");
}

// 7. Verify screen v1 0x04 JPEG binary framing and 8,192-byte envelope cap.
{
  const sid = "0123456789abcdef0123456789abcdef";
  const fakeJpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0xff, 0xd9]);
  const encoded = encodeJpegFrame(sid, 42, fakeJpeg);
  const decoded = decodeJpegFrame(encoded);
  assert.ok(decoded);
  assert.equal(decoded.type, 0x04);
  assert.equal(decoded.sidHex, sid);
  assert.equal(decoded.n, 42);
  assert.deepEqual(Array.from(decoded.body), Array.from(fakeJpeg));
  assert.throws(() => encodeJpegFrame(sid, 43, new Uint8Array(REALTIME_MAX_BODY_BYTES + 1)));

  const waiting = buildWaitingScreenSnapshot({
    title: "Sign in to GitHub",
    reason: "2FA prompt requires manual confirmation",
    target: { id: "tab-1", kind: "browser-tab", label: "GitHub" },
    viewport: { width: 1280, height: 800 },
    taskId: "task-42",
    expiresAt: 1798395600,
  });
  assert.equal(waiting.ok, true);
  if (waiting.ok) {
    const env = buildScreenEnvelope(waiting.snapshot, { isOpening: true });
    assert.ok(utf8ByteLength(env) <= 8192);
    assert.ok(env.notify?.["*"]);
  }
  const actEnv = buildScreenActionEnvelope({ action: "returnControl", sid });
  assert.ok(utf8ByteLength(actEnv) <= 8192);
  assert.equal(actEnv.payload.action, "returnControl");
  console.log("PASS  screen v1 0x04 JPEG binary framing & 8,192-byte envelope cap");
}

// 8. Verify form v1 worst-case 8,192-byte envelope cap and action envelope.
{
  const open = parseFormSnapshot({
    v: 1,
    seq: 1,
    state: "open",
    title: "Bug report",
    prompt: "Describe the issue",
    fields: [
      { id: "summary", kind: "text", label: "Summary", maxLength: 120, required: true },
      { id: "notes", kind: "text", label: "Details", multiline: true, maxLength: 500 },
      { id: "severity", kind: "choice", label: "Severity", options: [{ id: "low", label: "Low" }, { id: "high", label: "High" }] },
      { id: "urgent", kind: "toggle", label: "Urgent" },
    ],
  });
  assert.ok(open);
  assert.equal(checkWorstCaseFormEnvelopeBytes(open).ok, true);
  const env = buildFormEnvelope(open, { isOpening: true });
  assert.ok(utf8ByteLength(env) <= 8192);
  assert.ok(env.notify?.["*"]);
  const actEnv = buildFormActionEnvelope({ action: "submit", baseSeq: 1, values: { summary: "Crash", urgent: false } });
  assert.ok(utf8ByteLength(actEnv) <= 8192);
  assert.equal(actEnv.payload.action, "submit");
  console.log("PASS  form v1 worst-case 8,192-byte envelope cap");
}

// 9. Verify terminal v1 0x02/0x03 binary framing and 8,192-byte envelope cap.
{
  const sid = "0123456789abcdef0123456789abcdef";
  const outBytes = new TextEncoder().encode("hello\r\n");
  const encodedOut = encodeTerminalOutputFrame(sid, 1, outBytes);
  const decodedOut = decodeTerminalOutputFrame(encodedOut);
  assert.ok(decodedOut);
  assert.equal(decodedOut.type, 0x02);
  assert.equal(decodedOut.sidHex, sid);
  assert.equal(decodedOut.n, 1);
  assert.deepEqual(Array.from(decodedOut.body), Array.from(outBytes));
  assert.equal(decodeTerminalInputFrame(encodedOut), null);

  const inBytes = new TextEncoder().encode("ls -la\r");
  const encodedIn = encodeTerminalInputFrame(sid, 2, inBytes);
  const decodedIn = decodeTerminalInputFrame(encodedIn);
  assert.ok(decodedIn);
  assert.equal(decodedIn.type, 0x03);
  assert.equal(decodedIn.n, 2);
  assert.deepEqual(Array.from(decodedIn.body), Array.from(inBytes));
  assert.equal(decodeTerminalOutputFrame(encodedIn), null);

  const waiting = buildWaitingTerminalSnapshot({
    title: "devbox · myapp",
    cwd: "~/projects/myapp",
    shell: "zsh",
    cols: 120,
    rows: 34,
    allowControl: true,
    expiresAt: 1798395600,
  });
  assert.equal(waiting.ok, true);
  if (waiting.ok) {
    const env = buildTerminalEnvelope(waiting.snapshot, { isOpening: true });
    assert.ok(utf8ByteLength(env) <= 8192);
    assert.ok(env.notify?.["*"]);
  }
  const actEnv = buildTerminalActionEnvelope({ action: "connect", sid, mode: "view", cols: 120, rows: 34 });
  assert.ok(utf8ByteLength(actEnv) <= 8192);
  assert.equal(actEnv.payload.action, "connect");
  console.log("PASS  terminal v1 0x02/0x03 binary framing & 8,192-byte envelope cap");
}

console.log(`\nAll ${passed} WebXDC binding fixtures passed.`);
