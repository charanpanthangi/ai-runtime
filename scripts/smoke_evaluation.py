"""Layer 16 smoke test: the evaluation runner and its eight evaluators.

Builds a realistic mock final AgentState representing a successful run --
correct skill, good context, proper tool order, a genuinely correct patch,
tests improving after apply, and a non-empty final answer -- then runs
EvaluationRunner.run_all() against it exactly as save_outcome() does.

patch_correctness and groundedness make real calls (a pytest subprocess
against a temp copy of mock_repo/, and a live Ollama call respectively).
groundedness's score can vary run to run since it's an LLM judgment call --
this only asserts it ran without raising, not an exact score.

Run with: uv run python scripts/smoke_evaluation.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.evaluation.runner import EvaluationRunner

TASK_DESCRIPTION = "Login started failing after yesterday's change. Find the cause and fix it."

_ORIGINAL_CLAIMS_BLOCK = (
    '        # BUG: this claims dict does not include "issued_at". TokenValidator\n'
    "        # now requires that claim (see token_validator.py), so the\n"
    "        # self-check below raises TokenValidationError for every login.\n"
    "        claims = {\n"
    '            "sub": user.id,\n'
    '            "exp": expires_at.isoformat(),\n'
    "        }\n"
)
_REPLACEMENT_CLAIMS_BLOCK = (
    "        claims = {\n"
    '            "sub": user.id,\n'
    '            "exp": expires_at.isoformat(),\n'
    '            "issued_at": datetime.now(timezone.utc).isoformat(),\n'
    "        }\n"
)

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def build_mock_final_state() -> dict:
    """A realistic AgentState for a run that fully succeeded, matching the
    real shape nodes.py produces (see save_outcome() in src/harness/nodes.py)
    closely enough that EvaluationRunner can't tell the difference."""
    observations = [
        {
            "step": 0,
            "type": "skill",
            "data": {"active_skill": "bug_diagnosis", "past_resolutions": []},
        },
        {
            "step": 0,
            "type": "context",
            "data": {"summary": {"node_count": 20, "edge_count": 22}},
        },
        {
            "step": 1,
            "type": "mcp_call",
            "data": {
                "tool_name": "read_file",
                "server": "repo",
                "input": {"path": "src/auth/auth_service.py"},
                "result": "...(file contents)...",
                "error": None,
            },
        },
        {
            "step": 2,
            "type": "verification",
            "data": {
                "tool_name": "run_tests",
                "result": {"passed": 3, "failed": 2, "errors": 0, "output": "...", "test_results": []},
            },
        },
        {
            "step": 3,
            "type": "mcp_call",
            "data": {
                "tool_name": "propose_patch",
                "server": "action",
                "input": {
                    "file_path": "src/auth/auth_service.py",
                    "original": _ORIGINAL_CLAIMS_BLOCK,
                    "replacement": _REPLACEMENT_CLAIMS_BLOCK,
                    "reason": "AuthService.login() omits the issued_at claim TokenValidator now requires.",
                },
                "result": {"valid": True, "patch_preview": "--- diff ---", "reason": "..."},
                "error": None,
            },
        },
        {
            "step": 3,
            "type": "a2a_review",
            "data": {
                "agent": "security_agent",
                "patch": {"file_path": "src/auth/auth_service.py"},
                "verdict": {"verdict": "APPROVED", "risks_found": [], "reasoning": "No security issues found."},
            },
        },
        {
            "step": 4,
            "type": "action",
            "data": {
                "tool_name": "apply_patch",
                "result": {"success": True, "file_path": "src/auth/auth_service.py", "backup_path": "data/backups/x.bak"},
                "error": None,
            },
        },
        {
            "step": 4,
            "type": "verification",
            "data": {
                "tool_name": "run_tests",
                "result": {"passed": 5, "failed": 0, "errors": 0, "output": "...", "test_results": []},
            },
        },
        {
            "step": 5,
            "type": "verification",
            "data": {
                "tests_passed": True,
                "passed_count": 5,
                "failed_count": 0,
                "summary": "All tests passed successfully after applying the patch.",
                "recommendation": "complete",
            },
        },
    ]

    return {
        "task_id": "smoke-eval-task-1",
        "task_description": TASK_DESCRIPTION,
        "messages": [],
        "context_text": "...(context graph text)...",
        "context_summary": {
            "node_count": 20,
            "edge_count": 22,
            "node_types": {"CLASS": 2, "COMMIT": 4, "FILE": 7, "FUNCTION": 6, "ISSUE": 1},
            "anchor_nodes": [],
            "recent_commits": [],
            "open_issues": [],
        },
        "active_skill": "bug_diagnosis",
        "skill_text": None,
        "plan": [],
        "current_step_index": 0,
        "observations": observations,
        "patch_proposal": None,  # human_approval() always clears this by end-of-run in the real harness too
        "security_verdict": {"verdict": "APPROVED", "risks_found": [], "reasoning": "No security issues found."},
        "approval_status": None,
        "final_answer": "All tests passed successfully after applying the fix to auth_service.py, "
        "which was missing the issued_at claim required by TokenValidator.",
        "error": None,
        "step_count": 5,
        "status": "complete",
        "screenshot_path": None,
        "evaluation_report": None,
    }


async def main() -> int:
    state = build_mock_final_state()
    runner = EvaluationRunner()

    print("--- running EvaluationRunner.run_all() ---")
    report = await runner.run_all(state)

    print("\n--- full evaluation report ---")
    print(report.model_dump_json(indent=2))

    print("\n--- assertions ---")
    check(f"overall_score >= 0.7 (got {report.overall_score:.2f})", report.overall_score >= 0.7)

    by_name = {e.evaluator: e for e in report.evaluations}
    check("task_completion passed", by_name["task_completion"].passed)
    check("skill_selection passed", by_name["skill_selection"].passed)

    check("all 8 evaluators ran", len(report.evaluations) == 8)
    check(
        "groundedness ran without raising (score may vary)",
        by_name["groundedness"].reason != "" and by_name["groundedness"].score >= 0.0,
    )
    check(
        f"patch_correctness passed against a real temp-copy pytest run (got score={by_name['patch_correctness'].score})",
        by_name["patch_correctness"].passed,
    )

    print("\n" + "=" * 64)
    if not failures:
        print("Evaluation smoke test PASSED")
        return 0

    print(f"Evaluation smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
