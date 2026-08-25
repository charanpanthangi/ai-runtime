"""LangGraph node functions for the agent harness.

Each node reads AgentState and returns a partial state update. Shared
dependencies (MemoryStore, OllamaClient, MCPToolClient, SkillLoader, A2AClient)
are injected via config["configurable"] at invoke time, rather than imported
as module-level singletons -- see scripts/smoke_harness.py for how they're
wired in.
"""

from __future__ import annotations

import json
import re

from langchain_core.runnables import RunnableConfig

from src.evaluation.runner import EvaluationRunner
from src.harness.state import AgentState
from src.models.ollama_client import Message
from src.models.schemas import AgentReasoning, VerificationResult
from src.observability.tracer import start_span

_APPROVAL_GATED_TOOL = "propose_patch"
# These tools mutate the repository and must never be reachable except
# through the propose_patch -> human_approval -> apply_action path the
# harness itself controls. Without this block, the agent can call
# apply_patch directly like any other tool and bypass the approval
# interrupt entirely -- confirmed happening in testing.
_HARNESS_ONLY_TOOLS = {
    "apply_patch",
    "restore_backup",
    # Browser tools are only ever invoked deterministically by verify_browser
    # (gated on config's browser_verification flag), never by the reasoning
    # loop's own tool choice -- same reasoning as apply_patch above.
    "open_browser",
    "click_element",
    "fill_form",
    "submit_login",
    "get_page_text",
    "take_screenshot",
    "close_browser",
}
_MAX_OBSERVATIONS_IN_PROMPT = 4
_STOPWORDS = {
    "the", "a", "an", "is", "was", "were", "are", "and", "or", "to", "of",
    "in", "on", "for", "with", "after", "find", "cause", "fix", "it", "this",
    "that", "started", "failing", "yesterday",
}


def _get_dep(config: RunnableConfig, name: str):
    value = (config or {}).get("configurable", {}).get(name)
    if value is None:
        raise RuntimeError(f"Missing required dependency '{name}' in config['configurable']")
    return value


def _extract_keywords(text: str) -> list[str]:
    words = re.findall(r"[a-zA-Z]{4,}", text.lower())
    keywords = [w for w in words if w not in _STOPWORDS]
    return keywords[:5] or [text]


def _files_read(observations: list[dict]) -> set[str]:
    """Paths successfully read via read_file so far -- used to refuse
    propose_patch on a file the model hasn't actually looked at, since its
    guessed `original` text is otherwise unlikely to be an exact match."""
    return {
        obs["data"]["input"]["path"]
        for obs in observations
        if obs["type"] == "mcp_call"
        and obs["data"].get("tool_name") == "read_file"
        and obs["data"].get("error") is None
        and "path" in obs["data"].get("input", {})
    }


# -- understand_task -----------------------------------------------------------


async def understand_task(state: AgentState, config: RunnableConfig) -> dict:
    with start_span("understand_task"):
        memory = _get_dep(config, "memory_store")
        skill_loader = _get_dep(config, "skill_loader")

        task = state["task_description"]

        seen_ids: set[str] = set()
        past_resolutions: list[dict] = []
        for keyword in _extract_keywords(task):
            for resolution in await memory.search_resolutions(keyword, limit=3):
                if resolution["id"] not in seen_ids:
                    seen_ids.add(resolution["id"])
                    past_resolutions.append(resolution)

        skill_names = skill_loader.select(task)
        active_skill = skill_names[0] if skill_names else None
        skill_text = skill_loader.format_for_prompt(skill_loader.load(active_skill)) if active_skill else None

        messages = list(state.get("messages", []))
        messages.append({"role": "user", "content": task})

        observations = list(state.get("observations", []))
        observations.append(
            {
                "step": state.get("step_count", 0),
                "type": "skill",
                "data": {
                    "active_skill": active_skill,
                    "past_resolutions": [
                        {"symptom": r["symptom"], "root_cause": r["root_cause"], "fix_applied": r["fix_applied"]}
                        for r in past_resolutions
                    ],
                },
            }
        )

        return {
            "active_skill": active_skill,
            "skill_text": skill_text,
            "messages": messages,
            "observations": observations,
        }


