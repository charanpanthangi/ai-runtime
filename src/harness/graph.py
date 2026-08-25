"""LangGraph wiring for the agent harness.

START -> understand_task -> build_context -> reason -> act
  -> [patch_proposal is not None] -> human_approval -> apply_action
  -> [else]                       -> reflect
  -> apply_action
       -> [config.browser_verification is True] -> verify_browser -> reflect
       -> [else]                                 -> reflect
  -> [status == complete/failed, or step_count >= 10] -> save_outcome -> END
  -> [else] -> reason  (loop)

human_approval is a static interrupt point (interrupt_before) -- the graph
pauses there until the caller writes an approval decision into state and
resumes. See scripts/smoke_harness.py for the resume pattern.

IMPORTANT: the conditional edge out of "act" is RE-EVALUATED on resume, not
locked in at the moment of the interrupt -- confirmed empirically. The
resume call writes approval_status="approved"/"rejected" into state before
calling ainvoke(None, ...), so routing must NOT depend on approval_status
(that field flips from "pending" the moment the decision is written, which
would route away from human_approval before it ever runs, silently
bypassing both human_approval and apply_action). Routing depends on
patch_proposal instead, which only human_approval itself clears.

The conditional edge out of "apply_action" reads
config["configurable"]["browser_verification"] rather than any state field
-- confirmed empirically that add_conditional_edges routing functions can
accept (state, config) and see the same config the node functions do, so
this doesn't hit the same re-evaluation trap as approval_status above (this
flag is set once at run start and never mutated mid-run).
"""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.harness.nodes import (
    act,
    apply_action,
    build_context,
    human_approval,
    reason,
    reflect,
    save_outcome,
    understand_task,
    verify_browser,
)
from src.harness.state import AgentState

MAX_STEPS = 10


def _with_observation_streaming(node_fn):
    """Wrap a node so any observations it adds are also pushed onto
    config["configurable"]["observation_queue"] (a queue.Queue) as they're
    produced -- lets a UI thread stream the trace live instead of polling
    the checkpointed state. A no-op if no queue is configured (e.g. the
    smoke test), so this is fully backward compatible."""

    async def wrapped(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        before = state.get("observations", [])
        result = await node_fn(state, config)

        new_observations = result.get("observations")
        observation_queue = (config or {}).get("configurable", {}).get("observation_queue")
        if new_observations is not None and observation_queue is not None:
            for entry in new_observations[len(before) :]:
                observation_queue.put(entry)

        return result

    wrapped.__name__ = node_fn.__name__
    return wrapped


def _route_after_act(state: AgentState) -> str:
    if state.get("patch_proposal") is not None:
        return "human_approval"
    return "reflect"


def _route_after_apply_action(state: AgentState, config: RunnableConfig) -> str:
    if (config or {}).get("configurable", {}).get("browser_verification"):
        return "verify_browser"
    return "reflect"


def _route_after_reflect(state: AgentState) -> str:
    if state.get("status") == "complete":
        return "save_outcome"
    if state.get("status") == "failed":
        return "save_outcome"
    if state.get("step_count", 0) >= MAX_STEPS:
        return "save_outcome"
    return "reason"


def build_graph() -> CompiledStateGraph:
    graph = StateGraph(AgentState)

    graph.add_node("understand_task", _with_observation_streaming(understand_task))
    graph.add_node("build_context", _with_observation_streaming(build_context))
    graph.add_node("reason", _with_observation_streaming(reason))
    graph.add_node("act", _with_observation_streaming(act))
    graph.add_node("human_approval", _with_observation_streaming(human_approval))
    graph.add_node("apply_action", _with_observation_streaming(apply_action))
    graph.add_node("verify_browser", _with_observation_streaming(verify_browser))
    graph.add_node("reflect", _with_observation_streaming(reflect))
    graph.add_node("save_outcome", save_outcome)

    graph.add_edge(START, "understand_task")
    graph.add_edge("understand_task", "build_context")
    graph.add_edge("build_context", "reason")
    graph.add_edge("reason", "act")
    graph.add_conditional_edges("act", _route_after_act, {"human_approval": "human_approval", "reflect": "reflect"})
    graph.add_edge("human_approval", "apply_action")
    graph.add_conditional_edges(
        "apply_action", _route_after_apply_action, {"verify_browser": "verify_browser", "reflect": "reflect"}
    )
    graph.add_edge("verify_browser", "reflect")
    graph.add_conditional_edges("reflect", _route_after_reflect, {"save_outcome": "save_outcome", "reason": "reason"})
    graph.add_edge("save_outcome", END)

    return graph.compile(checkpointer=MemorySaver(), interrupt_before=["human_approval"])
