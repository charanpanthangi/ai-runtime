"""Streamlit UI: chat-style task input, a live streaming observation trace,
and a human-in-the-loop approval gate for proposed patches.

Run standalone: uv run streamlit run src/ui/app.py

Threading model
----------------
The agent harness runs on its own background thread with its own asyncio
event loop (LangGraph's async API needs one, and Streamlit's main thread
doesn't run one). Streamlit re-executes this whole script on every
interaction and on every st.rerun(), so nothing that must survive across
reruns can live in a local variable -- it has to live in st.session_state.

Writing directly into st.session_state[...] from a background thread is not
supported (Streamlit ties it to the script run that's currently executing).
So the background thread never does that. Instead, once-per-run mutable
containers (a list for observations, a dict for run_status) are created on
the main thread and stored in session_state; the background thread only
mutates those same objects *in place* (list.append, dict.__setitem__ on an
already-referenced object) which is safe regardless of which thread does it.
The main thread is the only thing that ever reassigns a session_state key.
"""

from __future__ import annotations

import asyncio
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agents.a2a_client import A2AClient
from src.harness.graph import MAX_STEPS, build_graph
from src.harness.mcp_client import MCPToolClient
from src.harness.runner import build_initial_state, run_until_done
from src.memory.memory_store import MemoryStore
from src.models.ollama_client import OllamaClient
from src.models.schemas import RoutingDecision
from src.skills.skill_loader import SkillLoader

DB_PATH = ROOT / "data" / "memory.db"
PHOENIX_URL = "http://localhost:6006"
GITHUB_URL_PLACEHOLDER = "https://github.com/your-org/ai-runtime-demo"
MOCK_APP_URL = "http://127.0.0.1:8001"
MOCK_APP_HEALTH_TIMEOUT_S = 15
MOCK_REPO_AUTH_SERVICE = ROOT / "mock_repo" / "src" / "auth" / "auth_service.py"

TALK_TITLE = "Beyond the LLM: Engineering the AI Runtime"
TALK_THESIS = "The LLM is no longer the application. The runtime is."

STEP_TYPE_BADGES = {
    "skill": "🧩 skill",
    "context": "🗺️ context",
    "reasoning": "🤔 reasoning",
    "mcp_call": "🔧 mcp_call",
    "verification": "✅ verification",
    "action": "⚙️ action",
    "approval": "🖐️ approval",
    "a2a_review": "🛡️ a2a_review",
    "supervisor": "🧭 supervisor",
    "browser_verification": "🌐 browser_verification",
}

# Hex colors for the observation-type badges in the trace -- deliberately
# custom CSS rather than st.badge()'s built-in palette (red/orange/yellow/
# blue/green/violet/gray/primary), which can't express teal/indigo/cyan.
STEP_TYPE_COLORS = {
    "skill": "#3B82F6",  # blue
    "context": "#8B5CF6",  # purple
    "reasoning": "#6B7280",  # gray
    "mcp_call": "#F97316",  # orange
    "verification": "#22C55E",  # green
    "action": "#EF4444",  # red
    "approval": "#EAB308",  # yellow
    "a2a_review": "#14B8A6",  # teal
    "supervisor": "#6366F1",  # indigo
    "browser_verification": "#06B6D4",  # cyan
}

# The one-and-only bug this demo revolves around: AuthService.login()'s
# claims dict omitting "issued_at". Reset always overwrites the file with
# this exact known-good broken content rather than trying to detect and
# undo whatever patch text the LLM happened to generate on a given run
# (which varies run to run) -- simplest, and unconditionally correct
# regardless of how many times a patch has been applied since the last
# reset.
_CANONICAL_BROKEN_AUTH_SERVICE_PY = '''"""Authentication service: verifies credentials and issues access tokens."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.auth.models import LoginResponse
from src.auth.token_validator import TokenValidator, encode_token
from src.config import TOKEN_EXPIRY_SECONDS
from src.user.user_repository import UserRepository


class AuthenticationError(Exception):
    """Raised when login credentials are invalid."""


class AuthService:
    def __init__(
        self,
        user_repository: UserRepository | None = None,
        validator: TokenValidator | None = None,
    ) -> None:
        self._users = user_repository or UserRepository()
        self._validator = validator or TokenValidator()

    def login(self, username: str, password: str) -> LoginResponse:
        user = self._users.find_by_username(username)
        if user is None or not self._users.verify_password(username, password):
            raise AuthenticationError("Invalid username or password.")

        expires_at = datetime.now(timezone.utc) + timedelta(seconds=TOKEN_EXPIRY_SECONDS)

        # BUG: this claims dict does not include "issued_at". TokenValidator
        # now requires that claim (see token_validator.py), so the
        # self-check below raises TokenValidationError for every login.
        claims = {
            "sub": user.id,
            "exp": expires_at.isoformat(),
        }
        token = encode_token(claims)

        # Defensive check: confirm the token we just issued is actually
        # valid before handing it back to the caller.
        self._validator.validate(token)

        return LoginResponse(access_token=token, expires_at=expires_at)
'''

