"""The Security Agent: a standalone second LangGraph agent, reachable only
via A2A (see a2a_client.py), that independently reviews a proposed patch for
security risk before it can be approved and applied.

This is a genuine second agent, not a function dressed up as a class: it has
its own system prompt, its own two-node reasoning loop, and its own
OllamaClient instance, entirely separate from the main engineering agent's.

The analyze-then-decide split mirrors the harness's reason() node (see
src/harness/nodes.py): asking a 7B local model to reason freely about
several distinct checks AND commit to a structured verdict in one call was
unreliable in testing there, so this agent does the same two-call split --
free-text analysis first, then a second call that only has to transcribe
that analysis into the SecurityVerdict schema.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.models.ollama_client import Message, OllamaClient
from src.models.schemas import SecurityVerdict
from src.observability.tracer import a2a_attributes, start_span

_SYSTEM_PROMPT = (
    "You are a security reviewer agent, independent from whoever wrote this "
    "patch. Your only job is to assess security risk in a proposed code "
    "change before it is applied to a real repository. You are skeptical "
    "by default -- approve only when you are confident there is no issue.\n\n"
    "Check specifically for:\n"
    "1. Injection risk: does the replacement build a SQL query, shell "
    "command, template, or deserialization call using unsanitized or "
    "unparameterized input?\n"
    "2. Hardcoded secrets: does the replacement introduce a literal API "
    "key, password, token, or credential?\n"
    "3. Auth bypass: does the replacement weaken, remove, or short-circuit "
    "an existing authentication/authorization check -- e.g. an "
    "always-true condition, a deleted validation, a check that now "
    "silently passes?\n"
    "4. Scope: is the change minimal and limited to what the stated reason "
    "requires, or does it alter unrelated logic?\n\n"
    "Do not give a verdict yet -- just describe, plainly, what you observe "
    "for each of the four checks."
)

_DECIDE_SYSTEM_PROMPT = (
    "Convert the security analysis below into a verdict. APPROVED only if "
    "none of the four checks (injection, hardcoded secrets, auth bypass, "
    "scope) found a real issue. If ANY check found a genuine problem, "
    "REJECTED. List every concrete risk the analysis identified in "
    "risks_found (an empty list if there are none). `reasoning` should be "
    "one or two sentences summarizing the verdict."
)


class SecurityAgentState(TypedDict):
    patch: dict
    analysis: str | None
    verdict: dict | None


def _format_patch(patch: dict) -> str:
    return (
        f"FILE: {patch.get('file_path')}\n\n"
        f"ORIGINAL CODE:\n{patch.get('original_code')}\n\n"
        f"REPLACEMENT CODE:\n{patch.get('replacement_code')}\n\n"
        f"STATED REASON: {patch.get('reason')}"
    )


class SecurityAgent:
    """A standalone LangGraph agent. review() is its only public entry
    point; analyze/decide are internal graph nodes, not meant to be called
    directly."""

    def __init__(self, ollama_client: OllamaClient | None = None) -> None:
        self.ollama = ollama_client or OllamaClient()
        self._graph: CompiledStateGraph = self._build_graph()

    def _build_graph(self) -> CompiledStateGraph:
        graph = StateGraph(SecurityAgentState)
        graph.add_node("analyze", self._analyze)
        graph.add_node("decide", self._decide)
        graph.add_edge(START, "analyze")
        graph.add_edge("analyze", "decide")
        graph.add_edge("decide", END)
        return graph.compile()

    async def _analyze(self, state: SecurityAgentState) -> dict:
        response = await self.ollama.chat(
            [Message(role="user", content=_format_patch(state["patch"]))],
            system=_SYSTEM_PROMPT,
        )
        return {"analysis": response.content}

    async def _decide(self, state: SecurityAgentState) -> dict:
        verdict = await self.ollama.chat_structured(
            [Message(role="user", content=f"SECURITY ANALYSIS:\n{state['analysis']}")],
            SecurityVerdict,
            system=_DECIDE_SYSTEM_PROMPT,
        )
        return {"verdict": verdict.model_dump()}

    async def review(self, patch: dict) -> SecurityVerdict:
        """patch: {file_path, original_code, replacement_code, reason}"""
        with start_span("a2a.security_review", a2a_attributes("security_agent")) as span:
            result = await self._graph.ainvoke({"patch": patch, "analysis": None, "verdict": None})
            verdict = SecurityVerdict.model_validate(result["verdict"])
            span.set_attribute("a2a.verdict", verdict.verdict)
            return verdict
