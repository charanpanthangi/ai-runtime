"""Layer 6 smoke test: init the memory store, record a full task lifecycle
(steps, completion, resolution), and verify it can all be read back.

Run with: uv run python scripts/smoke_memory.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.memory.memory_store import MemoryStore

DB_PATH = ROOT / "data" / "memory.db"


def check(label: str, condition: bool, failures: list[str]) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


async def main() -> int:
    failures: list[str] = []
    store = MemoryStore()

    print(f"Initializing memory store at {DB_PATH} ...")
    await store.init(str(DB_PATH))

    description = "Login failing after yesterday's change"
    task_id = await store.create_task(description)
    print(f"Created task {task_id}: {description!r}")

    steps = [
        (
            "plan",
            {"task": description},
            {"plan": ["assemble context", "inspect code", "propose fix", "verify"]},
        ),
        (
            "context",
            {"task": description, "max_nodes": 20},
            {
                "node_count": 20,
                "edge_count": 22,
                "node_types": {"FILE": 6, "CLASS": 3, "FUNCTION": 6, "COMMIT": 4, "ISSUE": 1},
                "anchor_nodes": ["src/auth/login_controller.py", "src/auth/auth_service.py"],
                "recent_commits": ["a1b2c3d", "b1c2d3e"],
                "open_issues": ["issue-482"],
            },
        ),
        (
            "reasoning",
            {"context_summary": "AuthService.login -> TokenValidator.validate call chain"},
            {
                "root_cause": (
                    "AuthService.login builds the token claims dict without an "
                    "issued_at field, which TokenValidator now requires."
                )
            },
        ),
        (
            "action",
            {"file": "mock_repo/src/auth/auth_service.py", "change": "add issued_at to claims dict"},
            {"status": "patch applied", "tests_passed": True},
        ),
    ]

    for i, (step_type, step_input, step_output) in enumerate(steps):
        step_id = await store.add_step(task_id, i, step_type, step_input, step_output)
        print(f"  added step {i} ({step_type}): {step_id}")

    await store.update_task(
        task_id,
        "completed",
        outcome="Root cause found and fixed: added issued_at to AuthService's token claims. Tests pass.",
    )
    print("Marked task completed.")

    resolution_id = await store.record_resolution(
        task_id,
        symptom="Login fails immediately after submitting correct credentials.",
        root_cause=(
            "AuthService.login omits the 'issued_at' claim when minting tokens; "
            "TokenValidator now requires it and rejects every token."
        ),
        fix_applied="Added issued_at=datetime.now(timezone.utc).isoformat() to the claims dict in AuthService.login.",
        files_changed=["mock_repo/src/auth/auth_service.py"],
        tests_passed=True,
    )
    print(f"Recorded resolution {resolution_id}")

    print("\n--- assertions ---")

    search_results = await store.search_resolutions("login")
    check(
        "search_resolutions('login') returns the recorded resolution",
        any(r["id"] == resolution_id for r in search_results),
        failures,
    )

    fetched_task = await store.get_task(task_id)
    check("fetched task status == 'completed'", fetched_task is not None and fetched_task["status"] == "completed", failures)

    fetched_steps = await store.get_steps(task_id)
    check(f"fetched step count == 4 (got {len(fetched_steps)})", len(fetched_steps) == 4, failures)

    print("\n" + "=" * 64)
    print("STORED TASK:")
    print(json.dumps(fetched_task, indent=2))

    print("\nSTORED STEPS:")
    print(json.dumps(fetched_steps, indent=2))

    print("\nSEARCH RESULTS FOR 'login':")
    print(json.dumps(search_results, indent=2))

    recent_tasks = await store.get_recent_tasks()
    print("\nRECENT TASKS:")
    print(json.dumps(recent_tasks, indent=2))

    await store.close()

    print("\n" + "=" * 64)
    if not failures:
        print("Memory store smoke test PASSED")
        return 0

    print(f"Memory store smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