# Every key the UI relies on, with its default value. init_session_state()
# applies these; a static check (scripts/smoke_ui.py) can import this dict
# without ever touching st.session_state (which requires a live Streamlit
# runtime) to confirm the expected keys exist.
SESSION_STATE_DEFAULTS: dict = {
    "task_id": None,
    "thread_id": None,
    "harness_thread": None,
    "approval_event": None,
    "approval_result": None,
    "observations": [],
    "status": "idle",
    "final_answer": None,
    "observation_queue": None,
    "run_status": None,
    "task_description_input": "",
    "browser_verification_checked": False,
    "mock_app_process": None,
    "approval_comment_input": "",
    "reset_confirmation": None,
}


def init_session_state() -> None:
    for key, default in SESSION_STATE_DEFAULTS.items():
        if key not in st.session_state:
            # each run needs its own list/dict instance, not a shared default
            st.session_state[key] = [] if isinstance(default, list) else default


def new_run_status() -> dict:
    return {
        "status": "running",
        "final_answer": None,
        "patch_proposal": None,
        "approval_result": None,
        "approval_comment": None,
        "error": None,
        "tokens": None,
        "duration_s": None,
        "done": False,
        "evaluation_report": None,
        "start_monotonic": None,
    }


# -- background thread ------------------------------------------------------------


def run_harness_thread(
    task_description: str,
    task_id: str,
    observation_queue: queue.Queue,
    approval_event: threading.Event,
    run_status: dict,
    browser_verification: bool,
) -> None:
    """Thread target: owns its own asyncio event loop, independent of
    Streamlit's main thread and of any other run's loop."""
    asyncio.run(
        _run_harness_async(task_description, task_id, observation_queue, approval_event, run_status, browser_verification)
    )


