#!/usr/bin/env bash
# test-check-spec.sh — prove that check-spec.sh catches its own failures.
# Usage: tools/test-check-spec.sh
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/tools/doc-kit/test.sh" "$ROOT"
