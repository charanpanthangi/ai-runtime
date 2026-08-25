"""The Supervisor Agent: routes an incoming task to the specialist agent
that should handle it -- the Engineering Agent (the main harness, Layer 10)
or the Security Agent (Layer 12) -- or flags it as unknown.

Deliberately lightweight compared to SecurityAgent's two-node analyze/decide
split: classification into one of three labels is a much simpler ask than
multi-criteria security review, and testing showed a single chat_structured
call handles it reliably. Still a genuine (if small) LangGraph agent with
its own system prompt and its own OllamaClient instance, not a bare function.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.models.ollama_client import Message, OllamaClient
from src.models.schemas import RoutingDecision

_SYSTEM_PROMPT = (
    "You are a supervisor agent that routes an incoming task to the "
    "specialist agent that should handle it. Classify the task as exactly "
    "one of:\n"
    '- "engineering": a bug fix, code change, diagnosis, failing test, or '
    "any request to modify or repair code.\n"
    '- "security": a security audit, vulnerability review, or '
    "authentication/authorization review request in its own right -- NOT "
    "a routine bug fix that merely happens to touch auth code.\n"
    '- "unknown": anything that is neither of the above (small talk, '
    "unrelated questions, requests with no engineering or security content).\n\n"
    "`task` in your response must be the original task text, verbatim. "
    "`reason` should be one short sentence explaining the classification."
)


class SupervisorState(TypedDict):
    task: str
    decision: dict | None


class SupervisorAgent:
    def __init__(self, ollama_client: OllamaClient | None = None) -> None:
        self.ollama = ollama_client or OllamaClient()
        self._graph: CompiledStateGraph = self._build_graph()

    def _build_graph(self) -> CompiledStateGraph:
        graph = StateGraph(SupervisorState)
        graph.add_node("classify", self._classify)
        graph.add_edge(START, "classify")
        graph.add_edge("classify", END)
        return graph.compile()

    async def _classify(self, state: SupervisorState) -> dict:
        decision = await self.ollama.chat_structured(
            [Message(role="user", content=f"TASK: {state['task']}")],
            RoutingDecision,
            system=_SYSTEM_PROMPT,
        )
        return {"decision": decision.model_dump()}

    async def route(self, task: str) -> RoutingDecision:
        result = await self._graph.ainvoke({"task": task, "decision": None})
        return RoutingDecision.model_validate(result["decision"])
