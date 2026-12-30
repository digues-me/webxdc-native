#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/reference/secret/v1"
OUT="$ROOT/packs/secret-v1.secret.xdc"

mkdir -p "$ROOT/packs"
rm -f "$OUT"

(cd "$SRC" && zip -q -X -9 "$OUT" manifest.toml native.json index.html)

COMP_SIZE=$(wc -c < "$OUT" | tr -d ' ')
NATIVE_SIZE=$(wc -c < "$SRC/native.json" | tr -d ' ')
echo "Packed $OUT (${COMP_SIZE} bytes compressed, native.json ${NATIVE_SIZE} bytes)"
