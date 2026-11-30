# Clockwork

A ticket store for work done by AI agents, with per-run cost and quality data.
Decisions D1–D23 in DECISIONS.md are fixed; this spec implements them.

How to read this spec:

- Every list of values, fields, states, codes and endpoints is closed. If something is not listed, it does not exist in v1.
- A code block introduced as "reference code" or "reference SQL" is normative. Copy it; do not rewrite it.
- A reference written as two numbers joined by a dot, such as 4.2, points at the subsection with that number.
- Section 14 splits the build into work packages. Each one names the subsections to read, so nobody has to hold the whole spec at once.
