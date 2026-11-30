#!/usr/bin/env bash
# check.sh — completeness gate for a sectioned document.
#
# Usage: check.sh <doc-repo> [document]
#
# <doc-repo> must contain a doc-kit.config. The document defaults to the
# config's build_out. Exits 0 only when all of these hold:
#   - every required section heading (config: sections) appears exactly
#     once, in order;
#   - every section has a body line before the next heading;
#   - every decision id (config: decisions) is cited at least once;
#   - no review tag (config: review_ids) or bare id remains;
#   - no TBD or TODO placeholder remains;
#   - code fences are balanced;
#   - every "N.M" cross-reference resolves to an existing "### N.M"
#     heading (or a section "N");
#   - the document matches what build.sh produces from the section files.
set -euo pipefail

REPO="$(cd "$1" && pwd)"
DOC="${2:-}"
CONFIG="$REPO/doc-kit.config"
[ -f "$CONFIG" ] || { echo "FAIL: no doc-kit.config in $REPO" >&2; exit 1; }

get() { sed -n "s/^$1=//p" "$CONFIG" | head -1; }

fail() { echo "FAIL: $1" >&2; exit 1; }

[ -n "$DOC" ] || DOC="$(get build_out)"
[ -n "$DOC" ] || fail "build_out missing in $CONFIG"
[ -f "$DOC" ] || fail "document not found: $DOC"

# required headings: the config lines after sections=, up to the next key
REQUIRED=()
while IFS= read -r line; do
  REQUIRED+=("$line")
# Comment lines start with one "#"; headings start with "##" and must be kept.
done < <(awk '/^sections=/{f=1; next} f && /^[a-z_]+=/{exit} f' "$CONFIG" | grep -vE '^#([^#]|$)' | grep -v '^$')
[ "${#REQUIRED[@]}" -gt 0 ] || fail "no section headings listed under sections= in $CONFIG"
DECISIONS=$(get decisions)
REVIEW_IDS=$(get review_ids)

# --- 1. each heading exactly once, in order --------------------------------
seen=()
check_headings() {
  local i no
  for i in "${!REQUIRED[@]}"; do
    # `|| true`: a heading that is absent must reach the message below, not
    # end the script silently through pipefail.
    no=$(grep -nF "${REQUIRED[$i]}" "$DOC" | cut -d: -f1 | tr '\n' ' ' || true)
    [ -n "$no" ] || fail "missing section heading: ${REQUIRED[$i]}"
    [ $(echo $no | wc -w) -eq 1 ] || fail "heading appears more than once: ${REQUIRED[$i]}"
    seen+=("$no")
  done
  local k
  for k in "${!seen[@]}"; do
    [ "$k" -eq 0 ] && continue
    [ "${seen[$k]}" -gt "${seen[$((k-1))]}" ] || fail "headings out of order near: ${REQUIRED[$k]}"
  done
}

# --- 2. every section has a body before the next heading -------------------
check_bodies() {
  local i no next
  for i in "${!REQUIRED[@]}"; do
    no=${seen[$i]}
    if [ "$i" -lt $(( ${#REQUIRED[@]} - 1 )) ]; then
      next=${seen[$((i+1))]}
    else
      next=$(( $(wc -l < "$DOC") + 1 ))
    fi
    # One awk process, no pipe: under pipefail, `sed | grep -q` fails on a
    # long section because grep exits early and sed dies of SIGPIPE.
    awk -v first="$((no + 1))" -v last="$((next - 1))" \
        'NR >= first && NR <= last && NF { found = 1 } END { exit !found }' "$DOC" \
      || fail "section has no body: ${REQUIRED[$i]}"
  done
}

# --- 3. every decision id cited at least once ------------------------------
check_decisions() {
  local d
  for d in $DECISIONS; do
    grep -qE "${d}([^0-9]|$)" "$DOC" || fail "decision ${d} not cited"
  done
}

# --- 4. no review tags remain ----------------------------------------------
check_review_tags() {
  [ -n "$REVIEW_IDS" ] || return 0
  local pat hit
  pat=$(echo "$REVIEW_IDS" | tr ' ' '\n' | sed 's/$/\\b/' | paste -sd'|' -)
  hit=$(grep -nE "($pat)" "$DOC" || true)
  [ -z "$hit" ] || { echo "$hit" >&2; fail "review tag(s) left in the document (lines above)"; }
}

# --- 5. no TBD or TODO placeholder remains ---------------------------------
check_placeholders() {
  if grep -nE 'TBD|TODO' "$DOC"; then
    fail "TBD/TODO placeholder found (lines above)"
  fi
}

# --- 6. code fences are balanced --------------------------------------------
check_fences() {
  local count
  count=$(grep -c '^```' "$DOC" || true)
  [ $((count % 2)) -eq 0 ] || fail "unbalanced code fences: ${count} fence lines"
}

# --- 7. every N.M cross-reference resolves ----------------------------------
check_refs() {
  local refs bad
  # Fenced code and headings are skipped. Money ($1.50) and percentages (1.4%) look like N.M references; drop them first.
  refs=$( awk '/^[[:space:]]*```/ { fence = !fence; next } !fence && !/^[[:space:]]*##/' "$DOC" | sed -E 's/\$[0-9]+\.[0-9]+//g; s/[0-9]+\.[0-9]+%//g' | grep -oE '\b[1-9][0-9]?\.[1-9][0-9]?\b' | sort -u || true )
  bad=""
  local r
  for r in $refs; do
    grep -qE "^### ${r}( |\$)" "$DOC" || bad="$bad $r"
  done
  [ -z "$bad" ] || fail "unresolved section refs:${bad}"
}

# --- 8. document matches the build product -----------------------------------
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
check_build() {
  local tmp
  tmp=$(mktemp)
  "$SCRIPT_DIR/build.sh" "$REPO" "$tmp"
  cmp -s "$DOC" "$tmp" || fail "document differs from build.sh output"
  rm -f "$tmp"
}

check_headings
check_bodies
check_decisions
check_review_tags
check_placeholders
check_fences
check_refs
check_build

echo "OK: document complete ($DOC)"
