#!/usr/bin/env bash
# check-spec.sh — run the doc-kit completeness gate on PLAN.md.
# Usage: tools/check-spec.sh [path/to/PLAN.md]
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/tools/doc-kit/check.sh" "$ROOT" "${1:-$ROOT/PLAN.md}"
