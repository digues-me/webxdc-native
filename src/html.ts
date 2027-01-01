import { sanitizeMultiline, sliceCodePoints } from "agent-chat-controls";

export const HTML_CARD_VERSION = 1 as const;
export const HTML_CARD_MIN_ASPECT_RATIO = 0.5;
export const HTML_CARD_MAX_ASPECT_RATIO = 3;
export const HTML_CARD_VIEWPORT_WIDTH = 360;
export const HTML_CARD_MAX_HTML_BYTES = 65_536;
export const HTML_CARD_MAX_ENTRIES = 64;
export const HTML_CARD_MAX_TOTAL_BYTES = 524_288;
export const HTML_CARD_MAX_SPOKEN_CODE_POINTS = 2_000;

export interface HtmlManifest {
  readonly schema: 1;
  readonly type: "html";
  readonly version: 1;
  readonly aspectRatio: number;
  readonly reservedHeightPx: number;
}

export interface HtmlArchiveEntry {
  readonly name: string;
  readonly uncompressedBytes: number;
}

export interface HtmlArchiveValidationResult {
  readonly ok: boolean;
  readonly reason?: string;
  readonly totalUncompressedBytes?: number;
}

export function parseHtmlManifest(raw: unknown): HtmlManifest | null {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  if (obj.schema !== 1 || obj.type !== "html" || obj.version !== HTML_CARD_VERSION) {
    return null;
  }
  const ar = obj.aspectRatio;
  if (
    typeof ar !== "number" ||
    !Number.isFinite(ar) ||
    ar < HTML_CARD_MIN_ASPECT_RATIO ||
    ar > HTML_CARD_MAX_ASPECT_RATIO
  ) {
    return null;
  }
  return {
    schema: 1,
    type: "html",
    version: 1,
    aspectRatio: ar,
    reservedHeightPx: Math.round(HTML_CARD_VIEWPORT_WIDTH / ar),
  };
}

export function isValidHtmlArchivePath(name: string): boolean {
  if (typeof name !== "string" || name.length === 0) return false;
  if (name.includes("\0") || name.includes("\\")) return false;
  if (/%2f/i.test(name) || /%5c/i.test(name)) return false;
  if (name.startsWith("/") || name.endsWith("/")) return false;
  const segments = name.split("/");
  for (const seg of segments) {
    if (seg.length === 0 || seg === "." || seg === "..") return false;
  }
  return true;
}

export function validateHtmlArchiveEntries(
  entries: readonly HtmlArchiveEntry[],
): HtmlArchiveValidationResult {
  if (!Array.isArray(entries) || entries.length === 0) {
    return { ok: false, reason: "Archive has no entries" };
  }
  if (entries.length > HTML_CARD_MAX_ENTRIES) {
    return { ok: false, reason: `Archive exceeds ${HTML_CARD_MAX_ENTRIES} entries` };
  }

  const seen = new Set<string>();
  let total = 0;
  let hasCardHtml = false;

  for (const entry of entries) {
    if (!isValidHtmlArchivePath(entry.name)) {
      return { ok: false, reason: `Invalid archive path: ${entry.name}` };
    }
    if (seen.has(entry.name)) {
      return { ok: false, reason: `Duplicate archive entry: ${entry.name}` };
    }
    seen.add(entry.name);

    if (
      typeof entry.uncompressedBytes !== "number" ||
      !Number.isInteger(entry.uncompressedBytes) ||
      entry.uncompressedBytes < 0
    ) {
      return { ok: false, reason: `Invalid size for entry: ${entry.name}` };
    }

    if (entry.name === "card.html") {
      hasCardHtml = true;
      if (entry.uncompressedBytes > HTML_CARD_MAX_HTML_BYTES) {
        return { ok: false, reason: `card.html exceeds ${HTML_CARD_MAX_HTML_BYTES} bytes` };
      }
    }

    total += entry.uncompressedBytes;
    if (total > HTML_CARD_MAX_TOTAL_BYTES) {
      return { ok: false, reason: `Archive exceeds ${HTML_CARD_MAX_TOTAL_BYTES} uncompressed bytes` };
    }
  }

  if (!hasCardHtml) {
    return { ok: false, reason: "Missing card.html at archive root" };
  }

  return { ok: true, totalUncompressedBytes: total };
}

const SKIP_SUBTREE_TAGS = new Set(["head", "script", "style", "template", "noscript"]);
const VOID_TAGS = new Set([
  "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
]);
const BLOCK_TAGS = new Set([
  "address", "article", "aside", "blockquote", "br", "caption", "dd", "details", "dialog",
  "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
  "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "summary",
  "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
]);

function decodeEntities(text: string): string {
  return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (full, entity: string) => {
    const low = entity.toLowerCase();
    if (low === "amp") return "&";
    if (low === "lt") return "<";
    if (low === "gt") return ">";
    if (low === "quot") return "\"";
    if (low === "apos" || low === "#39") return "'";
    if (low === "nbsp") return " ";
    if (low.startsWith("#x")) {
      const cp = parseInt(low.slice(2), 16);
      return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : full;
    }
    if (low.startsWith("#")) {
      const cp = parseInt(low.slice(1), 10);
      return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : full;
    }
    return full;
  });
}

