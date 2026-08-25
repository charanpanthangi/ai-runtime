---
name: verification
description: Confirm a patch actually fixes the bug and hasn't broken anything else, by running the test suite and optionally checking the UI in a browser.
triggers: verify, verification, run tests, test pass, regression check, confirm fix
mcp_tools: run_tests, open_browser
steps:
  - Run the full existing test suite, not just the previously failing tests
  - Confirm the specific test(s) that were failing before the patch now pass
  - Confirm no previously passing test now fails
  - Optionally open a browser to verify UI behavior if the bug has a user-visible component
  - Report a clear pass/fail verdict with the full test output attached
output_schema: >
  A JSON object with fields: verdict ("PASS" or "FAIL"),
  previously_failing_now_passing (list of test names), regressions (list of
  test names, should be empty), test_output (string), ui_checked (boolean).
---

# Verification

Use this skill after a patch has been applied, to confirm it actually
resolved the bug without introducing regressions.

## Procedure

1. **Run the full test suite, not a subset.** Running only the
   previously-failing tests can't tell you whether the fix broke something
   else. Always run the whole suite the diagnosis/patch touched.

2. **Confirm the previously-failing tests now pass.** Name them explicitly
   and confirm each one's new result — "tests pass" without naming which
   ones is not sufficient evidence the actual bug is fixed.

3. **Confirm nothing that was passing now fails.** A patch that fixes the
   reported bug but breaks something else is not done. Compare the full
   before/after test results, not just the delta you expected.

4. **Optionally check the UI.** If the bug has a user-visible surface
   (a form, a page, a visible error state), open a browser and exercise the
   golden path plus the specific broken scenario, to confirm behavior
   matches expectations beyond what the test suite asserts. Skip this step
   for purely backend/logic fixes with no UI surface.

5. **Report a clear verdict.** PASS or FAIL, with the full test output
   attached so the result is auditable, not just asserted.

## What NOT to do

- Don't report PASS based on partial test runs.
- Don't skip the regression check because the target tests passed — a
  narrowly-scoped fix can still have wide-reaching side effects.
- Don't silently treat a flaky or skipped test as a pass.
