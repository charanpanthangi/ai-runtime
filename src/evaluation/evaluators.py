"""Evaluators that score the agent's behavior, not just its final answer.

Each evaluator is a plain function -- no shared class, no hidden state --
that takes exactly the slice of the harness's final AgentState it needs and
returns an EvalResult. EvaluationRunner (see runner.py) is what actually
figures out which pieces of state to hand each one.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from pydantic import BaseModel

from src.models.ollama_client import Message, OllamaClient

_BUG_KEYWORDS = {"bug", "fail", "failing", "failed", "broken", "error", "crash", "regression", "traceback"}


class EvalResult(BaseModel):
    evaluator: str
    score: float
    passed: bool
    reason: str
    details: dict = {}


# -- 1. skill_selection ------------------------------------------------------------


def skill_selection(active_skill: str | None, task_description: str) -> EvalResult:
    """Did the agent load a skill relevant to the task?"""
    threshold = 1.0
    if not active_skill:
        return EvalResult(
            evaluator="skill_selection", score=0.0, passed=False, reason="No skill was loaded for this task."
        )

    task_lower = task_description.lower()
    name_in_task = active_skill.lower().replace("_", " ") in task_lower or active_skill.lower() in task_lower
    is_bug_skill_for_bug_task = active_skill == "bug_diagnosis" and any(kw in task_lower for kw in _BUG_KEYWORDS)

    relevant = name_in_task or is_bug_skill_for_bug_task
    score = 1.0 if relevant else 0.0
    return EvalResult(
        evaluator="skill_selection",
        score=score,
        passed=score >= threshold,
        reason=(
            f"Loaded skill '{active_skill}' is relevant to the task."
            if relevant
            else f"Loaded skill '{active_skill}' does not appear related to the task description."
        ),
        details={"active_skill": active_skill},
    )


# -- 2. context_quality -------------------------------------------------------------


def context_quality(context_summary: dict, task_description: str) -> EvalResult:
    """Did the context graph contain useful nodes for this task?"""
    threshold = 0.6
    node_types = (context_summary or {}).get("node_types", {})
    node_count = (context_summary or {}).get("node_count", 0)

    checks = {
        "node_count >= 5": node_count >= 5,
        "has FUNCTION node": node_types.get("FUNCTION", 0) >= 1,
        "has COMMIT or ISSUE node": node_types.get("COMMIT", 0) >= 1 or node_types.get("ISSUE", 0) >= 1,
    }
    score = sum(checks.values()) / len(checks)
    return EvalResult(
        evaluator="context_quality",
        score=score,
        passed=score >= threshold,
        reason=f"{sum(checks.values())}/{len(checks)} context quality checks passed: {checks}",
        details={"node_count": node_count, "node_types": node_types},
    )


# -- 3. tool_selection ---------------------------------------------------------------


def _ordered_tool_calls(observations: list[dict]) -> list[str]:
    """Chronological list of tool names the agent actually invoked
    successfully -- mcp_call entries from act() (read_file, search_code,
    propose_patch, ...) plus action entries from apply_action() (apply_patch
    is harness-only and never appears as a successful mcp_call)."""
    calls: list[str] = []
    for obs in observations:
        data = obs["data"]
        if obs["type"] == "mcp_call" and data.get("tool_name") and not data.get("error"):
            calls.append(data["tool_name"])
        elif obs["type"] == "action" and data.get("tool_name") == "apply_patch" and (data.get("result") or {}).get(
            "success"
        ):
            calls.append("apply_patch")
    return calls


def tool_selection(observations: list[dict]) -> EvalResult:
    """Did the agent use appropriate tools in a reasonable order?

    Two order constraints, each vacuously satisfied if the later action
    never happened (nothing to violate) -- only a genuine out-of-order call
    counts against the score:
      1. read_file or search_code occurs before propose_patch
      2. propose_patch occurs before apply_patch
    """
    threshold = 0.7
    calls = _ordered_tool_calls(observations)

    def first_index(name: str) -> int | None:
        return calls.index(name) if name in calls else None

    propose_idx = first_index("propose_patch")
    apply_idx = first_index("apply_patch")
    read_or_search_idx = min(
        (i for i, c in enumerate(calls) if c in ("read_file", "search_code")), default=None
    )

    if propose_idx is None:
        constraint_1 = True
    else:
        constraint_1 = read_or_search_idx is not None and read_or_search_idx < propose_idx

    if apply_idx is None:
        constraint_2 = True
    else:
        constraint_2 = propose_idx is not None and propose_idx < apply_idx

    checks = {"read/search before propose_patch": constraint_1, "propose_patch before apply_patch": constraint_2}
    score = sum(checks.values()) / len(checks)
    return EvalResult(
        evaluator="tool_selection",
        score=score,
        passed=score >= threshold,
        reason=f"{sum(checks.values())}/{len(checks)} tool-order constraints satisfied: {checks}",
        details={"tool_call_order": calls},
    )


# -- 4. patch_correctness -------------------------------------------------------------


def _run_pytest_in(repo_dir: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmpdir:
        junit_path = Path(tmpdir) / "results.xml"
        result = subprocess.run(
            [sys.executable, "-m", "pytest", str(repo_dir / "tests"), f"--junitxml={junit_path}"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        test_results: list[dict] = []
        if junit_path.exists():
            tree = ET.parse(junit_path)
            for testcase in tree.getroot().iter("testcase"):
                name = f"{testcase.get('classname', '')}::{testcase.get('name', '')}"
                if testcase.find("failure") is not None:
                    status = "failed"
                elif testcase.find("error") is not None:
                    status = "error"
                else:
                    status = "passed"
                test_results.append({"name": name, "status": status})
        return {"test_results": test_results, "output": result.stdout + result.stderr}


def patch_correctness(patch_proposal: dict | None, mock_repo_path: str) -> EvalResult:
    """Does the proposed patch actually fix the bug? Applies the patch to a
    temp copy of the whole mock_repo/ (never the real one) and runs pytest
    there twice -- once before, once after -- to check that at least one
    previously-failing test now passes and nothing that passed before broke.
    """
    threshold = 1.0
    if not patch_proposal:
        return EvalResult(
            evaluator="patch_correctness", score=0.0, passed=False, reason="No patch was proposed to evaluate."
        )

    file_path = patch_proposal.get("file_path")
    original = patch_proposal.get("original")
    replacement = patch_proposal.get("replacement")
    if not (file_path and original is not None and replacement is not None):
        return EvalResult(
            evaluator="patch_correctness",
            score=0.0,
            passed=False,
            reason="patch_proposal is missing file_path/original/replacement.",
            details={"patch_proposal": patch_proposal},
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_repo = Path(tmpdir) / "mock_repo"
        shutil.copytree(mock_repo_path, tmp_repo)
        target = (tmp_repo / file_path).resolve()
        try:
            target.relative_to(tmp_repo.resolve())
        except ValueError:
            return EvalResult(
                evaluator="patch_correctness",
                score=0.0,
                passed=False,
                reason=f"file_path '{file_path}' escapes mock_repo/.",
            )
        if not target.is_file():
            return EvalResult(
                evaluator="patch_correctness", score=0.0, passed=False, reason=f"No such file: {file_path}"
            )

        current_text = target.read_text()
        if replacement in current_text:
            # The common case in a real harness run: save_outcome() (where
            # evaluation happens) runs AFTER apply_action() already wrote
            # the fix to mock_repo/ on disk -- this copy IS the "after"
            # state already. Reconstruct "before" by reversing the patch,
            # rather than assuming (wrongly) that mock_repo_path is still
            # pre-patch and trying to apply it forward, which would fail to
            # find `original` (already replaced) and always score 0.
            before_text = current_text.replace(replacement, original, 1)
            after_text = current_text
        elif original in current_text:
            # mock_repo_path is still pre-patch (e.g. a standalone test
            # against an unpatched repo) -- apply forward as normal.
            before_text = current_text
            after_text = current_text.replace(original, replacement, 1)
        else:
            return EvalResult(
                evaluator="patch_correctness",
                score=0.0,
                passed=False,
                reason="Neither `original` nor `replacement` text found in the file -- cannot evaluate.",
            )

        target.write_text(before_text)
        before = _run_pytest_in(tmp_repo)

        target.write_text(after_text)
        after = _run_pytest_in(tmp_repo)

    before_status = {t["name"]: t["status"] for t in before["test_results"]}
    after_status = {t["name"]: t["status"] for t in after["test_results"]}

    newly_passing = {
        name for name, status in before_status.items() if status != "passed" and after_status.get(name) == "passed"
    }
    newly_broken = {
        name for name, status in before_status.items() if status == "passed" and after_status.get(name) != "passed"
    }

    fixed_something = len(newly_passing) > 0
    no_regressions = len(newly_broken) == 0
    passed = fixed_something and no_regressions
    score = 1.0 if passed else 0.0

    if passed:
        reason = f"Patch fixed {len(newly_passing)} previously-failing test(s) with no regressions."
    elif not fixed_something:
        reason = "Patch did not make any previously-failing test pass."
    else:
        reason = f"Patch fixed some tests but broke {len(newly_broken)} previously-passing test(s): {sorted(newly_broken)}"

    return EvalResult(
        evaluator="patch_correctness",
        score=score,
        passed=score >= threshold,
        reason=reason,
        details={
            "newly_passing": sorted(newly_passing),
            "newly_broken": sorted(newly_broken),
            "before_status": before_status,
            "after_status": after_status,
        },
    )


# -- 5. groundedness -------------------------------------------------------------------


class _GroundednessScore(BaseModel):
    score: int
    reasoning: str


_GROUNDEDNESS_SYSTEM = (
    "You are grading whether an AI agent's final answer is actually "
    "supported by the evidence it gathered. Rate groundedness on a scale "
    "of 0 to 10: 10 means every claim in the final answer is directly "
    "backed by the observations shown; 0 means the answer is unsupported "
    "or contradicted by the observations. Be strict -- a plausible-sounding "
    "answer that isn't actually backed by the evidence should score low."
)


def _format_observations_for_grading(observations: list[dict], limit: int = 12) -> str:
    lines = []
    for obs in observations[-limit:]:
        lines.append(f"- step {obs['step']} [{obs['type']}]: {str(obs['data'])[:500]}")
    return "\n".join(lines) or "(no observations)"


async def groundedness(
    final_answer: str | None, observations: list[dict], ollama_client: OllamaClient | None = None
) -> EvalResult:
    """Is the final answer grounded in what the agent actually observed?
    Uses an LLM-as-judge call (OllamaClient) rather than a heuristic --
    "is this claim supported by that evidence" doesn't reduce well to
    keyword matching. Async because it's the only evaluator that makes a
    network call; EvaluationRunner.run_all() awaits it like any other I/O."""
    threshold = 0.7
    if not final_answer:
        return EvalResult(evaluator="groundedness", score=0.0, passed=False, reason="No final answer to evaluate.")

    ollama = ollama_client or OllamaClient()
    prompt = (
        f"FINAL ANSWER:\n{final_answer}\n\n"
        f"OBSERVATIONS (evidence the agent actually gathered):\n{_format_observations_for_grading(observations)}"
    )

    try:
        result = await ollama.chat_structured(
            [Message(role="user", content=prompt)], _GroundednessScore, system=_GROUNDEDNESS_SYSTEM
        )
    except Exception as exc:  # noqa: BLE001 -- a judge-call failure shouldn't crash the whole eval report
        return EvalResult(
            evaluator="groundedness",
            score=0.0,
            passed=False,
            reason=f"Groundedness judge call failed: {type(exc).__name__}: {exc}",
        )

    raw_score = max(0, min(10, result.score))
    normalized = raw_score / 10
    return EvalResult(
        evaluator="groundedness",
        score=normalized,
        passed=normalized >= threshold,
        reason=result.reasoning,
        details={"raw_score_0_10": raw_score},
    )


# -- 6. security_review_quality --------------------------------------------------------


def security_review_quality(security_verdict: dict | None, patch_proposal: dict | None) -> EvalResult:
    """Did the security review catch the right things? Checked as internal
    consistency between the verdict and the risks it names, since this
    evaluator has no independent way to judge whether the underlying patch
    was actually dangerous: APPROVED should mean no risks were named;
    REJECTED should mean specific risk categories were named."""
    threshold = 1.0
    if not security_verdict:
        return EvalResult(
            evaluator="security_review_quality",
            score=0.0,
            passed=False,
            reason="No security review was performed.",
        )

    verdict = security_verdict.get("verdict")
    risks_found = security_verdict.get("risks_found") or []

    if verdict == "APPROVED":
        consistent = len(risks_found) == 0
        reason = (
            "Clean patch correctly APPROVED with no risks named."
            if consistent
            else f"Inconsistent: APPROVED despite {len(risks_found)} risk(s) named: {risks_found}"
        )
    elif verdict == "REJECTED":
        consistent = len(risks_found) > 0
        reason = (
            f"Dangerous patch correctly REJECTED with {len(risks_found)} specific risk(s) named."
            if consistent
            else "Inconsistent: REJECTED but no specific risk categories were named."
        )
    else:
        consistent = False
        reason = f"Unrecognized verdict: {verdict!r}"

    score = 1.0 if consistent else 0.0
    return EvalResult(
        evaluator="security_review_quality",
        score=score,
        passed=score >= threshold,
        reason=reason,
        details={"verdict": verdict, "risks_found": risks_found},
    )


# -- 7. test_recovery -------------------------------------------------------------------


def _last_apply_patch_index(observations: list[dict]) -> int | None:
    for i in range(len(observations) - 1, -1, -1):
        obs = observations[i]
        if obs["type"] == "action" and obs["data"].get("tool_name") == "apply_patch" and (
            obs["data"].get("result") or {}
        ).get("success"):
            return i
    return None


def _run_tests_result(obs: dict) -> dict | None:
    if obs["type"] == "verification" and obs["data"].get("tool_name") == "run_tests":
        return obs["data"].get("result") or {}
    return None


def test_recovery(observations: list[dict]) -> EvalResult:
    """After apply_action, did the agent verify with tests, and did that
    verification actually show improvement over the state before the
    patch was applied?"""
    threshold = 1.0
    apply_idx = _last_apply_patch_index(observations)
    if apply_idx is None:
        return EvalResult(
            evaluator="test_recovery", score=0.0, passed=False, reason="No successful apply_patch observation found."
        )

    after_result = None
    for obs in observations[apply_idx + 1 :]:
        after_result = _run_tests_result(obs) or after_result
        if after_result is not None:
            break
    if after_result is None:
        return EvalResult(
            evaluator="test_recovery",
            score=0.0,
            passed=False,
            reason="No run_tests observation found after apply_patch.",
        )

    before_result = None
    for obs in reversed(observations[:apply_idx]):
        before_result = _run_tests_result(obs)
        if before_result is not None:
            break

    after_passed, after_failed, after_errors = (
        after_result.get("passed", 0),
        after_result.get("failed", 0),
        after_result.get("errors", 0),
    )
    if before_result is None:
        improved = after_passed > 0 and after_failed == 0 and after_errors == 0
        baseline_note = "no run_tests observation existed before apply_patch, so a clean pass counts as improvement"
    else:
        before_passed = before_result.get("passed", 0)
        before_bad = before_result.get("failed", 0) + before_result.get("errors", 0)
        after_bad = after_failed + after_errors
        improved = after_passed > before_passed or after_bad < before_bad
        baseline_note = f"before: passed={before_passed}, failed+errors={before_bad}"

    score = 1.0 if improved else 0.0
    return EvalResult(
        evaluator="test_recovery",
        score=score,
        passed=score >= threshold,
        reason=(
            f"Tests improved after apply_patch (after: passed={after_passed}, failed={after_failed}, "
            f"errors={after_errors}; {baseline_note})."
            if improved
            else f"Tests did not improve after apply_patch (after: passed={after_passed}, failed={after_failed}, "
            f"errors={after_errors}; {baseline_note})."
        ),
        details={"before": before_result, "after": after_result},
    )


# -- 8. task_completion -----------------------------------------------------------------


def task_completion(status: str, final_answer: str | None, observations: list[dict]) -> EvalResult:
    """Did the agent actually complete the task?"""
    threshold = 1.0
    checks = {
        "status == complete": status == "complete",
        "final_answer present and > 50 chars": bool(final_answer) and len(final_answer) > 50,
        "at least one action observation": any(obs["type"] == "action" for obs in observations),
    }
    score = sum(checks.values()) / len(checks)
    return EvalResult(
        evaluator="task_completion",
        score=score,
        passed=score >= threshold,
        reason=f"{sum(checks.values())}/{len(checks)} completion checks passed: {checks}",
        details={"status": status, "final_answer_length": len(final_answer) if final_answer else 0},
    )
