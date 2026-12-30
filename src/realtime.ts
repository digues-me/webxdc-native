import { parsePresenceEvent, type ParsePresenceOptions, type PresenceEvent } from "agent-chat-controls";

export const REALTIME_HEADER_BYTES = 21;
export const REALTIME_MAX_BYTES = 128_000;
export const REALTIME_MAX_BODY_BYTES = REALTIME_MAX_BYTES - REALTIME_HEADER_BYTES;
export const REALTIME_RECOMMENDED_CHUNK_BYTES = 16_384;
export const FRAME_TYPE_CONTROL = 0x01;
export const FRAME_TYPE_TERMINAL_OUT = 0x02;
export const FRAME_TYPE_TERMINAL_IN = 0x03;
export const FRAME_TYPE_JPEG = 0x04;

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

export function encodeJpegFrame(sidHex: string, seq: number, jpegBytes: Uint8Array): Uint8Array {
  if (!(jpegBytes instanceof Uint8Array) || jpegBytes.byteLength === 0) {
    throw new Error("jpegBytes must be a non-empty Uint8Array");
  }
  return encodeBinaryFrame(FRAME_TYPE_JPEG, sidHex, seq, jpegBytes);
}

export function decodeJpegFrame(frame: Uint8Array): DecodedBinaryFrame | null {
  const decoded = decodeBinaryFrame(frame);
  if (!decoded || decoded.type !== FRAME_TYPE_JPEG || decoded.body.byteLength === 0) {
    return null;
  }
  return decoded;
}

export function encodeTerminalOutputFrame(
  sidHex: string,
  seq: number,
  chunk: Uint8Array,
): Uint8Array {
  if (!(chunk instanceof Uint8Array) || chunk.byteLength === 0) {
    throw new Error("chunk must be a non-empty Uint8Array");
  }
  return encodeBinaryFrame(FRAME_TYPE_TERMINAL_OUT, sidHex, seq, chunk);
}

export function decodeTerminalOutputFrame(frame: Uint8Array): DecodedBinaryFrame | null {
  const decoded = decodeBinaryFrame(frame);
  if (!decoded || decoded.type !== FRAME_TYPE_TERMINAL_OUT || decoded.body.byteLength === 0) {
    return null;
  }
  return decoded;
}

export function encodeTerminalInputFrame(
  sidHex: string,
  seq: number,
  chunk: Uint8Array,
): Uint8Array {
  if (!(chunk instanceof Uint8Array) || chunk.byteLength === 0) {
    throw new Error("chunk must be a non-empty Uint8Array");
  }
  return encodeBinaryFrame(FRAME_TYPE_TERMINAL_IN, sidHex, seq, chunk);
}

export function decodeTerminalInputFrame(frame: Uint8Array): DecodedBinaryFrame | null {
  const decoded = decodeBinaryFrame(frame);
  if (!decoded || decoded.type !== FRAME_TYPE_TERMINAL_IN || decoded.body.byteLength === 0) {
    return null;
  }
  return decoded;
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
