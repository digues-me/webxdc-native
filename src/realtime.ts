import { parsePresenceEvent, type ParsePresenceOptions, type PresenceEvent } from "agent-chat-controls";

export const REALTIME_HEADER_BYTES = 21;
export const REALTIME_MAX_BYTES = 128_000;
export const FRAME_TYPE_CONTROL = 0x01;

const UTF8_ENCODER = new TextEncoder();
const UTF8_DECODER = new TextDecoder("utf-8", { fatal: true });

export interface DecodedControlFrame {
  readonly type: number;
  readonly sidHex: string;
  readonly n: number;
  readonly payload: unknown;
}

export function encodeControlFrame(sidHex: string, seq: number, payload: unknown): Uint8Array {
  if (!/^[0-9a-f]{32}$/.test(sidHex)) {
    throw new Error("sid must be 32 lowercase hex characters");
  }
  if (!Number.isInteger(seq) || seq < 0 || seq > 0xffffffff) {
    throw new Error("seq must be a uint32");
  }
  const body = UTF8_ENCODER.encode(JSON.stringify(payload));
  if (REALTIME_HEADER_BYTES + body.length > REALTIME_MAX_BYTES) {
    throw new Error("realtime frame exceeds 128000 bytes");
  }
  const out = new Uint8Array(REALTIME_HEADER_BYTES + body.length);
  out[0] = FRAME_TYPE_CONTROL;
  for (let i = 0; i < 16; i += 1) {
    out[1 + i] = parseInt(sidHex.slice(i * 2, i * 2 + 2), 16);
  }
  const view = new DataView(out.buffer, out.byteOffset, out.byteLength);
  view.setUint32(17, seq, false);
  out.set(body, REALTIME_HEADER_BYTES);
  return out;
}

export function decodeControlFrame(frame: Uint8Array): DecodedControlFrame | null {
  if (!(frame instanceof Uint8Array)) return null;
  if (frame.byteLength < REALTIME_HEADER_BYTES || frame.byteLength > REALTIME_MAX_BYTES) {
    return null;
  }
  const type = frame[0]!;
  if (type !== FRAME_TYPE_CONTROL) return null;

  let sidHex = "";
  for (let i = 1; i < 17; i += 1) {
    sidHex += frame[i]!.toString(16).padStart(2, "0");
  }
  const view = new DataView(frame.buffer, frame.byteOffset, frame.byteLength);
  const n = view.getUint32(17, false);
  try {
    const jsonText = UTF8_DECODER.decode(frame.subarray(REALTIME_HEADER_BYTES));
    const payload: unknown = JSON.parse(jsonText);
    return { type, sidHex, n, payload };
  } catch {
    return null;
  }
}

export function reducePresenceFrames(
  frames: readonly Uint8Array[],
  opts: ParsePresenceOptions = {},
): PresenceEvent | null {
  const lastSeqBySid = new Map<string, number>();
  let latest: PresenceEvent | null = null;

  for (const raw of frames) {
    const decoded = decodeControlFrame(raw);
    if (!decoded) continue;
    const prev = lastSeqBySid.get(decoded.sidHex);
    if (prev !== undefined && decoded.n <= prev) continue;
    const parsed = parsePresenceEvent(decoded.payload, opts);
    if (!parsed) continue;
    lastSeqBySid.set(decoded.sidHex, decoded.n);
    latest = parsed;
  }

  return latest;
}
