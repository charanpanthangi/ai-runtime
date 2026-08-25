"""Layer 11 smoke test: static import/structure check for the Streamlit UI.

Full UI testing requires a browser -- this only confirms the module imports
cleanly and defines the pieces the app depends on (session_state defaults,
the harness thread function, the approval gate).

Run with: uv run python scripts/smoke_ui.py
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.ui import app

REQUIRED_SESSION_STATE_KEYS = {
    "task_id",
    "thread_id",
    "harness_thread",
    "approval_event",
    "approval_result",
    "observations",
    "status",
    "final_answer",
}

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def main() -> int:
    print("--- session_state defaults ---")
    defaults = app.SESSION_STATE_DEFAULTS
    check("SESSION_STATE_DEFAULTS is a dict", isinstance(defaults, dict))
    missing = REQUIRED_SESSION_STATE_KEYS - set(defaults)
    check(f"all required session_state keys defined (missing: {sorted(missing) or 'none'})", not missing)

    print("\n--- harness thread function ---")
    check("run_harness_thread exists", hasattr(app, "run_harness_thread"))
    check("run_harness_thread is callable", callable(getattr(app, "run_harness_thread", None)))
    sig = inspect.signature(app.run_harness_thread)
    expected_params = {"task_description", "task_id", "observation_queue", "approval_event", "run_status"}
    check(
        f"run_harness_thread accepts {sorted(expected_params)}",
        expected_params <= set(sig.parameters),
    )

    print("\n--- approval gate ---")
    check("render_approval_gate exists", hasattr(app, "render_approval_gate"))
    check("render_approval_gate is callable", callable(getattr(app, "render_approval_gate", None)))

    print("\n--- other core pieces ---")
    for name in ("init_session_state", "render_sidebar", "render_trace", "render_completion", "drain_observation_queue", "main"):
        check(f"{name} exists and is callable", callable(getattr(app, name, None)))

    print("\n" + "=" * 64)
    if not failures:
        print("UI smoke test PASSED")
        return 0

    print(f"UI smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
