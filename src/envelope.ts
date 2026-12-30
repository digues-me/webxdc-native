import {
  MAX_BATCH_TEXT_CODE_POINTS,
  MAX_DETAILS_CODE_POINTS,
  buildTerminalSnapshot,
  codePointLength,
  parseBotConfigSnapshot,
  sliceCodePoints,
  snapshotToWirePayload,
  utf8ByteLength,
  utf8StringByteLength,
  validateSnapshot,
  type ApprovalCardInput,
  type AskBatchAnswer,
  type AskOptionStyle,
  type AskSnapshot,
  type AssistantTaskSnapshot,
  type BatchQuestionCardInput,
  type BotConfigSnapshot,
  type FormAction,
  type FormSnapshot,
  type FormValues,
  type QuestionCardInput,
  type ScreenAction,
  type ScreenSnapshot,
  type SecretSnapshot,
  type TerminalAction,
  type TerminalSnapshot,
} from "agent-chat-controls";

export const MAX_UPDATE_BYTES = 8_192;

export interface StatusUpdateEnvelope {
  payload: Record<string, unknown>;
  summary: string;
  document?: string;
  notify?: Record<string, string>;
}

export interface BotConfigEnvelope {
  payload: BotConfigSnapshot;
  summary: string;
  document: string;
  notify?: Record<string, string>;
}

export interface AssistantTaskEnvelope {
  payload: AssistantTaskSnapshot;
  summary: string;
  document?: string;
  notify?: Record<string, string>;
}

export interface SecretEnvelope {
  payload: SecretSnapshot;
  summary: string;
  document?: string;
  notify?: Record<string, string>;
}

export interface ScreenEnvelope {
  payload: ScreenSnapshot;
  summary: string;
  document?: string;
  notify?: Record<string, string>;
}

export interface FormEnvelope {
  payload: FormSnapshot;
  summary: string;
  document?: string;
  notify?: Record<string, string>;
}

export interface TerminalEnvelope {
  payload: TerminalSnapshot;
  summary: string;
  document?: string;
  notify?: Record<string, string>;
}

export function buildStatusUpdateEnvelope(
  snapshot: AskSnapshot,
  opts: { isOpening: boolean },
): StatusUpdateEnvelope {
  const isBatch = Array.isArray(snapshot.questions);
  const firstPrompt = isBatch
    ? snapshot.questions?.[0]?.prompt.split("\n")[0] ?? "Questions"
    : snapshot.prompt?.split("\n")[0] ?? "Prompt";
  const label = snapshot.title ?? firstPrompt;

  let summary: string;
  if (snapshot.state === "open") {
    if (isBatch) {
      summary = `${label} (${snapshot.questions!.length} questions)`;
    } else if (snapshot.kind === "approval") {
      summary = `Approval needed: ${label}`;
    } else {
      summary = firstPrompt;
    }
  } else if (snapshot.state === "answered") {
    if (isBatch) {
      summary = "Answered";
    } else {
      const chosen = (snapshot.answer?.options ?? [])
        .map((id) => snapshot.options?.find((o) => o.id === id)?.label ?? id)
        .join(", ");
      const free = snapshot.answer?.text;
      const parts = [chosen, free].filter((p): p is string => Boolean(p));
      summary = parts.length > 0 ? `Answered: ${parts.join(" - ")}` : "Answered";
    }
  } else if (snapshot.state === "cancelled") {
    summary = "Cancelled";
  } else {
    summary = "Expired";
  }

  const envelope: StatusUpdateEnvelope = {
    payload: snapshotToWirePayload(snapshot),
    summary: sliceCodePoints(summary, 140),
  };
  if (snapshot.title !== undefined) {
    envelope.document = sliceCodePoints(snapshot.title, 80);
  }
  if (opts.isOpening) {
    envelope.notify = { "*": envelope.summary };
  }
  return envelope;
}

function longestOptionId(options: ReadonlyArray<{ id: string }>): string {
  let best = options[0]?.id ?? "";
  let bestBytes = utf8StringByteLength(best);
  for (let i = 1; i < options.length; i += 1) {
    const id = options[i]!.id;
    const bytes = utf8StringByteLength(id);
    if (bytes > bestBytes) {
      best = id;
      bestBytes = bytes;
    }
  }
  return best;
}