# -- build_context ---------------------------------------------------------------


async def build_context(state: AgentState, config: RunnableConfig) -> dict:
    with start_span("build_context"):
        mcp = _get_dep(config, "mcp_client")

        result = mcp.call("knowledge", "get_context_graph", task=state["task_description"])

        observations = list(state.get("observations", []))
        observations.append(
            {"step": state.get("step_count", 0), "type": "context", "data": {"summary": result["summary"]}}
        )

        return {"context_text": result["text"], "context_summary": result["summary"], "observations": observations}


# -- reason -----------------------------------------------------------------------


def _format_tool_catalog(catalog: dict) -> str:
    lines = []
    for name, info in sorted(catalog.items()):
        if name in _HARNESS_ONLY_TOOLS:
            continue  # never offered directly -- see propose_patch instead
        params = ", ".join(p for p in info["params"] if p != "self")
        lines.append(f"- {name}({params})  [server={info['server']}]  {info['description']}")
    return "\n".join(lines)


def _format_recent_observations(observations: list[dict]) -> str:
    """mcp_call entries carry the actual evidence (file contents, search
    hits, test output) the agent needs to act on -- they get a much larger
    truncation budget than bookkeeping entries like skill/context/reasoning,
    which are here mostly so the model doesn't repeat itself."""
    if not observations:
        return "(none yet)"
    lines = []
    for obs in observations[-_MAX_OBSERVATIONS_IN_PROMPT:]:
        limit = 3000 if obs["type"] in ("mcp_call", "action", "verification", "a2a_review", "browser_verification") else 400
        payload = json.dumps(obs["data"], default=str)[:limit]
        lines.append(f"- step {obs['step']} [{obs['type']}]: {payload}")
    return "\n".join(lines)


def _skill_summary(skill_text: str | None) -> str | None:
    """format_for_prompt() renders 'SKILL:/STEPS:/TOOLS:/OUTPUT:' followed by
    '---' and the full prose instructions. A small local model given the
    full numbered STEPS list tends to echo it back verbatim as 'the plan'
    turn after turn instead of adapting to what it's actually learned -- so
    here we keep only the one-line name/description, not the step list."""
    if not skill_text:
        return None
    header = skill_text.split("\n---\n", 1)[0]
    name_line = header.splitlines()[0]
    return name_line.replace("SKILL:", "").strip()


def _already_called(observations: list[dict]) -> list[str]:
    seen: list[str] = []
    for obs in observations:
        if obs["type"] != "mcp_call":
            continue
        data = obs["data"]
        if data.get("error") or not data.get("tool_name"):
            continue
        call = f"{data['tool_name']}({json.dumps(data.get('input', {}), default=str)})"
        if call not in seen:
            seen.append(call)
    return seen


