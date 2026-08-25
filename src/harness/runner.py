"""Shared "run the graph to completion" loop, used by both the smoke test
(auto-approve) and the Streamlit UI (real human approval via a
threading.Event). The only difference between callers is how a pending
patch gets resolved -- everything about driving the interrupt/resume cycle
lives here once.
"""

from __future__ import annotations

from collections.abc import Callable

from src.observability.tracer import root_attributes, start_span

MAX_APPROVAL_ROUNDS = 5


def build_initial_state(task_id: str, task_description: str) -> dict:
    """The AgentState skeleton every run starts from."""
    return {
        "task_id": task_id,
        "task_description": task_description,
        "messages": [],
        "context_text": "",
        "context_summary": {},
        "active_skill": None,
        "skill_text": None,
        "plan": [],
        "current_step_index": 0,
        "observations": [],
        "patch_proposal": None,
        "security_verdict": None,
        "approval_status": None,
        "final_answer": None,
        "error": None,
        "step_count": 0,
        "status": "running",
        "screenshot_path": None,
        "evaluation_report": None,
    }


async def run_until_done(
    graph,
    config: dict,
    initial_state: dict,
    resolve_approval: Callable[[dict | None], str],
    on_pending: Callable[[dict | None], None] | None = None,
) -> dict:
    """Run `graph` from `initial_state` to completion (status complete/failed,
    or the step-count guard), transparently handling the human_approval
    interrupt: each time the graph pauses there, `on_pending(patch_proposal)`
    is called (if given) and then `resolve_approval(patch_proposal)` must
    return "approved" or "rejected" to write into state before resuming.

    This is the single place every real caller (the UI, smoke_harness.py,
    A2AClient's delegated engineering task) drives the graph from, so it's
    also the natural home for the root "agent_run" span -- every node span
    opened inside graph.ainvoke() nests under it automatically via
    OpenTelemetry's context propagation. The "human_approval" span lives
    here too, not in nodes.py's human_approval() node: that node function
    itself only resolves already-decided state and returns immediately: the
    actual wait happens in the blocking resolve_approval() call below, while
    the graph is paused at the interrupt.
    """
    with start_span(
        "agent_run",
        {"agent.task_id": initial_state["task_id"], "agent.task_description": initial_state["task_description"]},
    ) as root_span:
        result = await graph.ainvoke(initial_state, config)

        for _ in range(MAX_APPROVAL_ROUNDS):
            snapshot = await graph.aget_state(config)
            if not snapshot.next:
                break

            if "human_approval" not in snapshot.next:
                raise RuntimeError(f"Unexpected interrupt at node(s): {snapshot.next}")

            patch_proposal = result.get("patch_proposal")
            if on_pending is not None:
                on_pending(patch_proposal)

            with start_span("human_approval"):
                decision = resolve_approval(patch_proposal)
            await graph.aupdate_state(config, {"approval_status": decision})
            result = await graph.ainvoke(None, config)
        else:
            raise RuntimeError(f"Graph did not reach completion after {MAX_APPROVAL_ROUNDS} approval round(s)")

        for key, value in root_attributes(
            initial_state["task_id"],
            initial_state["task_description"],
            result.get("status", ""),
            result.get("step_count", 0),
            result.get("final_answer"),
        ).items():
            root_span.set_attribute(key, value)

        return result


async def run_harness(
    task: str,
    config: dict,
    resolve_approval: Callable[[dict | None], str] | None = None,
) -> dict:
    """Convenience entry point for callers that don't already have a
    compiled graph and initial state lying around -- notably
    A2AClient.delegate_engineering_task(). Builds the graph, derives the
    task_id from config["configurable"]["thread_id"], and runs to
    completion. resolve_approval defaults to auto-approve, since a headless
    delegation path (unlike the UI) has no human to actually ask.
    """
    from src.harness.graph import build_graph

    graph = build_graph()
    task_id = config["configurable"]["thread_id"]
    approval_fn = resolve_approval or (lambda _patch_proposal: "approved")
    return await run_until_done(graph, config, build_initial_state(task_id, task), approval_fn)