export function checkWorstCaseAskEnvelopeBytes(
  openSnapshot: AskSnapshot,
): { ok: true } | { ok: false; bytes: number } {
  const openBytes = utf8ByteLength(buildStatusUpdateEnvelope(openSnapshot, { isOpening: true }));
  if (openBytes > MAX_UPDATE_BYTES) {
    return { ok: false, bytes: openBytes };
  }

  if (Array.isArray(openSnapshot.questions)) {
    const worstEmoji = "😀".repeat(MAX_BATCH_TEXT_CODE_POINTS);
    const answers: AskBatchAnswer[] = openSnapshot.questions.map((q) => ({
      id: q.id,
      options: q.selection === "multiple" ? q.options.map((o) => o.id) : [longestOptionId(q.options)],
      ...(q.allowFreeText ? { text: worstEmoji } : {}),
    }));
    const worstTerminal = buildTerminalSnapshot(openSnapshot, { state: "answered", answers });
    const echoBytes = utf8ByteLength(buildStatusUpdateEnvelope(worstTerminal, { isOpening: false }));
    if (echoBytes > MAX_UPDATE_BYTES) {
      return { ok: false, bytes: echoBytes };
    }
    return { ok: true };
  }

  const worstEmoji = "😀".repeat(500);
  const opts = openSnapshot.options ?? [];
  const candidates: string[][] =
    openSnapshot.selection === "multiple"
      ? [opts.map((o) => o.id)]
      : opts.map((o) => [o.id]);
  if (openSnapshot.allowFreeText) {
    candidates.push([]);
  }
  let maxEchoBytes = 0;
  for (const chosen of candidates) {
    const terminal = buildTerminalSnapshot(openSnapshot, {
      state: "answered",
      ...(chosen.length > 0 ? { options: chosen } : {}),
      ...(openSnapshot.allowFreeText ? { text: worstEmoji } : {}),
    });
    const echoBytes = utf8ByteLength(buildStatusUpdateEnvelope(terminal, { isOpening: false }));
    if (echoBytes > maxEchoBytes) maxEchoBytes = echoBytes;
  }
  if (maxEchoBytes > MAX_UPDATE_BYTES) {
    return { ok: false, bytes: maxEchoBytes };
  }
  return { ok: true };
}

export function buildOpenQuestionSnapshot(
  input: QuestionCardInput,
): { ok: true; snapshot: AskSnapshot } | { ok: false; error: string } {
  const raw: Record<string, unknown> = {
    v: 1,
    seq: 1,
    state: "open",
    kind: "question",
    prompt: input.prompt,
    selection: input.selection ?? "single",
    options: input.options,
    allowFreeText: input.allowFreeText ?? false,
  };
  if (input.title !== undefined) raw.title = input.title;
  if (input.details !== undefined) raw.details = input.details;

  const snapshot = validateSnapshot(raw);
  if (!snapshot) {
    return { ok: false, error: "Invalid question snapshot (check limits, unique option IDs, and non-empty fields)" };
  }
  const sizeCheck = checkWorstCaseAskEnvelopeBytes(snapshot);
  if (!sizeCheck.ok) {
    return {
      ok: false,
      error: `Question card worst-case update exceeds ${MAX_UPDATE_BYTES} UTF-8 bytes (${sizeCheck.bytes} bytes)`,
    };
  }
  return { ok: true, snapshot };
}

export function buildOpenBatchQuestionSnapshot(
  input: BatchQuestionCardInput,
): { ok: true; snapshot: AskSnapshot } | { ok: false; error: string } {
  if (input.questions.length === 1) {
    const only = input.questions[0]!;
    return buildOpenQuestionSnapshot({
      title: only.title ?? input.title,
      prompt: only.prompt,
      details: only.details,
      selection: only.selection,
      options: only.options,
      allowFreeText: only.allowFreeText,
    });
  }

  const raw: Record<string, unknown> = {
    v: 1,
    seq: 1,
    state: "open",
    kind: "question",
    questions: input.questions,
  };
  if (input.title !== undefined) raw.title = input.title;

  const snapshot = validateSnapshot(raw);
  if (!snapshot) {
    return {
      ok: false,
      error: "Invalid batch question snapshot (2-4 questions, unique IDs, 1-8 options each)",
    };
  }
  const sizeCheck = checkWorstCaseAskEnvelopeBytes(snapshot);
  if (!sizeCheck.ok) {
    return {
      ok: false,
      error: `Batch question worst-case update exceeds ${MAX_UPDATE_BYTES} UTF-8 bytes (${sizeCheck.bytes} bytes)`,
    };
  }
  return { ok: true, snapshot };
}

