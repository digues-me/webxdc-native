import {
  createCipheriv,
  createDecipheriv,
  createPrivateKey,
  createPublicKey,
  diffieHellman,
  generateKeyPairSync,
  hkdfSync,
} from "node:crypto";
import { MAX_SECRET_PLAINTEXT_BYTES, SECRET_SEAL_INFO } from "agent-chat-controls";

// Standard ASN.1 DER prefixes for raw 32-byte X25519 keys (RFC 8410).
const X25519_SPKI_PREFIX = Buffer.from("302a300506032b656e032100", "hex");
const X25519_PKCS8_PREFIX = Buffer.from("302e020100300506032b656e04220420", "hex");
const SEAL_VERSION = 0x01;
const SEAL_INFO_BUF = Buffer.from(SECRET_SEAL_INFO, "utf8");
const AUTH_TAG_BYTES = 16;
const NONCE_BYTES = 12;
const KEY_BYTES = 32;

export interface SecretHandoffKeyPair {
  /** Base64url (no padding) raw 32-byte X25519 public key. */
  publicKey: string;
  /** Raw 32-byte X25519 private key. Zero-fill after use. */
  privateKey: Buffer;
}

function publicKeyObjectFromRaw(raw: Buffer) {
  if (raw.length !== 32) throw new Error("X25519 public key must be 32 bytes");
  return createPublicKey({
    key: Buffer.concat([X25519_SPKI_PREFIX, raw]),
    format: "der",
    type: "spki",
  });
}

function privateKeyObjectFromRaw(raw: Buffer) {
  if (raw.length !== 32) throw new Error("X25519 private key must be 32 bytes");
  return createPrivateKey({
    key: Buffer.concat([X25519_PKCS8_PREFIX, raw]),
    format: "der",
    type: "pkcs8",
  });
}

function isAllZero(buf: Buffer): boolean {
  let acc = 0;
  for (let i = 0; i < buf.length; i += 1) acc |= buf[i]!;
  return acc === 0;
}

export function generateSecretHandoffKeyPair(): SecretHandoffKeyPair {
  const { publicKey, privateKey } = generateKeyPairSync("x25519");
  const spki = publicKey.export({ format: "der", type: "spki" });
  const pkcs8 = privateKey.export({ format: "der", type: "pkcs8" });
  const rawPublic = spki.subarray(spki.length - 32);
  const rawPrivate = Buffer.from(pkcs8.subarray(pkcs8.length - 32));
  return {
    publicKey: rawPublic.toString("base64url"),
    privateKey: rawPrivate,
  };
}

export function sealSecretValues(
  handoffPkBase64Url: string,
  values: Record<string, string>,
): string {
  const recipientPk = Buffer.from(handoffPkBase64Url, "base64url");
  if (recipientPk.length !== 32) {
    throw new Error("Invalid handoff_pk length");
  }
  const plaintext = Buffer.from(JSON.stringify(values), "utf8");
  if (plaintext.length === 0 || plaintext.length > MAX_SECRET_PLAINTEXT_BYTES) {
    throw new Error(`Secret plaintext exceeds ${MAX_SECRET_PLAINTEXT_BYTES} bytes`);
  }

  const ephemeral = generateSecretHandoffKeyPair();
  const epk = Buffer.from(ephemeral.publicKey, "base64url");
  let ss: Buffer | null = null;
  let okm: Buffer | null = null;
  try {
    ss = diffieHellman({
      privateKey: privateKeyObjectFromRaw(ephemeral.privateKey),
      publicKey: publicKeyObjectFromRaw(recipientPk),
    });
    if (isAllZero(ss)) throw new Error("Invalid X25519 shared secret");

    const salt = Buffer.concat([epk, recipientPk]);
    okm = Buffer.from(hkdfSync("sha256", ss, salt, SEAL_INFO_BUF, KEY_BYTES + NONCE_BYTES));
    const key = okm.subarray(0, KEY_BYTES);
    const nonce = okm.subarray(KEY_BYTES, KEY_BYTES + NONCE_BYTES);
    const aad = Buffer.concat([SEAL_INFO_BUF, epk, recipientPk]);

    const cipher = createCipheriv("chacha20-poly1305", key, nonce, {
      authTagLength: AUTH_TAG_BYTES,
    });
    cipher.setAAD(aad, { plaintextLength: plaintext.length });
    const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
    const tag = cipher.getAuthTag();

    return Buffer.concat([Buffer.from([SEAL_VERSION]), epk, ciphertext, tag]).toString("base64url");
  } finally {
    plaintext.fill(0);
    ss?.fill(0);
    okm?.fill(0);
    ephemeral.privateKey.fill(0);
  }
}

export function unsealSecretValues(
  handoffPkBase64Url: string,
  privateKey: Buffer,
  sealedBase64Url: string,
): Record<string, string> {
  const recipientPk = Buffer.from(handoffPkBase64Url, "base64url");
  if (recipientPk.length !== 32) {
    throw new Error("Invalid handoff_pk length");
  }
  const raw = Buffer.from(sealedBase64Url, "base64url");
  if (raw.length < 1 + 32 + 2 + AUTH_TAG_BYTES) {
    throw new Error("Sealed secret payload too short");
  }
  if (raw[0] !== SEAL_VERSION) {
    throw new Error(`Unsupported sealed secret version: ${raw[0]}`);
  }

  const epk = raw.subarray(1, 33);
  const tag = raw.subarray(raw.length - AUTH_TAG_BYTES);
  const ciphertext = raw.subarray(33, raw.length - AUTH_TAG_BYTES);

  const ss = diffieHellman({
    privateKey: privateKeyObjectFromRaw(privateKey),
    publicKey: publicKeyObjectFromRaw(epk),
  });
  if (isAllZero(ss)) throw new Error("Invalid X25519 shared secret");

  const salt = Buffer.concat([epk, recipientPk]);
  const okm = Buffer.from(hkdfSync("sha256", ss, salt, SEAL_INFO_BUF, KEY_BYTES + NONCE_BYTES));
  const key = okm.subarray(0, KEY_BYTES);
  const nonce = okm.subarray(KEY_BYTES, KEY_BYTES + NONCE_BYTES);
  const aad = Buffer.concat([SEAL_INFO_BUF, epk, recipientPk]);

  try {
    const decipher = createDecipheriv("chacha20-poly1305", key, nonce, {
      authTagLength: AUTH_TAG_BYTES,
    });
    decipher.setAAD(aad, { plaintextLength: ciphertext.length });
    decipher.setAuthTag(tag);
    const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
    if (plaintext.length > MAX_SECRET_PLAINTEXT_BYTES) {
      throw new Error("Unsealed secret payload exceeds maximum size");
    }
    const parsed: unknown = JSON.parse(plaintext.toString("utf8"));
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Unsealed secret payload must be a JSON object");
    }
    const result: Record<string, string> = Object.create(null);
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof v !== "string") {
        throw new Error(`Secret field "${k}" must be a string`);
      }
      result[k] = v;
    }
    return result;
  } finally {
    ss.fill(0);
    okm.fill(0);
  }
}
