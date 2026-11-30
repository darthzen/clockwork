#!/usr/bin/env bash
# test.sh — prove that check.sh catches its own failures.
#
# Usage: test.sh
#
# Builds a broken copy of a sample sectioned document in a temp directory
# for each case (duplicate heading, empty section, missing decision
# citation, leftover review tag, leftover TODO, odd fence count, dangling
# N.M reference) and asserts the check fails on each; then asserts the
# check passes on the sample. Exits 1 on any miss.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"

# sed_in <script> <file> — sed in place, on GNU and BSD sed alike
# (`sed -i` takes a backup suffix on BSD and none on GNU).
sed_in() {
  local script="$1" file="$2" tmp="$2.sed-tmp"
  sed -e "$script" "$file" > "$tmp" && mv "$tmp" "$file"
}

# insert_line <line-number> <text> <file> — put text before a line
# (one-line `sed Ni text` is GNU-only).
insert_line() {
  local at="$1" text="$2" file="$3" tmp="$3.ins-tmp"
  awk -v at="$at" -v text="$text" 'NR == at { print text } { print }' "$file" > "$tmp" && mv "$tmp" "$file"
}
trap 'rm -rf "$TMP"' EXIT

pass=0
failn=0

# make_sample — a minimal document repo: config, spec/ files, built doc
make_sample() {
  mkdir -p "$TMP/spec"
  cat > "$TMP/doc-kit.config" <<'CFG'
doc_root=spec
build_out=PLAN.md
sections=
## 1. One
## 2. Two
decisions=D1 D2
review_ids=B1 C3
CFG
  cat > "$TMP/spec/01-one.md" <<'MD'
## 1. One

Body one, decided per D1.

### 1.1 Sub

More body.
MD
  cat > "$TMP/spec/02-two.md" <<'MD'
## 2. Two

Body two, decided per D2.
MD
  bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
}

# expect_fail <name> — run the check on the sample, want non-zero
expect_fail() {
  if bash "$SCRIPT_DIR/check.sh" "$TMP" "$TMP/PLAN.md" >/dev/null 2>&1; then
    echo "FAIL: case $1: check passed on a broken document" >&2
    failn=$((failn + 1))
  else
    echo "ok: case $1: check fails as expected"
    pass=$((pass + 1))
  fi
}

make_sample
insert_line 2 '## 1. One' "$TMP/PLAN.md"
expect_fail "duplicate heading"

make_sample
insert_line 3 '## 1. One' "$TMP/PLAN.md"
expect_fail "heading appears twice"

make_sample
# empty section: delete the body lines between the two headings
awk '/^## 2\. Two$/{skip=1; next} !skip' "$TMP/PLAN.md" > "$TMP/PLAN.md.new"
mv "$TMP/PLAN.md.new" "$TMP/PLAN.md"
printf '## 2. Two\n' > "$TMP/spec/02-two.md"
expect_fail "empty section"

make_sample
sed_in 's/D1//g' "$TMP/PLAN.md"
sed_in 's/D1//g' "$TMP/spec/01-one.md"
expect_fail "missing decision citation"

make_sample
sed_in 's/Body one, decided per D1./Body one, decided per D1 (B1)./' "$TMP/spec/01-one.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "leftover review tag"

make_sample
sed_in 's/Body two, decided per D2./Body two, decided per D2 (C3)./' "$TMP/spec/02-two.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "leftover review tag (bare id in parens)"

make_sample
sed_in 's/decisions=D1 D2/decisions=D1 D2 D3/' "$TMP/doc-kit.config"
expect_fail "decision never cited"

make_sample
sed_in 's/Body one, decided per D1./Body one, decided per D1. TODO rest/' "$TMP/spec/01-one.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "leftover TODO"

make_sample
echo '```' >> "$TMP/spec/02-two.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "odd fence count"

make_sample
sed_in 's/More body./More body, see 9.9/' "$TMP/spec/01-one.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "dangling N.M reference"

# The next three cases rebuild the document after breaking a section file, so
# the build comparison cannot mask a dead heading or body check.
make_sample
sed_in 's/^## 2\. Two$/## 2. Renamed/' "$TMP/spec/02-two.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "missing heading (rebuilt)"

make_sample
# keep D2 cited in section one, so only the empty body can fail the check
sed_in 's/Body one, decided per D1./Body one, decided per D1 and D2./' "$TMP/spec/01-one.md"
printf '## 2. Two\n' > "$TMP/spec/02-two.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "empty section (rebuilt)"

make_sample
mv "$TMP/spec/01-one.md" "$TMP/spec/03-one.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
expect_fail "headings out of order (rebuilt)"
rm -f "$TMP/spec/03-one.md"

make_sample
awk '/^sections=/{print; next} /^## /{next} {print}' "$TMP/doc-kit.config" > "$TMP/doc-kit.config.new"
mv "$TMP/doc-kit.config.new" "$TMP/doc-kit.config"
expect_fail "config lists no headings"

# A long section must still pass: the body check once failed on any section
# larger than a pipe buffer.
make_sample
awk 'BEGIN { for (i = 0; i < 4000; i++) print "A long line of body text, number " i ", to exceed any pipe buffer size." }' >> "$TMP/spec/01-one.md"
bash "$SCRIPT_DIR/build.sh" "$TMP" "$TMP/PLAN.md"
if bash "$SCRIPT_DIR/check.sh" "$TMP" "$TMP/PLAN.md" >/dev/null 2>&1; then
  echo "ok: case long section: check passes"
  pass=$((pass + 1))
else
  echo "FAIL: case long section: check failed on a valid document" >&2
  failn=$((failn + 1))
fi

# the sample passes (fresh, since the last case left it broken)
make_sample
if bash "$SCRIPT_DIR/check.sh" "$TMP" "$TMP/PLAN.md" >/dev/null 2>&1; then
  echo "ok: sample document passes"
  pass=$((pass + 1))
else
  echo "FAIL: sample document does not pass its own check" >&2
  failn=$((failn + 1))
fi

echo "test: $pass passed, $failn failed"
[ "$failn" -eq 0 ]