export function buildOpenApprovalSnapshot(
  input: ApprovalCardInput,
): { ok: true; snapshot: AskSnapshot } | { ok: false; reason: "prompt_too_long" | "details_too_long" | "invalid"; error: string } {
  if (codePointLength(input.prompt.trim()) > 500) {
    return { ok: false, reason: "prompt_too_long", error: "Approval prompt exceeds 500 code points" };
  }
  if (codePointLength(input.details.trim()) > MAX_DETAILS_CODE_POINTS) {
    return {
      ok: false,
      reason: "details_too_long",
      error: `Approval details exceed ${MAX_DETAILS_CODE_POINTS} code points`,
    };
  }

  const options: Array<{ id: string; label: string; style: AskOptionStyle }> = [
    { id: "approve", label: input.approveLabel ?? "Approve", style: "primary" },
  ];
  if (input.allowAlwaysLabel) {
    options.push({ id: "approve_always", label: input.allowAlwaysLabel, style: "default" });
  }
  options.push({ id: "deny", label: input.denyLabel ?? "Deny", style: "destructive" });

  const raw: Record<string, unknown> = {
    v: 1,
    seq: 1,
    state: "open",
    kind: "approval",
    title: input.title,
    prompt: input.prompt,
    details: input.details,
    selection: "single",
    allowFreeText: false,
    options,
  };

  const snapshot = validateSnapshot(raw);
  if (!snapshot) {
    return { ok: false, reason: "invalid", error: "Invalid approval snapshot" };
  }
  const sizeCheck = checkWorstCaseAskEnvelopeBytes(snapshot);
  if (!sizeCheck.ok) {
    return {
      ok: false,
      reason: "details_too_long",
      error: `Approval card worst-case update exceeds ${MAX_UPDATE_BYTES} UTF-8 bytes (${sizeCheck.bytes} bytes)`,
    };
  }
  return { ok: true, snapshot };
}

export function buildBotConfigEnvelope(
  snapshot: BotConfigSnapshot,
  opts?: { isOpening?: boolean; silent?: boolean },
): BotConfigEnvelope {
  const summary = snapshot.notice ? `${snapshot.title}: ${snapshot.notice}` : snapshot.title;
  const safeSummary = sliceCodePoints(summary, 140);
  const env: BotConfigEnvelope = {
    payload: snapshot,
    summary: safeSummary,
    document: snapshot.title,
  };
  if (opts?.isOpening && !opts?.silent) {
    env.notify = { "*": safeSummary };
  }
  return env;
}

