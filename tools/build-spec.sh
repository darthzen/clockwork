#!/usr/bin/env bash
# build-spec.sh — assemble PLAN.md from spec/*.md via the bundled doc-kit.
# Usage: tools/build-spec.sh [output]
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/tools/doc-kit/build.sh" "$ROOT" "${1:-$ROOT/PLAN.md}"