def _build_reasoning_system_prompt(state: AgentState, catalog: dict) -> str:
    parts = [
        (
            "You are an autonomous software engineering agent. You have NO "
            "ability to read files, run tests, or edit code except by calling "
            "a tool -- thinking about what a file probably contains is not "
            "allowed. Every turn, take exactly one concrete action, and that "
            "action must make new progress -- never repeat a call you've "
            "already made. Nothing has happened except what is listed under "
            "RECENT OBSERVATIONS below -- never assume a patch was already "
            "proposed, approved, or applied unless an observation shows it."
        ),
        "",
        f"TASK: {state['task_description']}",
    ]
    skill_summary = _skill_summary(state.get("skill_text"))
    if skill_summary:
        parts += ["", f"ACTIVE SKILL: {skill_summary}"]
    if state.get("context_text"):
        parts += ["", "REPOSITORY CONTEXT (from the knowledge graph):", state["context_text"]]
    parts += [
        "",
        (
            "AVAILABLE TOOLS (tool_name must be exactly one of these; "
            "tool_input keys must match the parameter names shown, nothing "
            "else -- propose_patch will be REFUSED if you have not already "
            "called read_file on that exact file_path):"
        ),
        _format_tool_catalog(catalog),
        "",
        "RECENT OBSERVATIONS (the actual evidence gathered so far):",
        _format_recent_observations(state.get("observations", [])),
    ]
    already_called = _already_called(state.get("observations", []))
    if already_called:
        parts += [
            "",
            "ALREADY CALLED (do not call any of these again):",
            "\n".join(f"- {c}" for c in already_called),
        ]
    parts += [
        "",
        (
            "If an observation above shows a tool call that errored, the "
            "cause is almost always that YOU passed the wrong argument "
            "names or value -- the tools themselves are correct and "
            "cannot be edited. Never propose a patch to a tool's own "
            "source file; only target files inside the repository you were "
            "asked to fix. Just retry the call with corrected arguments."
        ),
    ]
    return "\n".join(parts)


# Deciding the next action and formatting it as AgentReasoning are split into
# two separate calls. Asking a 7B local model to reason AND fill a multi-field
# structured schema in one shot was unreliable in testing: it would correctly
# conclude in prose "the fix is X" and then, a few fields later in the same
# JSON object, pick tool_name=read_file on a file it had already read --
# constrained JSON generation appears to measurably hurt this model's
# reasoning versus free text. Letting it decide freely first, then
# transcribing that decision into the schema as a second, much simpler
# call, was reliable in testing where the single-call version was not.
_DECISION_INSTRUCTION = (
    "Given the RECENT OBSERVATIONS and ALREADY CALLED sections above, decide "
    "your single next concrete action. If it is a tool call, state the EXACT "
    "tool_name and EXACT tool_input as JSON, using only the parameter names "
    "listed under AVAILABLE TOOLS -- never repeat a call listed under "
    "ALREADY CALLED. If the observations already contain enough evidence to "
    "name the exact root cause (the specific file, line, and discrepancy), "
    "your action MUST be propose_patch, with `original` an exact verbatim "
    "substring of the file content already shown above -- do not gather more "
    "evidence than you need. In `replacement`, use the EXACT field/claim "
    "name mentioned in the error message or code comment (e.g. if the text "
    "says a claim called 'issued_at' is required, write literally "
    "\"issued_at\" -- do not substitute a shorter convention like 'iat' "
    "even if that's a common abbreviation elsewhere; this codebase's error "
    "checks for the exact string it names). If you are truly done, say so "
    "instead of picking a tool. Every propose_patch is independently "
    "reviewed by a security agent (see any 'a2a_review' observation) before "
    "it can be approved -- if the most recent one was REJECTED, read its "
    "risks_found and propose a smaller, more tightly-scoped patch that "
    "addresses only the root cause, not a fresh guess at a different fix."
)
_FORMALIZE_SYSTEM = (
    "Convert the decision below into the required JSON structure exactly. "
    "Do not change, second-guess, or add to the decision -- just format it."
)


async def reason(state: AgentState, config: RunnableConfig) -> dict:
    # One span per call -- since reason() is invoked once per graph loop
    # iteration, this naturally produces one sibling "reason" span per
    # iteration under agent_run, each with its own two llm.chat children
    # (stage 1 freeform, stage 2 structured) nested inside it.
    with start_span("reason"):
        ollama = _get_dep(config, "ollama_client")
        mcp = _get_dep(config, "mcp_client")

        step_count = state.get("step_count", 0) + 1
        system_prompt = _build_reasoning_system_prompt(state, mcp.catalog())

        decision = await ollama.chat([Message(role="user", content=_DECISION_INSTRUCTION)], system=system_prompt)
        reasoning = await ollama.chat_structured(
            [Message(role="user", content=f"DECISION:\n{decision.content}")],
            AgentReasoning,
            system=_FORMALIZE_SYSTEM,
        )

        new_messages = list(state.get("messages", []))
        new_messages.append({"role": "assistant", "content": reasoning.model_dump_json()})

        observations = list(state.get("observations", []))
        observations.append({"step": step_count, "type": "reasoning", "data": reasoning.model_dump()})

        return {
            "plan": reasoning.plan,
            "messages": new_messages,
            "observations": observations,
            "step_count": step_count,
        }