export function fitBotConfigSnapshot(
  raw: BotConfigSnapshot,
  opts?: { isOpening?: boolean; silent?: boolean },
): { ok: true; snapshot: BotConfigSnapshot } | { ok: false; error: string } {
  const parsed = parseBotConfigSnapshot(raw);
  if (!parsed) {
    return { ok: false, error: "Invalid bot-config v1 snapshot (check field limits and IDs)" };
  }

  const documents = parsed.documents.map((d) => ({ ...d }));
  const routines = parsed.routines.map((r) => ({ ...r }));
  const permissions = (parsed.permissions ?? []).map((p) => ({ ...p }));
  const commands = (parsed.commands ?? []).map((c) => ({
    ...c,
    ...(c.options ? { options: [...c.options] } : {}),
  }));
  let routineDetail = parsed.routineDetail ? { ...parsed.routineDetail } : undefined;

  for (let guard = 0; guard < 128; guard += 1) {
    const candidate: BotConfigSnapshot = {
      v: 1,
      seq: parsed.seq,
      state: parsed.state,
      title: parsed.title,
      ...(parsed.notice !== undefined ? { notice: parsed.notice } : {}),
      documents,
      routines,
      ...(routineDetail !== undefined ? { routineDetail } : {}),
      ...(permissions.length > 0 ? { permissions } : {}),
      settings: parsed.settings,
      ...(commands.length > 0 ? { commands } : {}),
    };
    const bytes = utf8ByteLength(
      buildBotConfigEnvelope(candidate, { isOpening: opts?.isOpening, silent: opts?.silent ?? true }),
    );
    if (bytes <= MAX_UPDATE_BYTES) {
      return { ok: true, snapshot: candidate };
    }

    const withOptIdx = commands.findIndex((c) => c.options && c.options.length > 0);
    if (withOptIdx !== -1) {
      const { options: _dropped, ...rest } = commands[withOptIdx]!;
      commands[withOptIdx] = rest;
      continue;
    }
    const withMetaIdx = commands.findIndex((c) => c.description || c.args);
    if (withMetaIdx !== -1) {
      commands[withMetaIdx] = { name: commands[withMetaIdx]!.name };
      continue;
    }
    if (commands.length > 0) {
      commands.pop();
      continue;
    }
    const withErrIdx = routines.findIndex((r) => r.lastError !== undefined);
    if (withErrIdx !== -1) {
      const { lastError: _dropped, ...rest } = routines[withErrIdx]!;
      routines[withErrIdx] = rest;
      continue;
    }
    const withSummaryIdx = routines.findIndex((r) => r.summary !== undefined);
    if (withSummaryIdx !== -1) {
      const { summary: _dropped, ...rest } = routines[withSummaryIdx]!;
      routines[withSummaryIdx] = rest;
      continue;
    }
    let largestIdx = -1;
    let largestBytes = 0;
    for (let i = 0; i < documents.length; i += 1) {
      const b = utf8StringByteLength(documents[i]!.content);
      if (b > largestBytes) {
        largestBytes = b;
        largestIdx = i;
      }
    }
    if (largestIdx !== -1) {
      const target = documents[largestIdx]!;
      const cps = Array.from(target.content);
      const nextCount = Math.max(0, Math.floor(cps.length * 0.5) - 32);
      documents[largestIdx] = {
        ...target,
        editable: false,
        content: cps.slice(0, nextCount).join(""),
      };
      continue;
    }
    if (routineDetail && routineDetail.prompt.length > 0) {
      const cps = Array.from(routineDetail.prompt);
      const nextCount = Math.max(0, Math.floor(cps.length * 0.5) - 32);
      routineDetail = {
        ...routineDetail,
        editable: false,
        prompt: cps.slice(0, nextCount).join(""),
      };
      continue;
    }
    if (permissions.length > 0) {
      permissions.pop();
      continue;
    }
    const withRtIdx = routines.findIndex(
      (r) => r.nextRunAt !== undefined || r.lastRunAt !== undefined || r.lastStatus !== undefined,
    );
    if (withRtIdx !== -1) {
      const { nextRunAt: _n, lastRunAt: _l, lastStatus: _s, failStreak: _f, runs: _r, ...rest } =
        routines[withRtIdx]!;
      routines[withRtIdx] = rest;
      continue;
    }
    if (routineDetail) {
      routineDetail = undefined;
      continue;
    }
    return { ok: false, error: `bot-config snapshot exceeds ${MAX_UPDATE_BYTES} UTF-8 bytes` };
  }

  return { ok: false, error: `bot-config snapshot exceeds ${MAX_UPDATE_BYTES} UTF-8 bytes` };
}

export function fitAssistantTaskEnvelope<T extends AssistantTaskEnvelope>(env: T): T {
  if (utf8ByteLength(env) <= MAX_UPDATE_BYTES) return env;
  let payload: AssistantTaskSnapshot = { ...env.payload };
  const rebuild = (p: AssistantTaskSnapshot): T => ({ ...env, payload: p });
  if (payload.phrases) {
    const { phrases: _phrases, ...rest } = payload;
    payload = rest;
    if (utf8ByteLength(rebuild(payload)) <= MAX_UPDATE_BYTES) return rebuild(payload);
  }
  if (payload.resultSummary) {
    const { resultSummary: _summary, ...rest } = payload;
    payload = rest;
    if (utf8ByteLength(rebuild(payload)) <= MAX_UPDATE_BYTES) return rebuild(payload);
  }
  if (payload.steps) {
    const { steps: _steps, ...rest } = payload;
    payload = rest;
    if (utf8ByteLength(rebuild(payload)) <= MAX_UPDATE_BYTES) return rebuild(payload);
  }
  if (payload.statusLine) {
    const { statusLine: _line, ...rest } = payload;
    payload = rest;
  }
  return rebuild(payload);
}

