"""Layer 14 smoke test: computer use via Playwright, exposed through MCP.

Starts the mock login web app (src/ui/mock_app.py) in its own subprocess,
then drives it through a real headless browser via browser_server.py's MCP
tools -- once against the broken bug (expect 401), once after manually
patching mock_repo (expect 200), confirming the same running process
reflects the file change without a restart (see mock_app.py's per-request
importlib.reload()).

Run with: uv run python scripts/smoke_browser.py
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx

from src.harness.mcp_client import MCPToolClient

MOCK_APP_URL = "http://127.0.0.1:8001"
AUTH_SERVICE_PATH = ROOT / "mock_repo" / "src" / "auth" / "auth_service.py"
HEALTH_TIMEOUT_S = 15

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def wait_for_health(timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{MOCK_APP_URL}/health", timeout=1.0)
            if resp.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


def apply_fix() -> str:
    """Add the missing 'issued_at' claim, matching the real bug fix. Returns
    the original file content so the caller can restore it exactly."""
    original = AUTH_SERVICE_PATH.read_text()
    buggy_block = (
        '        # BUG: this claims dict does not include "issued_at". TokenValidator\n'
        "        # now requires that claim (see token_validator.py), so the\n"
        "        # self-check below raises TokenValidationError for every login.\n"
        "        claims = {\n"
        '            "sub": user.id,\n'
        '            "exp": expires_at.isoformat(),\n'
        "        }\n"
    )
    fixed_block = (
        "        claims = {\n"
        '            "sub": user.id,\n'
        '            "exp": expires_at.isoformat(),\n'
        '            "issued_at": datetime.now(timezone.utc).isoformat(),\n'
        "        }\n"
    )
    if buggy_block not in original:
        raise RuntimeError("Expected buggy claims block not found in auth_service.py -- has it already been patched?")
    AUTH_SERVICE_PATH.write_text(original.replace(buggy_block, fixed_block))
    return original


def restore(original: str) -> None:
    AUTH_SERVICE_PATH.write_text(original)


def main() -> int:
    mcp = MCPToolClient()
    original_auth_service = AUTH_SERVICE_PATH.read_text()

    print(f"Starting mock_app.py subprocess on {MOCK_APP_URL} ...")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "src" / "ui" / "mock_app.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    try:
        healthy = wait_for_health(HEALTH_TIMEOUT_S)
        check("mock_app.py became healthy", healthy)
        if not healthy:
            raise RuntimeError("mock_app.py never responded on /health")

        mcp.call("browser", "open_browser", url=MOCK_APP_URL)

        print("\n--- broken state (bug present) ---")
        broken_result = mcp.call("browser", "submit_login", username="testuser", password="testpass")
        print(f"  status_code: {broken_result.get('status_code')}")
        check("broken state returns 401", broken_result.get("status_code") == 401)

        print("\n--- applying fix to mock_repo (no subprocess restart) ---")
        apply_fix()

        fixed_result = mcp.call("browser", "submit_login", username="testuser", password="testpass")
        print(f"  status_code: {fixed_result.get('status_code')}")
        check("fixed state returns 200 (same running process)", fixed_result.get("status_code") == 200)

        screenshot_result = mcp.call("browser", "take_screenshot")
        screenshot_path = Path(screenshot_result.get("path", ""))
        check("take_screenshot reports success", screenshot_result.get("success") is True)
        check(f"screenshot file exists at {screenshot_path}", screenshot_path.is_file())

        mcp.call("browser", "close_browser")

    finally:
        restore(original_auth_service)
        print("\nRestored mock_repo/src/auth/auth_service.py to its broken state.")

        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        print("Stopped mock_app.py subprocess.")

    print("\n" + "=" * 64)
    if not failures:
        print("Browser smoke test PASSED")
        return 0

    print(f"Browser smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