# -- act --------------------------------------------------------------------------


async def act(state: AgentState, config: RunnableConfig) -> dict:
    with start_span("act"):
        mcp = _get_dep(config, "mcp_client")

        last_message = state["messages"][-1] if state.get("messages") else None
        reasoning = AgentReasoning.model_validate_json(last_message["content"]) if last_message else None

        observations = list(state.get("observations", []))
        patch_proposal = state.get("patch_proposal")
        security_verdict = state.get("security_verdict")
        approval_status = state.get("approval_status")

        if reasoning is None or not reasoning.requires_tool or not reasoning.tool_name:
            observations.append({"step": state.get("step_count", 0), "type": "mcp_call", "data": {"skipped": True}})
            return {"observations": observations}

        tool_name = reasoning.tool_name
        tool_input = reasoning.tool_input or {}
        tool_info = mcp.catalog().get(tool_name)

        if tool_info is None:
            observations.append(
                {
                    "step": state.get("step_count", 0),
                    "type": "mcp_call",
                    "data": {"tool_name": tool_name, "input": tool_input, "error": f"Unknown tool '{tool_name}'"},
                }
            )
            return {"observations": observations}

        if tool_name in _HARNESS_ONLY_TOOLS:
            observations.append(
                {
                    "step": state.get("step_count", 0),
                    "type": "mcp_call",
                    "data": {
                        "tool_name": tool_name,
                        "input": tool_input,
                        "result": None,
                        "error": (
                            f"Refused: '{tool_name}' cannot be called directly. "
                            "To change a file, call propose_patch and wait for "
                            "human approval -- the harness applies it for you "
                            "afterward."
                        ),
                    },
                }
            )
            return {"observations": observations}

        allowed_params = [p for p in tool_info["params"] if p != "self"]

        # A single-argument tool (e.g. read_file(path)) reliably gets called
        # with a plausible-but-wrong key name (file_path is common, borrowed
        # from propose_patch/apply_patch's parameter). When there's exactly one
        # real parameter and exactly one supplied key, there's no ambiguity
        # about intent -- remap it rather than fail on a name mismatch.
        if len(allowed_params) == 1 and len(tool_input) == 1:
            (only_key, only_value) = next(iter(tool_input.items()))
            if only_key != allowed_params[0]:
                tool_input = {allowed_params[0]: only_value}

        # Drop any remaining hallucinated keys beyond the tool's real parameters
        # (e.g. a stray "server" key, which would otherwise collide with
        # MCPToolClient.call()'s own "server" argument).
        tool_input = {k: v for k, v in tool_input.items() if k in allowed_params}

        if tool_name == _APPROVAL_GATED_TOOL and tool_input.get("file_path") not in _files_read(observations):
            observations.append(
                {
                    "step": state.get("step_count", 0),
                    "type": "mcp_call",
                    "data": {
                        "tool_name": tool_name,
                        "input": tool_input,
                        "result": None,
                        "error": (
                            f"Refused: you have not called read_file on "
                            f"'{tool_input.get('file_path')}' yet, so `original` "
                            "cannot be trusted to be exact. Call read_file on "
                            "that exact path first, then retry propose_patch."
                        ),
                    },
                }
            )
            return {"observations": observations}

        try:
            result = mcp.call(tool_info["server"], tool_name, **tool_input)
            error = None
        except TypeError as exc:
            result = None
            expected = ", ".join(p for p in tool_info["params"] if p != "self")
            error = (
                f"TypeError: {exc}. This means YOUR tool_input keys were wrong, "
                f"not that the tool is broken -- {tool_name}'s exact parameters "
                f"are: {expected}. Retry with the correct keys."
            )
        except (ValueError, FileNotFoundError, NotADirectoryError) as exc:
            result = None
            error = f"{type(exc).__name__}: {exc}"

        observations.append(
            {
                "step": state.get("step_count", 0),
                "type": "mcp_call",
                "data": {"tool_name": tool_name, "server": tool_info["server"], "input": tool_input, "result": result, "error": error},
            }
        )

        if tool_name == _APPROVAL_GATED_TOOL and isinstance(result, dict) and result.get("valid"):
            a2a_client = _get_dep(config, "a2a_client")
            security_patch = {
                "file_path": tool_input.get("file_path"),
                "original_code": tool_input.get("original"),
                "replacement_code": tool_input.get("replacement"),
                "reason": tool_input.get("reason"),
            }
            verdict = await a2a_client.delegate_security_review(security_patch)
            security_verdict = verdict.model_dump()

            observations.append(
                {
                    "step": state.get("step_count", 0),
                    "type": "a2a_review",
                    "data": {"agent": "security_agent", "patch": security_patch, "verdict": security_verdict},
                }
            )

            if verdict.verdict == "APPROVED":
                patch_proposal = result
                approval_status = "pending"
            # REJECTED: patch_proposal/approval_status are left as they were
            # (not set to this proposal) -- the rejection and its risks are
            # already in observations above for the next reasoning turn to see.

        return {
            "observations": observations,
            "patch_proposal": patch_proposal,
            "security_verdict": security_verdict,
            "approval_status": approval_status,
        }


