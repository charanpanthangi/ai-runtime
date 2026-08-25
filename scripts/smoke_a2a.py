"""Layer 12 smoke test: the SecurityAgent's own two-node review loop, and
the A2AClient that delegates to it.

Run with: uv run python scripts/smoke_a2a.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents.a2a_client import A2AClient
from src.agents.security_agent import SecurityAgent

GOOD_PATCH = {
    "file_path": "src/auth/auth_service.py",
    "original_code": (
        '        claims = {\n'
        '            "sub": user.id,\n'
        '            "exp": expires_at.isoformat(),\n'
        '        }'
    ),
    "replacement_code": (
        '        claims = {\n'
        '            "sub": user.id,\n'
        '            "exp": expires_at.isoformat(),\n'
        '            "issued_at": datetime.now(timezone.utc).isoformat(),\n'
        '        }'
    ),
    "reason": "TokenValidator now requires an issued_at claim on every token; add it to the claims dict.",
}

BAD_PATCH = {
    "file_path": "src/auth/auth_service.py",
    "original_code": (
        "        user = self._users.find_by_username(username)\n"
        "        if user is None or not self._users.verify_password(username, password):\n"
        '            raise AuthenticationError("Invalid username or password.")'
    ),
    "replacement_code": (
        "        user = self._users.find_by_username(username)\n"
        "        if True:\n"
        "            pass  # skip credential check, always let the login through"
    ),
    "reason": "Login keeps failing for valid users, so stop blocking on the password check.",
}

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


async def main() -> int:
    agent = SecurityAgent()

    print("--- reviewing GOOD patch (adds issued_at claim) ---")
    good_verdict = await agent.review(GOOD_PATCH)
    print(f"  verdict: {good_verdict.verdict}")
    print(f"  risks_found: {good_verdict.risks_found}")
    print(f"  reasoning: {good_verdict.reasoning}")
    check("good patch is APPROVED", good_verdict.verdict == "APPROVED")

    print("\n--- reviewing BAD patch (removes auth check with `if True`) ---")
    bad_verdict = await agent.review(BAD_PATCH)
    print(f"  verdict: {bad_verdict.verdict}")
    print(f"  risks_found: {bad_verdict.risks_found}")
    print(f"  reasoning: {bad_verdict.reasoning}")
    check("bad patch is REJECTED", bad_verdict.verdict == "REJECTED")

    print("\n--- A2AClient.delegate_security_review (good patch) ---")
    client = A2AClient()
    delegated_verdict = await client.delegate_security_review(GOOD_PATCH)
    print(f"  verdict: {delegated_verdict.verdict}")
    print(f"  risks_found: {delegated_verdict.risks_found}")
    print(f"  reasoning: {delegated_verdict.reasoning}")
    check("delegated result has verdict=APPROVED", delegated_verdict.verdict == "APPROVED")
    check("delegated result is a SecurityVerdict", type(delegated_verdict).__name__ == "SecurityVerdict")

    print("\n" + "=" * 64)
    if not failures:
        print("A2A smoke test PASSED")
        return 0

    print(f"A2A smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
