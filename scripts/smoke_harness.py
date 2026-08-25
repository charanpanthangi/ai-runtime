"""Layer 10 smoke test: run the full agent harness end-to-end against the
live Ollama model, auto-approving the patch when the graph pauses at the
human_approval interrupt.

Run with: uv run python scripts/smoke_harness.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents.a2a_client import A2AClient
from src.harness.graph import build_graph
from src.harness.mcp_client import MCPToolClient
from src.harness.runner import build_initial_state, run_until_done
from src.memory.memory_store import MemoryStore
from src.models.ollama_client import OllamaClient
from src.skills.skill_loader import SkillLoader

TASK_DESCRIPTION = "Login started failing after yesterday's change. Find the cause and fix it."

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def _auto_approve(patch_proposal: dict | None) -> str:
    print("Auto-approving for smoke test...")
    return "approved"


def _print_pending(patch_proposal: dict | None) -> None:
    print("\n--- human approval requested ---")
    print(json.dumps(patch_proposal, indent=2))


def print_observation_trace(observations: list[dict]) -> None:
    print("\n--- observation trace ---")
    for obs in observations:
        payload = json.dumps(obs["data"], default=str)
        if len(payload) > 300:
            payload = payload[:300] + "..."
        print(f"  step {obs['step']:>2} [{obs['type']:<10}] {payload}")


def snapshot_mock_repo_src() -> dict[Path, str]:
    src_root = ROOT / "mock_repo" / "src"
    return {p: p.read_text() for p in src_root.rglob("*.py")}


def restore_mock_repo_src(snapshot: dict[Path, str]) -> None:
    """A successful run applies a real patch to mock_repo/. Restore it
    afterward so mock_repo's intentional bug stays intact for other layers'
    smoke tests, regardless of whether this run passed, failed, or errored."""
    restored = []
    for path, original in snapshot.items():
        if path.read_text() != original:
            path.write_text(original)
            restored.append(path.relative_to(ROOT).as_posix())
    if restored:
        print(f"\nRestored {len(restored)} file(s) modified during this run: {restored}")


async def main() -> int:
    memory = MemoryStore()
    await memory.init(str(ROOT / "data" / "memory.db"))
    ollama = OllamaClient()
    mcp_client = MCPToolClient()
    skill_loader = SkillLoader()
    a2a_client = A2AClient()

    task_id = await memory.create_task(TASK_DESCRIPTION)
    print(f"Created task {task_id}: {TASK_DESCRIPTION!r}")

    graph = build_graph()
    config = {
        "configurable": {
            "thread_id": task_id,
            "memory_store": memory,
            "ollama_client": ollama,
            "mcp_client": mcp_client,
            "skill_loader": skill_loader,
            "a2a_client": a2a_client,
        },
        "recursion_limit": 100,
    }

    snapshot = snapshot_mock_repo_src()
    try:
        result = await run_until_done(
            graph, config, build_initial_state(task_id, TASK_DESCRIPTION), _auto_approve, on_pending=_print_pending
        )
    finally:
        restore_mock_repo_src(snapshot)

    ever_had_patch_proposal = any(
        o["type"] == "mcp_call" and o["data"].get("tool_name") == "propose_patch" and (o["data"].get("result") or {}).get("valid")
        for o in result.get("observations", [])
    )

    print_observation_trace(result.get("observations", []))

    print("\n" + "=" * 64)
    print(f"final_answer: {result.get('final_answer')!r}")
    print(f"status: {result.get('status')!r}")

    print("\n--- assertions ---")
    check("final_answer is not None", result.get("final_answer") is not None)
    check(f"status == 'complete' (got {result.get('status')!r})", result.get("status") == "complete")
    check("patch_proposal was set at some point", ever_had_patch_proposal)
    check("at least one MCP tool was called (observations non-empty)", len(result.get("observations", [])) > 0)

    print("\n" + "=" * 64)
    if not failures:
        print("Harness smoke test PASSED")
        return 0

    print(f"Harness smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