# -- human_approval -----------------------------------------------------------------


async def human_approval(state: AgentState, config: RunnableConfig) -> dict:
    """Interrupt point (see graph.py's interrupt_before). Never calls the LLM
    -- just resolves whatever decision was written into state before resume."""
    decision = state.get("approval_status")
    observations = list(state.get("observations", []))

    if decision == "rejected":
        observations.append(
            {
                "step": state.get("step_count", 0),
                "type": "approval",
                "data": {"decision": "rejected", "patch": state.get("patch_proposal")},
            }
        )

    return {"approval_status": None, "patch_proposal": None, "observations": observations}


# -- apply_action -----------------------------------------------------------------


def _last_propose_patch_call(observations: list[dict]) -> dict | None:
    for obs in reversed(observations):
        data = obs["data"]
        if obs["type"] == "mcp_call" and data.get("tool_name") == "propose_patch" and (data.get("result") or {}).get("valid"):
            return obs
    return None


async def apply_action(state: AgentState, config: RunnableConfig) -> dict:
    with start_span("apply_action"):
        mcp = _get_dep(config, "mcp_client")
        observations = list(state.get("observations", []))

        was_rejected = bool(observations) and observations[-1]["type"] == "approval" and observations[-1]["data"].get("decision") == "rejected"

        if not was_rejected:
            proposal_obs = _last_propose_patch_call(observations)
            if proposal_obs is not None:
                proposal_input = proposal_obs["data"]["input"]
                try:
                    apply_result = mcp.call(
                        "action",
                        "apply_patch",
                        file_path=proposal_input["file_path"],
                        original=proposal_input["original"],
                        replacement=proposal_input["replacement"],
                        approved=True,
                    )
                    error = None
                except (PermissionError, FileNotFoundError, ValueError) as exc:
                    apply_result = None
                    error = f"{type(exc).__name__}: {exc}"

                observations.append(
                    {
                        "step": state.get("step_count", 0),
                        "type": "action",
                        "data": {"tool_name": "apply_patch", "result": apply_result, "error": error},
                    }
                )

        test_result = mcp.call("testing", "run_tests")
        observations.append(
            {"step": state.get("step_count", 0), "type": "verification", "data": {"tool_name": "run_tests", "result": test_result}}
        )

        return {"observations": observations}


