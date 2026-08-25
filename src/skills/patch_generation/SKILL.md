---
name: patch_generation
description: Turn a confirmed root cause into a minimal, reviewable code change that fixes the bug without altering unrelated behavior.
triggers: fix, patch, apply fix, generate patch, write code, implement fix, change code
mcp_tools: read_file, apply_patch
steps:
  - Confirm the root cause has already been established — do not patch speculatively
  - Identify the smallest change that resolves the discrepancy at its source
  - Preserve existing function signatures and public interfaces unless the root cause requires otherwise
  - Avoid touching unrelated code, formatting, or unrelated tests
  - Document the change with a short comment only if the reason is non-obvious
  - Produce the change as a unified diff
output_schema: >
  A JSON object with fields: target_file (string), diff (string, unified
  diff format with ---/+++/@@ hunks), rationale (string), risk_notes
  (string, optional).
---

# Patch Generation

Use this skill once a root cause has been identified (typically by
bug_diagnosis) and it's time to write the actual fix.

## Procedure

1. **Confirm the root cause first.** If you don't have a specific file,
   line, and explanation of *why* the current code is wrong, go back to
   diagnosis — don't guess at a fix and see if it happens to work.

2. **Find the smallest change that fixes the cause, not the symptom.** If
   the root cause is "caller doesn't provide a field the callee now
   requires," the fix is almost always to make the caller provide it — not
   to make the callee stop requiring it. Loosening a validation you just
   diagnosed as newly-correct reintroduces the bug it was added to catch.

3. **Preserve signatures and public interfaces.** Don't rename parameters,
   change return types, or restructure call sites beyond what the fix
   actually requires. A reviewer should be able to see at a glance that the
   change is scoped to the bug.

4. **Touch only what the fix requires.** No drive-by refactors, no
   formatting changes to untouched lines, no "while I'm here" cleanup —
   those make the diff harder to review and harder to attribute if
   something regresses.

5. **Comment only the non-obvious.** If the fix itself is self-explanatory
   from the code, don't narrate it. Add a comment only when there's a
   hidden reason a future reader could plausibly miss (e.g. why a value is
   computed a particular way).

6. **Emit a unified diff.** Standard `---`/`+++`/`@@` hunk format, scoped to
   exactly the lines that changed, so it can be reviewed and applied
   mechanically.

## What NOT to do

- Don't apply the patch yourself as part of this skill — that's a separate,
  approved action (`apply_patch` is invoked only after human approval).
- Don't expand scope to "improve" surrounding code you didn't need to
  touch.
