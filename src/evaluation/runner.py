"""Runs every evaluator against a harness's final AgentState and rolls the
results up into one EvaluationReport.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from src.evaluation.evaluators import (
    EvalResult,
    context_quality,
    groundedness,
    patch_correctness,
    security_review_quality,
    skill_selection,
    task_completion,
    test_recovery,
    tool_selection,
)
from src.mcp_servers._repo_utils import MOCK_REPO
from src.models.ollama_client import OllamaClient


class EvaluationReport(BaseModel):
    task_id: str
    task_description: str
    evaluations: list[EvalResult]
    overall_score: float
    passed_count: int
    failed_count: int
    passed: bool


def _last_propose_patch_input(observations: list[dict]) -> dict | None:
    """The propose_patch call (file_path/original/replacement/reason) that
    actually produced the applied fix, if any -- mirrors nodes.py's own
    _last_propose_patch_call(). state["patch_proposal"] itself can't be used
    for this: human_approval() unconditionally clears it back to None on
    resume (see nodes.py), so by the time save_outcome() runs -- where
    evaluation happens -- it's always None regardless of whether a patch
    was proposed and applied earlier in the run."""
    for obs in reversed(observations):
        data = obs["data"]
        if (
            obs["type"] == "mcp_call"
            and data.get("tool_name") == "propose_patch"
            and (data.get("result") or {}).get("valid")
        ):
            return data.get("input")
    return None


class EvaluationRunner:
    def __init__(self, ollama_client: OllamaClient | None = None, mock_repo_path: str | Path | None = None) -> None:
        self._ollama = ollama_client or OllamaClient()
        self._mock_repo_path = str(mock_repo_path or MOCK_REPO)

    async def run_all(self, state: dict) -> EvaluationReport:
        observations = state.get("observations", [])
        patch_input = _last_propose_patch_input(observations)

        evaluations: list[EvalResult] = [
            skill_selection(state.get("active_skill"), state["task_description"]),
            context_quality(state.get("context_summary", {}), state["task_description"]),
            tool_selection(observations),
            patch_correctness(patch_input, self._mock_repo_path),
            await groundedness(state.get("final_answer"), observations, self._ollama),
            security_review_quality(state.get("security_verdict"), patch_input),
            test_recovery(observations),
            task_completion(state.get("status", ""), state.get("final_answer"), observations),
        ]

        passed_count = sum(1 for e in evaluations if e.passed)
        failed_count = len(evaluations) - passed_count

        return EvaluationReport(
            task_id=state["task_id"],
            task_description=state["task_description"],
            evaluations=evaluations,
            overall_score=sum(e.score for e in evaluations) / len(evaluations),
            passed_count=passed_count,
            failed_count=failed_count,
            passed=failed_count == 0,
        )