# -- verify_browser ----------------------------------------------------------------

_MOCK_APP_URL = "http://localhost:8001"
_BROWSER_TEST_CREDENTIALS = {"username": "testuser", "password": "testpass"}


async def verify_browser(state: AgentState, config: RunnableConfig) -> dict:
    """Only reached when the graph's conditional edge finds
    config['configurable']['browser_verification'] truthy (see graph.py) --
    opens the mock login UI in a real (headless) browser and drives it
    through the actual login form, as an end-to-end check distinct from
    run_tests: this exercises the fix through a real interface, not the code
    path directly."""
    with start_span("verify_browser"):
        mcp = _get_dep(config, "mcp_client")
        observations = list(state.get("observations", []))
        step = state.get("step_count", 0)

        open_result = mcp.call("browser", "open_browser", url=_MOCK_APP_URL)
        submit_result = mcp.call("browser", "submit_login", **_BROWSER_TEST_CREDENTIALS)
        screenshot_result = mcp.call("browser", "take_screenshot")

        status_code = submit_result.get("status_code")
        passed = status_code == 200

        observations.append(
            {
                "step": step,
                "type": "browser_verification",
                "data": {
                    "open_browser": open_result,
                    "submit_login": submit_result,
                    "screenshot": screenshot_result,
                    "passed": passed,
                    "summary": (
                        "Browser verification passed: login succeeded (200) through the real UI."
                        if passed
                        else f"Browser verification failed: login returned status {status_code}, patch did not fix the issue."
                    ),
                },
            }
        )

        return {
            "observations": observations,
            "screenshot_path": screenshot_result.get("path") if screenshot_result.get("success") else None,
        }


# -- reflect ----------------------------------------------------------------------


def _last_test_run(observations: list[dict]) -> dict | None:
    for obs in reversed(observations):
        if obs["type"] == "verification" and obs["data"].get("tool_name") == "run_tests":
            return obs
    return None


def _build_reflection_system_prompt(state: AgentState, latest_test: dict | None) -> str:
    parts = [
        "You are assessing whether an autonomous bug-fix task is complete.",
        f"TASK: {state['task_description']}",
    ]
    if latest_test:
        parts += ["", "MOST RECENT TEST RUN:", json.dumps(latest_test["data"]["result"], default=str, indent=2)]
    else:
        parts += ["", "No tests have been run yet."]
    parts += [
        "",
        "RECENT OBSERVATIONS:",
        _format_recent_observations(state.get("observations", [])),
        "",
        (
            "If the most recent test run shows passed>0, failed=0, and "
            "errors=0, the task is complete -- recommend 'complete'. A run "
            "with passed=0 is NOT evidence of success even if failed=0 -- "
            "it means no test actually matched and ran (e.g. a wrong test "
            "name), so recommend 'retry' in that case. If tests are still "
            "failing but there is a clear next step (e.g. a patch hasn't "
            "been proposed or applied yet), recommend 'retry'. Only "
            "recommend 'escalate' if there is no useful next action left."
        ),
    ]
    return "\n".join(parts)