function parseAttributes(rawAttrs: string): Map<string, string> {
  const attrs = new Map<string, string>();
  const re = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(rawAttrs)) !== null) {
    const name = m[1]!.toLowerCase();
    const val = m[2] ?? m[3] ?? m[4] ?? "";
    attrs.set(name, decodeEntities(val));
  }
  return attrs;
}

function hasInlineDisplayNone(style: string | undefined): boolean {
  if (!style) return false;
  return /(?:^|;)\s*display\s*:\s*none(?:\s*!important)?\s*(?:;|$)/i.test(style);
}

function truncateCodePoints(text: string, maxCodePoints: number): string {
  return sliceCodePoints(text, maxCodePoints).trimEnd();
}

/**
 * Deterministic spoken-text extraction per webxdc-native spec/types/html/v1.md §4.
 */
export function extractHtmlSpokenText(html: string): string {
  if (typeof html !== "string" || html.length === 0) return "";
  const withoutComments = html
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<!doctype\b[^>]*>/gi, "");
  const tokenRe = /<(\/?)([a-zA-Z][a-zA-Z0-9:-]*)([^>]*)>|([^<]+)/g;

  const chunks: string[] = [];
  const skipStack: string[] = [];
  let svgDepth = 0;
  let inSvgTitle = false;

  let m: RegExpExecArray | null;
  while ((m = tokenRe.exec(withoutComments)) !== null) {
    const [, slash, rawTag, rawAttrs, textNode] = m;
    if (textNode !== undefined) {
      if (skipStack.length === 0 && (svgDepth === 0 || inSvgTitle)) {
        chunks.push(decodeEntities(textNode));
      }
      continue;
    }

    const tag = rawTag!.toLowerCase();
    const isClose = slash === "/";
    const selfClosing = rawAttrs!.trimEnd().endsWith("/") || VOID_TAGS.has(tag);

    if (isClose) {
      if (skipStack.length > 0 && skipStack[skipStack.length - 1] === tag) {
        skipStack.pop();
      }
      if (tag === "svg" && svgDepth > 0) svgDepth -= 1;
      if (tag === "title" && inSvgTitle) {
        inSvgTitle = false;
        if (skipStack.length === 0) chunks.push("\n");
      }
      if (skipStack.length === 0 && BLOCK_TAGS.has(tag)) {
        chunks.push("\n");
      }
      continue;
    }

    if (skipStack.length > 0) {
      if (!selfClosing && skipStack[skipStack.length - 1] === tag) {
        skipStack.push(tag);
      }
      continue;
    }

    const attrs = parseAttributes(rawAttrs!);
    const isHidden =
      SKIP_SUBTREE_TAGS.has(tag) ||
      attrs.has("hidden") ||
      attrs.get("aria-hidden")?.trim().toLowerCase() === "true" ||
      hasInlineDisplayNone(attrs.get("style"));

    if (isHidden) {
      if (!selfClosing) skipStack.push(tag);
      continue;
    }

    if (tag === "svg" && !selfClosing) {
      svgDepth += 1;
      continue;
    }
    if (svgDepth > 0 && tag === "title" && !selfClosing) {
      inSvgTitle = true;
      chunks.push("\n");
      continue;
    }
    if (tag === "img") {
      const alt = attrs.get("alt");
      if (alt && alt.trim().length > 0) {
        chunks.push(` ${alt.trim()} `);
      }
      continue;
    }
    if (BLOCK_TAGS.has(tag)) {
      chunks.push("\n");
    }
  }

  const normalizedLines = chunks
    .join("")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => line.replace(/[ \t\f\v]+/g, " ").trim())
    .filter((line) => line.length > 0)
    .join("\n");

  const sanitized = sanitizeMultiline(normalizedLines, Number.MAX_SAFE_INTEGER, 0) ?? "";
  return truncateCodePoints(sanitized, HTML_CARD_MAX_SPOKEN_CODE_POINTS);
}

/**
 * Derives a concise, descriptive plain-text title for an `html` v1 card's `manifest.toml` `name`
 * so clients and chat-list summaries have a meaningful title without parsing the archive body.
 * Callers writing `manifest.toml` must TOML-escape quotes and backslashes.
 */
export function deriveHtmlManifestName(html: string, explicitTitle?: string): string {
  const fromExplicit = explicitTitle?.replace(/[\r\n]+/g, " ").replace(/[ \t\f\v]+/g, " ").trim();
  if (fromExplicit) {
    return sliceCodePoints(fromExplicit, 80);
  }
  const firstLine = extractHtmlSpokenText(html)
    .split("\n")
    .map((line) => line.trim())
    .find((line) => line.length > 0);
  if (firstLine) {
    return sliceCodePoints(firstLine, 80);
  }
  return "Card";
}
