"""Pydantic schemas for structured LLM output across the harness."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class BugAnalysis(BaseModel):
    summary: str
    suspected_files: list[str]
    suspected_functions: list[str]
    reasoning: str
    next_action: Literal["inspect_code", "run_tests", "request_context", "escalate"]


class PatchProposal(BaseModel):
    file_path: str
    original_code: str
    replacement_code: str
    explanation: str
    confidence: Literal["high", "medium", "low"]


class SecurityVerdict(BaseModel):
    verdict: Literal["APPROVED", "REJECTED"]
    risks_found: list[str]
    reasoning: str


class VerificationResult(BaseModel):
    tests_passed: bool
    passed_count: int
    failed_count: int
    summary: str
    recommendation: Literal["complete", "retry", "escalate"]


class RoutingDecision(BaseModel):
    agent: Literal["engineering", "security", "unknown"]
    reason: str
    task: str


class AgentReasoning(BaseModel):
    observation: str
    plan: list[str]
    next_step: str
    requires_tool: bool
    tool_name: str | None
    tool_input: dict | None
    requires_approval: bool
    confidence: Literal["high", "medium", "low"]