export function buildAssistantTaskEnvelope(
  snapshot: AssistantTaskSnapshot,
  opts?: {
    notify?: boolean;
    includeDocument?: boolean;
    usePhraseFallback?: boolean;
    clampSummary?: boolean;
  },
): AssistantTaskEnvelope {
  const detail = opts?.usePhraseFallback
    ? snapshot.statusLine ?? snapshot.phrases?.[0] ?? snapshot.state
    : snapshot.statusLine ?? snapshot.state;
  const rawSummary = `${snapshot.title}: ${detail}`;
  const summary = opts?.clampSummary ? sliceCodePoints(rawSummary, 160) : rawSummary;
  const includeDocument = opts?.includeDocument ?? true;
  const shouldNotify = opts?.notify ?? false;
  return fitAssistantTaskEnvelope({
    payload: snapshot,
    summary,
    ...(includeDocument ? { document: snapshot.title } : {}),
    ...(shouldNotify ? { notify: { "*": summary } } : {}),
  });
}

export function buildSecretEnvelope(
  snapshot: SecretSnapshot,
  opts: { isOpening: boolean },
): SecretEnvelope {
  const label = snapshot.title ?? snapshot.prompt.split("\n")[0] ?? "Secret";
  let summary: string;
  if (snapshot.state === "open") {
    summary = `Secret requested: ${label}`;
  } else if (snapshot.state === "received") {
    summary = `Secret saved: ${label}`;
  } else if (snapshot.state === "cancelled") {
    summary = `Secret declined: ${label}`;
  } else {
    summary = `Secret expired: ${label}`;
  }

  const envelope: SecretEnvelope = {
    payload: snapshot,
    summary: sliceCodePoints(summary, 140),
  };
  if (snapshot.title !== undefined) {
    envelope.document = sliceCodePoints(snapshot.title, 80);
  }
  if (opts.isOpening) {
    envelope.notify = { "*": envelope.summary };
  }
  return envelope;
}

export function buildScreenEnvelope(
  snapshot: ScreenSnapshot,
  opts: { isOpening?: boolean; notify?: boolean } = {},
): ScreenEnvelope {
  const label = snapshot.title ?? snapshot.target.label ?? snapshot.reason;
  let summary: string;
  if (snapshot.state === "waiting") {
    summary =
      snapshot.mode === "control"
        ? `Paused for you: ${label}`
        : snapshot.intent === "intervention"
          ? `Control requested: ${label}`
          : `Live screen: ${label}`;
  } else if (snapshot.state === "active") {
    summary = snapshot.mode === "control" ? `In control: ${label}` : `Watching live: ${label}`;
  } else if (snapshot.state === "released") {
    summary = `Session ended: ${label}`;
  } else if (snapshot.state === "cancelled") {
    summary = `Session cancelled: ${label}`;
  } else {
    summary = `Session expired: ${label}`;
  }

  const envelope: ScreenEnvelope = {
    payload: snapshot,
    summary: sliceCodePoints(summary, 140),
  };
  if (snapshot.title !== undefined) {
    envelope.document = sliceCodePoints(snapshot.title, 80);
  }
  const shouldNotify = opts.notify ?? Boolean(opts.isOpening && snapshot.intent === "intervention");
  if (shouldNotify) {
    envelope.notify = { "*": envelope.summary };
  }
  return envelope;
}

export function buildScreenActionEnvelope(action: ScreenAction): StatusUpdateEnvelope {
  let summary: string;
  switch (action.action) {
    case "connect":
      summary = action.mode === "control" ? "Requested control" : "Connected";
      break;
    case "requestControl":
      summary = "Requested control";
      break;
    case "returnControl":
      summary = "Control returned";
      break;
    case "disconnect":
      summary = "Disconnected";
      break;
    case "release":
      summary = "Session ended";
      break;
    case "dismiss":
      summary = "Dismissed";
      break;
  }
  return {
    payload: { v: 1, ...action },
    summary,
  };
}

export function buildFormEnvelope(
  snapshot: FormSnapshot,
  opts: { isOpening?: boolean; notify?: boolean } = {},
): FormEnvelope {
  const label = snapshot.title ?? snapshot.prompt?.split("\n")[0] ?? "Form";
  let summary: string;
  if (snapshot.state === "open") {
    summary = snapshot.error ? `${label}: ${snapshot.error}` : label;
  } else if (snapshot.state === "submitted") {
    summary = `Submitted: ${label}`;
  } else if (snapshot.state === "cancelled") {
    summary = `Cancelled: ${label}`;
  } else {
    summary = `Expired: ${label}`;
  }

  const envelope: FormEnvelope = {
    payload: snapshot,
    summary: sliceCodePoints(summary, 140),
  };
  if (snapshot.title !== undefined) {
    envelope.document = sliceCodePoints(snapshot.title, 80);
  }
  const shouldNotify = opts.notify ?? Boolean(opts.isOpening);
  if (shouldNotify) {
    envelope.notify = { "*": envelope.summary };
  }
  return envelope;
}

