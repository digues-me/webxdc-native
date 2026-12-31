import {
  CAPABILITIES_DEFAULT_TTL_MS,
  parseCapabilitiesEvent,
  parsePresenceEvent,
  type CapabilitiesEvent,
  type DeviceCapabilityEntry,
  type ParsePresenceOptions,
  type PresenceEvent,
} from "agent-chat-controls";

export const REALTIME_HEADER_BYTES = 21;
export const REALTIME_MAX_BYTES = 128_000;
export const REALTIME_MAX_BODY_BYTES = REALTIME_MAX_BYTES - REALTIME_HEADER_BYTES;
export const REALTIME_RECOMMENDED_CHUNK_BYTES = 16_384;
export const FRAME_TYPE_CONTROL = 0x01;

const UTF8_ENCODER = new TextEncoder();
const UTF8_DECODER = new TextDecoder("utf-8", { fatal: true });

export interface DecodedBinaryFrame {
  readonly type: number;
  readonly sidHex: string;
  readonly n: number;
  readonly body: Uint8Array;
}

export interface DecodedControlFrame {
  readonly type: number;
  readonly sidHex: string;
  readonly n: number;
  readonly payload: unknown;
}

export function encodeBinaryFrame(
  type: number,
  sidHex: string,
  seq: number,
  body: Uint8Array,
): Uint8Array {
  if (!Number.isInteger(type) || type < 0 || type > 0xff) {
    throw new Error("type must be a uint8");
  }
  if (!/^[0-9a-f]{32}$/.test(sidHex)) {
    throw new Error("sid must be 32 lowercase hex characters");
  }
  if (!Number.isInteger(seq) || seq < 0 || seq > 0xffffffff) {
    throw new Error("seq must be a uint32");
  }
  if (REALTIME_HEADER_BYTES + body.byteLength > REALTIME_MAX_BYTES) {
    throw new Error(`realtime frame exceeds ${REALTIME_MAX_BYTES} bytes`);
  }
  const out = new Uint8Array(REALTIME_HEADER_BYTES + body.byteLength);
  out[0] = type;
  for (let i = 0; i < 16; i += 1) {
    out[1 + i] = parseInt(sidHex.slice(i * 2, i * 2 + 2), 16);
  }
  const view = new DataView(out.buffer, out.byteOffset, out.byteLength);
  view.setUint32(17, seq, false);
  out.set(body, REALTIME_HEADER_BYTES);
  return out;
}

export function decodeBinaryFrame(frame: Uint8Array): DecodedBinaryFrame | null {
  if (!(frame instanceof Uint8Array)) return null;
  if (frame.byteLength < REALTIME_HEADER_BYTES || frame.byteLength > REALTIME_MAX_BYTES) {
    return null;
  }
  const type = frame[0]!;
  let sidHex = "";
  for (let i = 1; i < 17; i += 1) {
    sidHex += frame[i]!.toString(16).padStart(2, "0");
  }
  const view = new DataView(frame.buffer, frame.byteOffset, frame.byteLength);
  const n = view.getUint32(17, false);
  return {
    type,
    sidHex,
    n,
    body: frame.subarray(REALTIME_HEADER_BYTES),
  };
}

export function encodeControlFrame(sidHex: string, seq: number, payload: unknown): Uint8Array {
  const body = UTF8_ENCODER.encode(JSON.stringify(payload));
  return encodeBinaryFrame(FRAME_TYPE_CONTROL, sidHex, seq, body);
}

export function decodeControlFrame(frame: Uint8Array): DecodedControlFrame | null {
  const decoded = decodeBinaryFrame(frame);
  if (!decoded || decoded.type !== FRAME_TYPE_CONTROL) return null;
  try {
    const jsonText = UTF8_DECODER.decode(decoded.body);
    const payload: unknown = JSON.parse(jsonText);
    return { type: decoded.type, sidHex: decoded.sidHex, n: decoded.n, payload };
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

export function encodeCapabilitiesFrame(
  sidHex: string,
  seq: number,
  event: CapabilitiesEvent,
): Uint8Array {
  return encodeControlFrame(sidHex, seq, event);
}

export interface DecodedCapabilitiesFrame {
  readonly sidHex: string;
  readonly n: number;
  readonly event: CapabilitiesEvent;
}

export function decodeCapabilitiesFrame(frame: Uint8Array): DecodedCapabilitiesFrame | null {
  const decoded = decodeControlFrame(frame);
  if (!decoded) return null;
  const event = parseCapabilitiesEvent(decoded.payload);
  if (!event) return null;
  return { sidHex: decoded.sidHex, n: decoded.n, event };
}

export function reduceCapabilitiesFrames(
  frames: readonly { frame: Uint8Array; receivedAtMs: number }[],
): Map<string, DeviceCapabilityEntry> {
  const lastSeqBySid = new Map<string, number>();
  const entries = new Map<string, DeviceCapabilityEntry>();

  for (const item of frames) {
    const decoded = decodeCapabilitiesFrame(item.frame);
    if (!decoded) continue;
    const prev = lastSeqBySid.get(decoded.sidHex);
    if (prev !== undefined && decoded.n <= prev) continue;
    lastSeqBySid.set(decoded.sidHex, decoded.n);
    const ttlMs = decoded.event.ttlMs ?? CAPABILITIES_DEFAULT_TTL_MS;
    entries.set(decoded.sidHex, {
      deviceId: decoded.sidHex,
      controls: decoded.event.controls,
      receivedAtMs: item.receivedAtMs,
      expiresAtMs: item.receivedAtMs + ttlMs,
    });
  }

  return entries;
}
