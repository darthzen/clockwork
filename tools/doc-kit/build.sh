#!/usr/bin/env bash
# build.sh — assemble a document from its section files.
#
# Usage: build.sh <doc-repo> [output]
#
# <doc-repo> must contain a doc-kit.config naming doc_root (the directory
# with one file per section) and build_out (the assembled document). The
# output defaults to build_out. Section files are concatenated in
# filename order, with exactly one blank line between files.
set -euo pipefail

REPO="$(cd "$1" && pwd)"
OUT="${2:-}"
CONFIG="$REPO/doc-kit.config"
[ -f "$CONFIG" ] || { echo "FAIL: no doc-kit.config in $REPO" >&2; exit 1; }

get() { sed -n "s/^$1=//p" "$CONFIG" | head -1; }

ROOT_DIR="$(get doc_root)"
[ -n "$ROOT_DIR" ] || { echo "FAIL: doc_root missing in $CONFIG" >&2; exit 1; }
[ -n "$OUT" ] || OUT="$(get build_out)"
[ -n "$OUT" ] || { echo "FAIL: build_out missing in $CONFIG" >&2; exit 1; }

DIR="$REPO/$ROOT_DIR"
[ -d "$DIR" ] || { echo "FAIL: section dir not found: $DIR" >&2; exit 1; }

: > "$OUT"
for f in "$DIR"/*.md; do
  cat "$f" >> "$OUT"
  # keep exactly one blank line between files
  [ -z "$(tail -c 1 "$OUT")" ] || echo >> "$OUT"
done
