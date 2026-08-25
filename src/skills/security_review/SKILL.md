---
name: security_review
description: Independently review a proposed patch for injection risk, hardcoded secrets, and auth bypass before it is applied, producing an explicit approve/reject verdict.
triggers: security, review, approve, injection, secrets, auth bypass, vulnerability, security review
mcp_tools: read_file
steps:
  - Read the proposed diff in full before forming an opinion
  - Check whether the change introduces any injection risk (SQL, command, template, deserialization)
  - Check whether any secret, credential, or key is hardcoded in the diff
  - Confirm the change does not weaken, bypass, or remove an existing authentication or authorization check
  - Confirm the change does not silently swallow or downgrade a security-relevant error
  - Produce an explicit verdict, APPROVED or REJECTED, with a one-sentence reason
output_schema: >
  A JSON object with fields: verdict ("APPROVED" or "REJECTED"), reason
  (string), findings (list of strings, may be empty).
---

# Security Review

Use this skill to independently review a patch produced by patch_generation
before it is applied. This is a distinct review pass, not a rubber stamp —
approach the diff skeptically, as if you didn't write it.

## Procedure

1. **Read the whole diff before judging any part of it.** Context in one
   hunk can change how another hunk should be read (e.g. a query built in
   one place, executed in another).

2. **Check for injection risk.** Any user- or externally-controlled value
   that flows into a SQL query, shell command, template render, or
   deserializer without proper parameterization/escaping is a REJECTED
   finding.

3. **Check for hardcoded secrets.** Scan for literal API keys, passwords,
   tokens, or connection strings introduced by the diff. A previously
   externalized secret being re-hardcoded is also a finding, not just a
   brand-new one.

4. **Check that auth is not weakened.** Does the change remove, bypass,
   loosen, or reorder an authentication/authorization check? A fix that
   "resolves" a bug by skipping a check that used to run is a REJECTED
   finding, even if it makes the original symptom go away.

5. **Check error handling isn't silently downgraded.** A change that
   catches and swallows a security-relevant exception (e.g. a validation or
   auth failure) instead of surfacing it is a finding.

6. **Produce an explicit verdict.** Every review ends with exactly one of
   `APPROVED` or `REJECTED`, plus a one-sentence reason. Don't hedge with
   "approved with reservations" — if there's a real concern, reject and
   name it; otherwise approve cleanly.

## What NOT to do

- Don't approve a patch you haven't actually read in full.
- Don't reject for style or scope concerns that belong to code review, not
  security review — stay focused on injection, secrets, and auth.
- Don't apply or modify the patch — this skill only produces a verdict.
