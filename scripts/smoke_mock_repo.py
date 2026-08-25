"""Layer 2 smoke test: run pytest against mock_repo/tests and confirm the
expected mix of failing (buggy) and passing tests.

Run with: uv run python scripts/smoke_mock_repo.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOCK_REPO_TESTS = ROOT / "mock_repo" / "tests"

EXPECTED_STATUS = {
    "test_login.py": "failed",
    "test_token_validator.py": "failed",
    "test_user_repository.py": "passed",
}


def run_pytest(junit_path: Path) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(MOCK_REPO_TESTS), "-v", f"--junitxml={junit_path}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return result.stdout + result.stderr


def collect_results(junit_path: Path) -> dict[str, str]:
    tree = ET.parse(junit_path)
    per_file: dict[str, str] = {}
    for testcase in tree.getroot().iter("testcase"):
        classname = testcase.get("classname", "")
        filename = classname.rsplit(".", 1)[-1] + ".py"
        failed = testcase.find("failure") is not None or testcase.find("error") is not None
        status = "failed" if failed else "passed"
        if per_file.get(filename) != "failed":
            per_file[filename] = status
    return per_file


def main() -> int:
    with tempfile.TemporaryDirectory() as tmpdir:
        junit_path = Path(tmpdir) / "results.xml"
        output = run_pytest(junit_path)
        results = collect_results(junit_path)

    print(output)
    print("=" * 64)
    print(f"{'file':32s} {'expected':10s} {'actual':10s}")

    ok = True
    for filename, expected in EXPECTED_STATUS.items():
        actual = results.get(filename, "MISSING")
        if actual != expected:
            ok = False
        print(f"{filename:32s} {expected:10s} {actual:10s} {'OK' if actual == expected else 'MISMATCH'}")

    print("=" * 64)
    if ok:
        print("Mock repo smoke test PASSED (bug is present and traceable as expected)")
        return 0
    print("Mock repo smoke test FAILED (test results do not match expectations)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
