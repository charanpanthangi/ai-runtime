---
name: bug_diagnosis
description: Trace a reported bug from symptom to root cause by walking the call chain, checking recent commits, and finding the discrepancy between what changed and what callers still expect.
triggers: bug, diagnose, diagnosis, failing, broken, error, root cause, traceback, regression
mcp_tools: read_file, search_repo
steps:
  - Read the error message or bug report carefully and extract the exact symptom
  - Trace the call chain from the entry point down to where the failure actually occurs
  - Check recent commits for changes to files anywhere in that call chain
  - Identify the discrepancy between what the recent change now requires and what the calling code still provides
  - Locate the precise root cause file and line number
  - Summarize the root cause in one or two sentences before handing off to patch_generation
output_schema: >
  A JSON object with fields: symptom (string), call_chain (list of function
  qualnames from entry point to failure point), suspect_commit (commit id or
  null), root_cause_file (string), root_cause_line (integer),
  root_cause_summary (string).
---

# Bug Diagnosis

Use this skill when a task describes something that used to work and now
doesn't, or when you're handed an error message / failing test and asked to
find the cause.

## Procedure

1. **Read the symptom precisely.** Don't paraphrase yet — capture the exact
   error message, stack trace, or user-reported behavior. If a test is
   failing, capture which test and its actual failure output, not just its
   name.

2. **Trace the call chain.** Start from the entry point the user actually
   interacts with (an HTTP handler, a CLI command, a UI action) and follow
   the calls down to where the exception is raised or the wrong value
   appears. Do not stop at the first frame in the traceback — the frame
   that *raises* is often not the frame that's *wrong*. A validator
   rejecting bad input is doing its job; the bug is usually upstream, in
   whatever produced the bad input.

3. **Check recent commits along that call chain.** Anything that changed
   recently in a file the call chain passes through is a prime suspect,
   especially if the change added a new requirement (a new required field,
   a new precondition, a new validation rule).

4. **Find the discrepancy.** The classic shape of this kind of bug: file A
   was updated to require something new; file B, which calls into file A,
   was never updated to provide it. State explicitly what A now requires
   and what B still does instead.

5. **Pin down the root cause file and line.** Not the file where the error
   *appears* — the file where the actual mistake *is*. These are often
   different files.

6. **Summarize before handing off.** Write one or two sentences a patch
   author could act on without re-deriving your reasoning: what's missing
   or wrong, and exactly where.

## What NOT to do

- Don't propose a fix as part of this skill. Diagnosis and patching are
  separate steps for a reason — conflating them leads to patching the
  symptom (e.g. loosening a validator) instead of the cause.
- Don't stop at "it raises `SomeError` here." That's a location, not a root
  cause, until you can say *why* the precondition wasn't met.