export function buildFormActionEnvelope(action: FormAction): StatusUpdateEnvelope {
  return {
    payload: { v: 1, ...action },
    summary: action.action === "submit" ? "Sent" : "Dismissed",
  };
}

export function checkWorstCaseFormEnvelopeBytes(
  openSnapshot: FormSnapshot,
): { ok: true } | { ok: false; bytes: number } {
  const openBytes = utf8ByteLength(buildFormEnvelope(openSnapshot, { isOpening: true }));
  if (openBytes > MAX_UPDATE_BYTES) {
    return { ok: false, bytes: openBytes };
  }

  const worstValues: FormValues = {};
  for (const field of openSnapshot.fields) {
    switch (field.kind) {
      case "text":
        worstValues[field.id] = "😀".repeat(field.maxLength);
        break;
      case "number":
        worstValues[field.id] = field.max ?? field.min ?? -9007199254740991;
        break;
      case "toggle":
        worstValues[field.id] = true;
        break;
      case "choice":
        worstValues[field.id] =
          field.selection === "multiple"
            ? field.options.map((o) => o.id)
            : [longestOptionId(field.options)];
        break;
      case "date":
        worstValues[field.id] = field.withTime ? "2028-02-29T23:59" : "2028-02-29";
        break;
    }
  }

  const worstSubmitted: FormSnapshot = {
    ...openSnapshot,
    seq: openSnapshot.seq + 1,
    state: "submitted",
    values: worstValues,
  };
  delete worstSubmitted.error;
  worstSubmitted.fields = openSnapshot.fields.map((f) => {
    const copy = { ...f };
    delete copy.error;
    return copy;
  });

  const echoBytes = utf8ByteLength(buildFormEnvelope(worstSubmitted, { isOpening: false }));
  if (echoBytes > MAX_UPDATE_BYTES) {
    return { ok: false, bytes: echoBytes };
  }
  return { ok: true };
}

export function buildTerminalEnvelope(
  snapshot: TerminalSnapshot,
  opts: { isOpening?: boolean; notify?: boolean } = {},
): TerminalEnvelope {
  const label = snapshot.title ?? snapshot.shell ?? "Terminal";
  let summary: string;
  if (snapshot.state === "waiting") {
    summary = `Terminal ready: ${label}`;
  } else if (snapshot.state === "active") {
    summary = snapshot.mode === "control" ? `Terminal control: ${label}` : `Terminal live: ${label}`;
  } else if (snapshot.state === "closed") {
    summary =
      snapshot.exitCode !== undefined
        ? `Terminal exited (${snapshot.exitCode}): ${label}`
        : `Terminal closed: ${label}`;
  } else if (snapshot.state === "cancelled") {
    summary = `Terminal cancelled: ${label}`;
  } else {
    summary = `Terminal expired: ${label}`;
  }

  const envelope: TerminalEnvelope = {
    payload: snapshot,
    summary: sliceCodePoints(summary, 140),
  };
  if (snapshot.title !== undefined) {
    envelope.document = sliceCodePoints(snapshot.title, 80);
  }
  const shouldNotify = opts.notify ?? Boolean(opts.isOpening);
  if (shouldNotify) {
    envelope.notify = { "*": envelope.summary };
  }
  return envelope;
}

export function buildTerminalActionEnvelope(action: TerminalAction): StatusUpdateEnvelope {
  let summary: string;
  switch (action.action) {
    case "connect":
      summary = action.mode === "control" ? "Requested terminal control" : "Connected";
      break;
    case "requestControl":
      summary = "Requested terminal control";
      break;
    case "returnControl":
      summary = "Control returned";
      break;
    case "disconnect":
      summary = "Disconnected";
      break;
    case "dismiss":
      summary = "Dismissed";
      break;
  }
  return {
    payload: { v: 1, ...action },
    summary,
  };
}
