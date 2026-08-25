"""Layer 13 smoke test: the SupervisorAgent's routing classification.

Run with: uv run python scripts/smoke_supervisor.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents.supervisor_agent import SupervisorAgent

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


async def main() -> int:
    agent = SupervisorAgent()

    print("--- routing an engineering task ---")
    task1 = "Login started failing after yesterday's change. Find the cause and fix it."
    decision1 = await agent.route(task1)
    print(f"  agent: {decision1.agent}")
    print(f"  reason: {decision1.reason}")
    check("routed to 'engineering'", decision1.agent == "engineering")
    check("task echoed back unchanged", decision1.task == task1)

    print("\n--- routing a security task ---")
    task2 = "Review this patch for security vulnerabilities before we merge it."
    decision2 = await agent.route(task2)
    print(f"  agent: {decision2.agent}")
    print(f"  reason: {decision2.reason}")
    check("routed to 'security'", decision2.agent == "security")

    print("\n--- routing an unrelated task ---")
    task3 = "What is the weather today"
    decision3 = await agent.route(task3)
    print(f"  agent: {decision3.agent}")
    print(f"  reason: {decision3.reason}")
    check(
        f"routed to 'unknown' or 'engineering' (got {decision3.agent!r}) -- model may reasonably generalize",
        decision3.agent in ("unknown", "engineering"),
    )

    print("\n" + "=" * 64)
    if not failures:
        print("Supervisor smoke test PASSED")
        return 0

    print(f"Supervisor smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
