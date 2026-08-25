"""Layer 17 smoke test: a programmatic end-to-end run exercising every
layer together, without a browser -- the closest thing to "run the real
demo" that can run unattended in CI.

Starts mock_app.py, resets mock_repo to its broken state, runs the full
harness (auto-approve, browser_verification=True) against the live Ollama
model, and asserts on the result: completion, evaluation score, mock_repo's
actual test outcome, and the screenshot file. Phoenix is checked for an
exported trace if it happens to be running, but is not required -- see
Layer 15's tracer.py, which is designed to degrade gracefully without it.

A note on reliability, in addition to smoke_harness.py's own documented
~2/3 convergence rate: even on a run that fully converges (patch proposed,
approved, applied, mock_repo genuinely fixed -- 5 passed, 0 failed),
qwen2.5-coder:7b consistently writes a terse final answer for reflect()'s
summary field when tests cleanly pass -- observed verbatim as "All tests
passed successfully." (32 chars) across every converged run seen in
testing. evaluators.task_completion() requires > 50 chars (an exact,
deliberate spec requirement -- not a bug in the evaluator), so this one
check fails on an otherwise fully-correct run more often than the raw
convergence rate alone would suggest. This is a real, characterized model
behavior, not flakiness to paper over -- if you want it to stop tripping,
the fix belongs in reflect()'s prompt (nodes.py), asking for a more
descriptive summary, not in loosening the evaluator's threshold.

Run with: uv run python scripts/smoke_e2e.py
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import asyncio

import httpx

from src.agents.a2a_client import A2AClient
from src.harness.mcp_client import MCPToolClient
from src.harness.runner import run_harness
from src.memory.memory_store import MemoryStore
from src.models.ollama_client import OllamaClient
from src.skills.skill_loader import SkillLoader

TASK_DESCRIPTION = "Login started failing after yesterday's change. Find the cause and fix it."
MOCK_APP_URL = "http://127.0.0.1:8001"
MOCK_APP_HEALTH_TIMEOUT_S = 15
PHOENIX_URL = "http://localhost:6006"
SCREENSHOT_PATH = ROOT / "data" / "screenshots" / "latest.png"
AUTH_SERVICE_PATH = ROOT / "mock_repo" / "src" / "auth" / "auth_service.py"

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

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def reset_mock_repo() -> None:
    AUTH_SERVICE_PATH.write_text(_CANONICAL_BROKEN_AUTH_SERVICE_PY)


def wait_for_mock_app_health(timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{MOCK_APP_URL}/health", timeout=1.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


def check_phoenix_trace_exported() -> str:
    """Best-effort: only meaningful if Phoenix happens to be running --
    skips gracefully (not a failure) if it isn't, per the layer spec."""
    try:
        projects = httpx.get(f"{PHOENIX_URL}/v1/projects", timeout=2.0).json()["data"]
        default_project = next((p for p in projects if p["name"] == "default"), None)
        if default_project is None:
            return "skipped (no default project yet)"
        spans = httpx.get(f"{PHOENIX_URL}/v1/projects/{default_project['id']}/spans?limit=1", timeout=2.0).json()[
            "data"
        ]
        return f"found {len(spans)} span(s)" if spans else "skipped (no spans found)"
    except httpx.HTTPError:
        return "skipped (Phoenix not running)"


async def main() -> int:
    print("--- 1. starting mock_app.py ---")
    # Popen() itself doesn't block (only .wait()/.communicate() would) --
    # spawning the subprocess here is fine inside an async function; this
    # matches the identical pattern in scripts/smoke_browser.py.
    mock_app_proc = subprocess.Popen(  # noqa: ASYNC220
        [sys.executable, str(ROOT / "src" / "ui" / "mock_app.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    run_started = time.monotonic()

    try:
        healthy = wait_for_mock_app_health(MOCK_APP_HEALTH_TIMEOUT_S)
        check("mock_app.py became healthy", healthy)
        if not healthy:
            raise RuntimeError("mock_app.py never responded on /health")

        print("\n--- 2. resetting mock_repo to broken state ---")
        reset_mock_repo()

        print("\n--- 3. running the full harness (auto-approve, browser_verification=True) ---")
        memory = MemoryStore()
        await memory.init(str(ROOT / "data" / "memory.db"))
        ollama = OllamaClient()
        mcp_client = MCPToolClient()
        skill_loader = SkillLoader()
        a2a_client = A2AClient()

        task_id = await memory.create_task(TASK_DESCRIPTION)
        config = {
            "configurable": {
                "thread_id": task_id,
                "memory_store": memory,
                "ollama_client": ollama,
                "mcp_client": mcp_client,
                "skill_loader": skill_loader,
                "a2a_client": a2a_client,
                "browser_verification": True,
            },
            "recursion_limit": 100,
        }

        harness_started = time.monotonic()
        try:
            result = await run_harness(TASK_DESCRIPTION, config)
        finally:
            await memory.close()
        harness_duration_s = time.monotonic() - harness_started

        print("\n--- assertions ---")
        check(f"status == 'complete' (got {result.get('status')!r})", result.get("status") == "complete")
        check("final_answer is not None", result.get("final_answer") is not None)

        report = result.get("evaluation_report") or {}
        overall_score = report.get("overall_score", 0.0)
        check(f"evaluation_report.overall_score >= 0.7 (got {overall_score:.2f})", overall_score >= 0.7)

        evaluations = report.get("evaluations", [])
        critical_failures = [e["evaluator"] for e in evaluations if not e["passed"]]
        check(
            f"evaluation_report has no critical failures (failed: {critical_failures or 'none'})",
            report.get("passed", False) or len(critical_failures) == 0,
        )

        print("\n--- 8. verifying mock_repo tests now pass ---")
        mcp_client_for_check = MCPToolClient()
        test_result = mcp_client_for_check.call("testing", "run_tests")
        check(
            f"mock_repo tests: 5 passed, 0 failed (got passed={test_result.get('passed')}, failed={test_result.get('failed')})",
            test_result.get("passed") == 5 and test_result.get("failed") == 0,
        )

        print("\n--- 9. verifying screenshot ---")
        check(f"screenshot exists at {SCREENSHOT_PATH}", SCREENSHOT_PATH.is_file())

        print("\n--- 10. checking Phoenix for an exported trace ---")
        phoenix_status = check_phoenix_trace_exported()
        print(f"  Phoenix trace check: {phoenix_status}")

        print("\n--- summary ---")
        print("  layers exercised: 2 (mock repo) / 3-5 (knowledge+context) / 6 (memory) / 7 (skills) /")
        print("                    8-9 (MCP+Ollama) / 10 (harness) / 12 (security review) /")
        print("                    14 (browser verification) / 15 (observability) / 16 (evaluation)")
        print(f"  overall evaluation score: {overall_score:.2f}")
        print(f"  harness duration: {harness_duration_s:.1f}s")
        print(f"  total e2e duration: {time.monotonic() - run_started:.1f}s")

    finally:
        print("\n--- 11. restoring mock_repo to broken state ---")
        reset_mock_repo()

        print("--- 12. shutting down mock_app.py ---")
        mock_app_proc.terminate()
        try:
            mock_app_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            mock_app_proc.kill()
            mock_app_proc.wait(timeout=5)

    print("\n" + "=" * 64)
    if not failures:
        print("End-to-end smoke test PASSED")
        return 0

    print(f"End-to-end smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