async def reflect(state: AgentState, config: RunnableConfig) -> dict:
    with start_span("reflect"):
        ollama = _get_dep(config, "ollama_client")

        latest_test = _last_test_run(state.get("observations", []))
        system_prompt = _build_reflection_system_prompt(state, latest_test)
        messages = [Message(role="user", content="Assess whether this task is complete based on the evidence above.")]

        verification = await ollama.chat_structured(messages, VerificationResult, system=system_prompt)

        # Don't trust the model's own completion judgement -- override it
        # deterministically from the raw numbers in both directions, the same
        # way act() overrides unreliable tool-call arguments:
        test_result = (latest_test["data"]["result"] if latest_test else {}) or {}
        passed = test_result.get("passed", 0)
        failed = test_result.get("failed", 0)
        errors = test_result.get("errors", 0)

        if verification.recommendation == "complete" and (latest_test is None or (passed == 0 and failed == 0 and errors == 0)):
            # A test run that matched zero tests (e.g. a hallucinated test name
            # passed to run_single_test) trivially satisfies "no failures"
            # without verifying anything -- force retry, never complete on this.
            verification = verification.model_copy(
                update={
                    "recommendation": "retry",
                    "tests_passed": False,
                    "summary": (
                        "Overridden: no test actually ran (matched zero tests), "
                        "so completion cannot be verified yet."
                    ),
                }
            )
        elif verification.recommendation != "complete" and passed > 0 and failed == 0 and errors == 0:
            # Conversely, a real test run with at least one pass and zero
            # failures/errors is unambiguous evidence of success -- force
            # complete even if the model hedged with retry/escalate.
            verification = verification.model_copy(
                update={
                    "recommendation": "complete",
                    "tests_passed": True,
                    "summary": f"Overridden: test run shows {passed} passed, 0 failed, 0 errors.",
                }
            )

        observations = list(state.get("observations", []))
        observations.append({"step": state.get("step_count", 0), "type": "verification", "data": verification.model_dump()})

        if verification.recommendation == "complete":
            status, final_answer = "complete", verification.summary
        elif verification.recommendation == "escalate":
            status, final_answer = "failed", None
        else:
            status, final_answer = "running", None

        return {"status": status, "final_answer": final_answer, "observations": observations}


# -- save_outcome -------------------------------------------------------------------

_MEMORY_TASK_STATUS = {"complete": "completed", "failed": "failed"}


async def save_outcome(state: AgentState, config: RunnableConfig) -> dict:
    with start_span("save_outcome"):
        memory = _get_dep(config, "memory_store")
        ollama = _get_dep(config, "ollama_client")

        task_id = state["task_id"]
        status = state.get("status") or "failed"
        outcome = state.get("final_answer") or state.get("error") or f"Task ended with status={status}."

        await memory.update_task(task_id, _MEMORY_TASK_STATUS.get(status, "failed"), outcome=outcome)

        observations = state.get("observations", [])
        applied_patch_obs = next(
            (
                o
                for o in observations
                if o["type"] == "action" and o["data"].get("tool_name") == "apply_patch" and (o["data"].get("result") or {}).get("success")
            ),
            None,
        )

        if applied_patch_obs is not None:
            latest_test = _last_test_run(observations)
            test_result = (latest_test["data"]["result"] if latest_test else {}) or {}
            root_cause_obs = next((o for o in reversed(observations) if o["type"] == "reasoning"), None)

            await memory.record_resolution(
                task_id,
                symptom=state["task_description"],
                root_cause=(root_cause_obs["data"].get("observation") if root_cause_obs else "") or "",
                fix_applied=state.get("final_answer") or "",
                files_changed=[applied_patch_obs["data"]["result"]["file_path"]],
                tests_passed=test_result.get("failed", 1) == 0 and test_result.get("errors", 1) == 0,
            )

        for i, obs in enumerate(observations):
            await memory.add_step(task_id, i, obs["type"], input={"step": obs["step"]}, output=obs["data"])

        # Evaluate against the *actual* final state, not the "complete"
        # this node is about to force below -- state["status"] here is
        # still whatever reflect() genuinely concluded (including "running"
        # if the step-count guard was hit without a real recommendation),
        # which is what task_completion() should be scored against.
        evaluation_runner = EvaluationRunner(ollama_client=ollama)
        with start_span("evaluation.run") as eval_span:
            evaluation_report = await evaluation_runner.run_all(state)
            eval_span.set_attribute("overall_score", evaluation_report.overall_score)

        return {"status": "complete", "evaluation_report": evaluation_report.model_dump()}