async def _run_harness_async(
    task_description: str,
    task_id: str,
    observation_queue: queue.Queue,
    approval_event: threading.Event,
    run_status: dict,
    browser_verification: bool,
) -> None:
    start = time.monotonic()
    run_status["start_monotonic"] = start
    memory = MemoryStore()
    try:
        await memory.init(str(DB_PATH))
        ollama = OllamaClient()
        mcp_client = MCPToolClient()
        skill_loader = SkillLoader()
        a2a_client = A2AClient()

        graph = build_graph()
        config = {
            "configurable": {
                "thread_id": task_id,
                "memory_store": memory,
                "ollama_client": ollama,
                "mcp_client": mcp_client,
                "skill_loader": skill_loader,
                "a2a_client": a2a_client,
                "observation_queue": observation_queue,
                "browser_verification": browser_verification,
            },
            "recursion_limit": 100,
        }

        def resolve_approval(patch_proposal: dict | None) -> str:
            run_status["patch_proposal"] = patch_proposal
            run_status["status"] = "waiting_approval"
            approval_event.wait()
            approval_event.clear()
            decision = run_status.get("approval_result") or "rejected"
            run_status["status"] = "running"
            run_status["patch_proposal"] = None
            run_status["approval_result"] = None
            return decision

        result = await run_until_done(
            graph, config, build_initial_state(task_id, task_description), resolve_approval
        )

        run_status["final_answer"] = result.get("final_answer")
        run_status["status"] = result.get("status", "complete")
        run_status["evaluation_report"] = result.get("evaluation_report")
        run_status["tokens"] = {
            "input": ollama.total_input_tokens,
            "output": ollama.total_output_tokens,
            "calls": ollama.call_count,
        }

        # The approval comment is UI-only -- save_outcome() (inside the
        # harness) has no access to it, so it's attached to whatever
        # resolution record got written for this task_id only after the
        # run is otherwise done. A no-op if no resolution was recorded
        # (e.g. the patch was rejected) or no comment was left.
        comment = run_status.get("approval_comment")
        if comment:
            await memory.update_resolution_comment(task_id, comment)
    except Exception as exc:  # noqa: BLE001 -- surface any failure to the UI instead of dying silently on a background thread
        run_status["status"] = "failed"
        run_status["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        run_status["duration_s"] = time.monotonic() - start
        run_status["done"] = True
        await memory.close()


# -- sidebar ------------------------------------------------------------------------


def _fetch_recent_tasks(limit: int = 8) -> list[dict]:
    async def _fetch() -> list[dict]:
        memory = MemoryStore()
        await memory.init(str(DB_PATH))
        try:
            return await memory.get_recent_tasks(limit=limit)
        finally:
            await memory.close()

    try:
        return asyncio.run(_fetch())
    except Exception:  # noqa: BLE001 -- sidebar degrades to an empty list rather than crashing the page
        return []


def reset_mock_repo() -> None:
    """Overwrite mock_repo/src/auth/auth_service.py with its known-good
    broken content unconditionally -- simpler and more robust than trying
    to detect and undo whatever patch text an LLM run happened to generate,
    which varies run to run. Lets the demo be replayed indefinitely."""
    MOCK_REPO_AUTH_SERVICE.write_text(_CANONICAL_BROKEN_AUTH_SERVICE_PY)


def render_sidebar() -> tuple[str, bool, bool]:
    st.sidebar.title("🤖 Runtime Agent")

    thread = st.session_state.get("harness_thread")
    run_in_progress = thread is not None and thread.is_alive()

    st.sidebar.markdown("### TASK")
    task_description = st.sidebar.text_area(
        "Task",
        placeholder="Login started failing after yesterday's change. Find the cause and fix it.",
        height=100,
        key="task_description_input",
        label_visibility="collapsed",
    )
    run_clicked = st.sidebar.button(
        "▶ Run", disabled=run_in_progress or not task_description.strip(), width="stretch"
    )

    st.sidebar.markdown("### OPTIONS")
    browser_verification = st.sidebar.checkbox(
        "Browser verification",
        value=False,
        key="browser_verification_checked",
        help="After a patch is applied, open a real browser against the mock login UI to confirm the fix works end to end.",
    )
    if st.sidebar.button("🔄 Reset mock repo", disabled=run_in_progress, width="stretch"):
        reset_mock_repo()
        st.session_state.reset_confirmation = True
    if st.session_state.get("reset_confirmation"):
        st.sidebar.success("mock_repo/ reset to its broken state.")

    st.sidebar.markdown("### HISTORY")
    recent_tasks = _fetch_recent_tasks(limit=5)
    if not recent_tasks:
        st.sidebar.caption("No tasks yet.")
    for task in recent_tasks:
        icon = {"completed": "✅", "failed": "❌", "in_progress": "⏳"}.get(task["status"], "•")
        with st.sidebar.container(border=True):
            st.caption(f"{icon} **{task['status']}** · {task['description'][:60]}")
            if task.get("outcome"):
                st.caption(task["outcome"][:120])

    st.sidebar.markdown("### LINKS")
    # Always shown, regardless of whether Phoenix happens to be running --
    # see scripts/start_phoenix.py to start it.
    st.sidebar.markdown(f"[📊 View traces in Phoenix]({PHOENIX_URL})")
    st.sidebar.markdown(f"[💻 GitHub repo]({GITHUB_URL_PLACEHOLDER})")

    if run_clicked:
        st.session_state.reset_confirmation = None

    return task_description, run_clicked, browser_verification


# -- main trace area ------------------------------------------------------------------


def drain_observation_queue() -> None:
    """Pulls new observations off the queue and stamps each with elapsed
    time since the task started. The stamp is taken here (drain time on the
    main thread), not at the moment the harness actually produced the
    observation -- an honest approximation, off by at most one polling
    interval (~0.5s), made without needing to change anything upstream of
    the UI to carry a real per-observation timestamp."""
    q = st.session_state.get("observation_queue")
    if q is None:
        return

    run_status = st.session_state.get("run_status") or {}
    start_monotonic = run_status.get("start_monotonic")

    while True:
        try:
            obs = q.get_nowait()
        except queue.Empty:
            break
        obs["_elapsed_s"] = time.monotonic() - start_monotonic if start_monotonic is not None else None
        st.session_state.observations.append(obs)


def _badge_html(obs_type: str) -> str:
    label = STEP_TYPE_BADGES.get(obs_type, obs_type)
    color = STEP_TYPE_COLORS.get(obs_type, "#6B7280")
    return (
        f'<span style="background-color:{color}22; color:{color}; border:1px solid {color}66; '
        f'padding:1px 9px; border-radius:12px; font-size:0.8rem; font-weight:600; '
        f'white-space:nowrap;">{label}</span>'
    )


def render_trace() -> None:
    st.subheader("Observation trace")
    observations = st.session_state.get("observations", [])
    if not observations:
        st.caption("No steps yet -- enter a task and click Run.")
        return

    current_step = max((obs["step"] for obs in observations), default=0)
    st.caption(f"Step {current_step} of max {MAX_STEPS}")

    for obs in observations:
        with st.container(border=True):
            elapsed = obs.get("_elapsed_s")
            elapsed_label = f"⏱ {elapsed:.1f}s" if elapsed is not None else ""
            header_col, elapsed_col = st.columns([5, 1])
            with header_col:
                st.markdown(f"**step {obs['step']}**", unsafe_allow_html=False)
                st.markdown(_badge_html(obs["type"]), unsafe_allow_html=True)
            with elapsed_col:
                st.caption(elapsed_label)
            if obs["type"] == "browser_verification":
                st.markdown("✅ **PASSED**" if obs["data"].get("passed") else "❌ **FAILED**")
            st.json(obs["data"], expanded=False)


def render_screenshot() -> None:
    """After a run that included browser verification, show the screenshot
    it captured -- the most recent browser_verification observation wins if
    a run looped through verify_browser more than once."""
    observations = st.session_state.get("observations", [])
    screenshot_obs = next((o for o in reversed(observations) if o["type"] == "browser_verification"), None)
    if screenshot_obs is None:
        return

    path = screenshot_obs["data"].get("screenshot", {}).get("path")
    if not path or not Path(path).is_file():
        return

    st.subheader("Browser verification screenshot")
    st.image(path, caption=path)


# -- approval gate --------------------------------------------------------------------


def _last_security_verdict() -> dict | None:
    """The security review that cleared the patch currently awaiting human
    approval -- act() only ever sets patch_proposal (and so only ever
    reaches human_approval) after an APPROVED verdict, so this is really
    just surfacing evidence that already streamed into the trace, not an
    independent check."""
    observations = st.session_state.get("observations", [])
    review = next((o for o in reversed(observations) if o["type"] == "a2a_review"), None)
    return review["data"].get("verdict") if review else None


def render_approval_gate(run_status: dict) -> None:
    """Right panel: only shows content once the harness is actually paused
    waiting for a decision. Approve/Reject write into run_status and the
    shared threading.Event so the background thread's resolve_approval()
    (blocked on event.wait()) can wake up and resume the graph."""
    st.subheader("Approval")

    if run_status.get("status") != "waiting_approval":
        st.caption("No pending approval.")
        return

    patch = run_status.get("patch_proposal") or {}
    st.warning("The agent is proposing a change and needs approval to apply it.")

    verdict = _last_security_verdict()
    if verdict:
        if verdict.get("verdict") == "APPROVED":
            st.markdown(
                '<span style="background-color:#22C55E22; color:#22C55E; border:1px solid #22C55E66; '
                'padding:2px 10px; border-radius:12px; font-size:0.85rem; font-weight:700;">'
                "🛡️ SECURITY: APPROVED</span>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<span style="background-color:#EF444422; color:#EF4444; border:1px solid #EF444466; '
                'padding:2px 10px; border-radius:12px; font-size:0.85rem; font-weight:700;">'
                "🛡️ SECURITY: REJECTED</span>",
                unsafe_allow_html=True,
            )
        if verdict.get("risks_found"):
            st.caption("Risks noted: " + ", ".join(verdict["risks_found"]))

    st.markdown(f"**Reason:** {patch.get('reason', '(no reason given)')}")
    st.code(patch.get("patch_preview", ""), language="diff")

    comment = st.text_area(
        "Comment (optional)",
        key="approval_comment_input",
        placeholder="Add a note about this decision -- saved with the resolution.",
        height=68,
    )

    col1, col2 = st.columns(2)
    approve_clicked = col1.button("✅ Approve", type="primary", width="stretch")
    reject_clicked = col2.button("❌ Reject", width="stretch")

    if approve_clicked or reject_clicked:
        decision = "approved" if approve_clicked else "rejected"
        st.session_state.approval_result = decision
        run_status["approval_result"] = decision
        if comment.strip():
            run_status["approval_comment"] = comment.strip()
        # Not clearing approval_comment_input here: Streamlit forbids
        # mutating a widget-bound session_state key after that widget has
        # already rendered in the same script run. It'll read stale on a
        # second approval round in the rare multi-round case -- acceptable,
        # and the user can just clear the box themselves.
        st.session_state.approval_event.set()
        st.rerun()


# -- completion summary -----------------------------------------------------------------


def _reset_for_new_run() -> None:
    """Clears run-tracking state so the page goes back to idle, ready for
    another task. Deliberately leaves the TASK text box and the browser
    verification checkbox untouched -- Streamlit forbids mutating a
    widget-bound session_state key after that widget has already rendered
    in the current script run (confirmed empirically), and for this demo
    leaving the previous task's text in the box is convenient anyway, since
    re-running the same canonical task is the common case."""
    st.session_state.task_id = None
    st.session_state.thread_id = None
    st.session_state.harness_thread = None
    st.session_state.approval_event = None
    st.session_state.approval_result = None
    st.session_state.observations = []
    st.session_state.status = "idle"
    st.session_state.final_answer = None
    st.session_state.observation_queue = None
    st.session_state.run_status = None


def render_completion(run_status: dict) -> None:
    status = run_status.get("status")

    if status == "complete":
        st.success(run_status.get("final_answer") or "Task completed.")
    elif status == "failed":
        st.error(run_status.get("error") or "Task failed.")
    else:
        return

    observations = st.session_state.get("observations", [])
    step_numbers = {obs["step"] for obs in observations}
    tokens = run_status.get("tokens") or {}
    duration = run_status.get("duration_s")

    col1, col2, col3 = st.columns(3)
    col1.metric("Steps", len(step_numbers))
    col2.metric("Tokens (in/out)", f"{tokens.get('input', 0)}/{tokens.get('output', 0)}")
    col3.metric("Duration", f"{duration:.1f}s" if duration is not None else "—")

    st.markdown(f"[View traces in Phoenix]({PHOENIX_URL})")

    if st.button("🔁 Run again"):
        _reset_for_new_run()
        st.rerun()


# -- evaluation results -------------------------------------------------------------------


def render_evaluation(run_status: dict) -> None:
    report = run_status.get("evaluation_report")
    if not report:
        return

    st.subheader("Evaluation Results")
    st.metric("Overall score", f"{report['overall_score'] * 100:.0f}%")
    st.caption(f"{report['passed_count']} passed / {report['failed_count']} failed")

    table_rows = [
        {
            "Evaluator": e["evaluator"],
            # ProgressColumn's format string doesn't rescale the underlying
            # value -- give it 0-100 directly so both the bar (via min/max)
            # and the "%.0f%%" label read correctly.
            "Score": max(0.0, min(1.0, e["score"])) * 100,
            "Passed": "✅" if e["passed"] else "❌",
            "Reason": e["reason"],
        }
        for e in report["evaluations"]
    ]
    st.dataframe(
        table_rows,
        hide_index=True,
        width="stretch",
        column_config={
            "Evaluator": st.column_config.TextColumn(width="medium"),
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f%%"),
            "Passed": st.column_config.TextColumn(width="small"),
            "Reason": st.column_config.TextColumn(width="large"),
        },
    )


# -- mock app subprocess (browser verification) -----------------------------------------


def _wait_for_mock_app_health(timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{MOCK_APP_URL}/health", timeout=1.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


def _start_mock_app() -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(ROOT / "src" / "ui" / "mock_app.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _stop_mock_app(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


# -- page -----------------------------------------------------------------------------


def render_header() -> None:
    st.markdown(
        f"""
        <div style="padding: 0.5rem 0 1rem 0;">
            <div style="font-size: 1.7rem; font-weight: 700;">{TALK_TITLE}</div>
            <div style="font-size: 1.05rem; color: #9CA3AF; font-style: italic;">{TALK_THESIS}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("---")


def main() -> None:
    st.set_page_config(
        page_title="AI Runtime Demo — Kicks Conference 2026",
        page_icon="🤖",
        layout="wide",
    )
    init_session_state()
    render_header()

    task_description, run_clicked, browser_verification = render_sidebar()

    if run_clicked:
        decision = asyncio.run(_route_task(task_description))
        routing_entry = {
            "step": 0,
            "type": "supervisor",
            "data": {"agent": decision.agent, "reason": decision.reason, "task": decision.task},
        }
        print(f"[supervisor] Routed to: {decision.agent} agent — {decision.reason!r}")

        if decision.agent == "unknown":
            st.session_state.observations = [routing_entry]
            st.session_state.harness_thread = None
            st.session_state.run_status = None
            st.error(f"No specialist agent available for this task: {decision.reason}")
        else:
            mock_app_started = True
            if browser_verification:
                with st.spinner("Starting mock login app for browser verification..."):
                    proc = _start_mock_app()
                    mock_app_started = _wait_for_mock_app_health(MOCK_APP_HEALTH_TIMEOUT_S)
                if mock_app_started:
                    st.session_state.mock_app_process = proc
                else:
                    _stop_mock_app(proc)
                    st.error("Browser verification requested, but mock_app.py never became healthy on :8001. Running without it.")
                    browser_verification = False

            task_id = asyncio.run(_create_task_record(task_description))
            st.session_state.task_id = task_id
            st.session_state.thread_id = task_id
            st.session_state.observations = [routing_entry]
            st.session_state.observation_queue = queue.Queue()
            st.session_state.approval_event = threading.Event()
            st.session_state.approval_result = None
            st.session_state.status = "running"
            st.session_state.final_answer = None
            st.session_state.run_status = new_run_status()

            thread = threading.Thread(
                target=run_harness_thread,
                args=(
                    task_description,
                    task_id,
                    st.session_state.observation_queue,
                    st.session_state.approval_event,
                    st.session_state.run_status,
                    browser_verification,
                ),
                daemon=True,
            )
            st.session_state.harness_thread = thread
            thread.start()
            st.rerun()

    drain_observation_queue()

    run_status = st.session_state.get("run_status")
    thread = st.session_state.get("harness_thread")

    # Once the run is fully done, the mock app has served its purpose for
    # this run -- tear it down so a later run without browser verification
    # doesn't leave a stray server bound to :8001.
    if run_status is not None and run_status.get("done") and st.session_state.get("mock_app_process") is not None:
        _stop_mock_app(st.session_state.mock_app_process)
        st.session_state.mock_app_process = None

    main_col, side_col = st.columns([2, 1])
    with main_col:
        render_trace()
        render_screenshot()
    with side_col:
        if run_status is not None:
            render_approval_gate(run_status)

    if run_status is not None:
        # mirror the shared dict's fields onto the flat, spec-named keys
        st.session_state.status = run_status.get("status", "idle")
        st.session_state.final_answer = run_status.get("final_answer")
        render_completion(run_status)
        render_evaluation(run_status)

    if thread is not None and thread.is_alive():
        time.sleep(0.5)
        st.rerun()


async def _create_task_record(task_description: str) -> str:
    memory = MemoryStore()
    await memory.init(str(DB_PATH))
    try:
        return await memory.create_task(task_description)
    finally:
        await memory.close()


async def _route_task(task_description: str) -> RoutingDecision:
    # A fresh A2AClient (and thus a fresh SupervisorAgent/OllamaClient) per
    # click -- routing is a single quick call on the main thread, not worth
    # persisting across reruns.
    return await A2AClient().route_task(task_description)


if __name__ == "__main__":
    main()
