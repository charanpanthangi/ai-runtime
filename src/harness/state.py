"""Shared state schema threaded through every node in the LangGraph harness."""

from __future__ import annotations

from typing import TypedDict


class AgentState(TypedDict):
    task_id: str
    task_description: str
    messages: list[dict]
    context_text: str
    context_summary: dict
    active_skill: str | None
    skill_text: str | None
    plan: list[str]
    current_step_index: int
    observations: list[dict]
    patch_proposal: dict | None
    security_verdict: dict | None
    approval_status: str | None
    final_answer: str | None
    error: str | None
    step_count: int
    status: str
    screenshot_path: str | None
    evaluation_report: dict | None
