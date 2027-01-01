import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { validateSchema } from "./json-schema.mjs";
import { validateBotAvatarArchive } from "../reference/bot-avatar/v1/parse.js";
import {
  buildAssistantTaskSnapshot,
  buildOpenSecretSnapshot,
  mergeActiveDeviceCapabilities,
  parseFormSnapshot,
  utf8ByteLength,
} from "agent-chat-controls";
import {
  buildAssistantTaskEnvelope,
  buildBotConfigEnvelope,
  buildFormActionEnvelope,
  buildFormEnvelope,
  buildOpenQuestionSnapshot,
  buildSecretEnvelope,
  buildStatusUpdateEnvelope,
  checkWorstCaseFormEnvelopeBytes,
  deriveHtmlManifestName,
  encodeCapabilitiesFrame,
  encodeControlFrame,
  extractHtmlSpokenText,
  fitBotConfigSnapshot,
  generateSecretHandoffKeyPair,
  getAskXdcBuffer,
  getAssistantTaskXdcBuffer,
  getBotConfigXdcBuffer,
  getFormXdcBuffer,
  getPresenceXdcBuffer,
  getSecretXdcBuffer,
  parseHtmlManifest,
  reduceCapabilitiesFrames,
  reducePresenceFrames,
  sealSecretValues,
  unsealSecretValues,
  validateHtmlArchiveEntries,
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
const htmlManifestSchema = schemas.get("html.v1.manifest.schema.json");
const presenceSchema = JSON.parse(
  fs.readFileSync(path.join(primitivesRoot, "schemas/presence.v1.schema.json"), "utf8"),
);
const capabilitiesSchema = JSON.parse(
  fs.readFileSync(path.join(primitivesRoot, "schemas/capabilities.v1.schema.json"), "utf8"),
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
  { dir: "reference/form/v1", type: "form", version: 1 },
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
  sha256Hex(getFormXdcBuffer()),
  "2b46c4d4f60c7935b0fbe78f384bd05248a0cc505c24e37dc90ca140efb6ad8e",
);
console.log("PASS  all 6 canonical .xdc pack SHA-256 locks");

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
  } else if (file === "capabilities-binary-frame.json") {
    for (let i = 0; i < f.frames.length; i += 1) {
      assertMatchesSchema(capabilitiesSchema, f.frames[i].payload, `fixtures/${file} frames[${i}]`);
    }
    const encoded = f.frames.map((fr) => ({
      frame: encodeCapabilitiesFrame(fr.sid, fr.n, fr.payload),
      receivedAtMs: fr.receivedAtMs,
    }));
    const entries = reduceCapabilitiesFrames(encoded);
    const merged = mergeActiveDeviceCapabilities(entries.values(), f.atMs);
    assert.deepEqual(merged, f.expectedMerged);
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

const htmlFixturesDir = path.join(fixturesDir, "html/v1");
for (const file of fs.readdirSync(htmlFixturesDir).filter((f) => f.endsWith(".json")).sort()) {
  const f = JSON.parse(fs.readFileSync(path.join(htmlFixturesDir, file), "utf8"));
  if (file === "manifest-and-archive.json") {
    for (let i = 0; i < f.validManifests.length; i += 1) {
      const c = f.validManifests[i];
      assertMatchesSchema(htmlManifestSchema, c.manifest, `fixtures/html/v1/${file} validManifests[${i}]`);
      assert.deepEqual(parseHtmlManifest(c.manifest), c.expected);
    }
    for (const bad of f.invalidManifests) {
      assert.equal(parseHtmlManifest(bad), null, `Expected html manifest rejection: ${JSON.stringify(bad)}`);
    }
    for (const good of f.validArchives) {
      const res = validateHtmlArchiveEntries(good.entries);
      assert.equal(res.ok, true, `Expected valid html archive: ${good.name}`);
      assert.equal(res.totalUncompressedBytes, good.expectedTotal);
    }
    for (const bad of f.invalidArchives) {
      const res = validateHtmlArchiveEntries(bad.entries);
      assert.equal(res.ok, false, `Expected html archive rejection: ${bad.reason}`);
    }
  } else if (file === "spoken-text.json") {
    for (const c of f.cases) {
      assert.equal(extractHtmlSpokenText(c.html), c.expected, `Spoken text mismatch: ${c.name}`);
    }
  } else {
    assert.fail(`Unhandled html v1 fixture: ${file}`);
  }
  console.log(`PASS  fixtures/html/v1/${file}: ${f.name}`);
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

// 7. Verify form v1 worst-case 8,192-byte envelope cap and action envelope.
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

// 8. Verify form v1 HTML fallback parity against agent-chat-controls fixtures.
{
  const html = fs.readFileSync(path.join(root, "reference/form/v1/index.html"), "utf8");
  const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(scriptMatch, "form v1 index.html must contain an inline script");
  const scriptBody = scriptMatch[1];

  function runFormFallback(updates) {
    let listener = null;
    const appEl = { innerHTML: "" };
    const dismissEl = { onclick: null };
    const formEl = { onsubmit: null, elements: {} };
    const sandbox = {
      document: {
        getElementById(id) {
          if (id === "app") return appEl;
          if (id === "dismiss") return dismissEl;
          if (id === "f") return formEl;
          return null;
        },
      },
      window: {
        webxdc: {
          setUpdateListener(cb) {
            listener = cb;
          },
          sendUpdate() {},
        },
      },
    };
    vm.runInNewContext(scriptBody, sandbox);
    assert.ok(listener, "form v1 fallback did not register webxdc update listener");
    for (const u of updates) listener(u);
    return appEl.innerHTML;
  }

  const dismissFixture = JSON.parse(
    fs.readFileSync(path.join(primitivesRoot, "fixtures/form/v1/dismiss-terminal.json"), "utf8"),
  );
  const dismissHtml = runFormFallback(dismissFixture.updates);
  assert.match(dismissHtml, /Status:<\/strong>\s*cancelled/);
  assert.doesNotMatch(dismissHtml, /<form id="f">/);

  const submitFixture = JSON.parse(
    fs.readFileSync(path.join(primitivesRoot, "fixtures/form/v1/submit-and-echo.json"), "utf8"),
  );
  const pendingHtml = runFormFallback(submitFixture.updates.slice(0, 2));
  assert.match(pendingHtml, /id="dismiss" disabled/);
  assert.match(pendingHtml, /type="submit" class="primary" disabled/);

  const submittedHtml = runFormFallback(submitFixture.updates);
  assert.match(submittedHtml, /Status:<\/strong>\s*submitted/);
  console.log("PASS  form v1 HTML fallback parity (terminal precedence & pending replay)");
}

// 9. Verify document fallback on untitled ask/secret/form envelopes and HTML manifest name derivation.
{
  const untitledAsk = buildStatusUpdateEnvelope(
    {
      v: 1,
      seq: 1,
      kind: "question",
      state: "open",
      title: "   \n  ",
      prompt: "\r\n  Deploy   to production?\r\nSecond line ignored",
      selection: "single",
      options: [{ id: "yes", label: "Yes" }],
    },
    { isOpening: true },
  );
  assert.equal(untitledAsk.document, "Deploy to production?");

  const batchAsk = buildStatusUpdateEnvelope(
    {
      v: 1,
      seq: 1,
      kind: "question",
      state: "open",
      questions: [
        { id: "q1", prompt: "First batch question\nDetails", selection: "single", options: [{ id: "a", label: "A" }] },
        { id: "q2", prompt: "Second question", selection: "single", options: [{ id: "b", label: "B" }] },
      ],
    },
    { isOpening: true },
  );
  assert.equal(batchAsk.document, "First batch question");

  const untitledSecret = buildSecretEnvelope(
    {
      v: 1,
      seq: 1,
      state: "open",
      prompt: "\nAPI key for CI\nKeep it safe",
      secretKey: "ci_key",
      target: "env",
      pubKey: "A".repeat(44),
    },
    { isOpening: true },
  );
  assert.equal(untitledSecret.document, "API key for CI");

  const untitledForm = buildFormEnvelope(
    {
      v: 1,
      seq: 1,
      state: "open",
      prompt: "\r\nRelease checklist\nMore details",
      fields: [{ id: "tag", kind: "text", label: "Tag", maxLength: 64 }],
    },
    { isOpening: true },
  );
  assert.equal(untitledForm.document, "Release checklist");

  assert.equal(deriveHtmlManifestName("<h1>Weather</h1><p>22C</p>"), "Weather");
  assert.equal(deriveHtmlManifestName("<h1>Weather</h1>", "Daily Forecast\nBarcelona"), "Daily Forecast Barcelona");
  assert.equal(deriveHtmlManifestName("<svg></svg>"), "Card");
  assert.equal(Array.from(deriveHtmlManifestName("", "😀".repeat(100))).length, 80);
  console.log("PASS  envelope document fallbacks & html manifest name");
}

console.log(`\nAll ${passed} WebXDC binding fixtures passed.`);
