"""MCP server exposing pytest execution against mock_repo/tests/.

Run standalone: python src/mcp_servers/testing_server.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from mcp.server.fastmcp import FastMCP

from src.mcp_servers._repo_utils import (
    MOCK_REPO,
    PROJECT_ROOT,
    resolve_in_repo,
)

mcp = FastMCP("testing")


def _run_pytest(args: list[str]) -> dict:
    with tempfile.TemporaryDirectory() as tmpdir:
        junit_path = Path(tmpdir) / "results.xml"
        result = subprocess.run(
            [sys.executable, "-m", "pytest", *args, f"--junitxml={junit_path}"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        passed = failed = errors = 0
        test_results: list[dict] = []

        if junit_path.exists():
            tree = ET.parse(junit_path)
            for testcase in tree.getroot().iter("testcase"):
                name = f"{testcase.get('classname', '')}::{testcase.get('name', '')}"
                failure = testcase.find("failure")
                error = testcase.find("error")
                if failure is not None:
                    status, message = "failed", failure.get("message", "")
                    failed += 1
                elif error is not None:
                    status, message = "error", error.get("message", "")
                    errors += 1
                else:
                    status, message = "passed", ""
                    passed += 1
                test_results.append({"name": name, "status": status, "message": message})

        return {
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "output": result.stdout + result.stderr,
            "test_results": test_results,
        }


def _strip_redundant_mock_repo_prefix(test_path: str) -> str:
    """test_path is already anchored at mock_repo/ (see resolve_in_repo) --
    a caller that redundantly includes a leading "mock_repo/" would
    otherwise double-nest and match nothing. Strip it defensively."""
    for prefix in ("mock_repo/", "./mock_repo/"):
        if test_path.startswith(prefix):
            return test_path[len(prefix) :] or "."
    return test_path


@mcp.tool()
def run_tests(test_path: str = "tests/", verbose: bool = False) -> dict:
    """Run pytest on mock_repo/tests/ or a specific test file within mock_repo/."""
    target = resolve_in_repo(_strip_redundant_mock_repo_prefix(test_path))
    args = [str(target)]
    if verbose:
        args.append("-v")
    return _run_pytest(args)


@mcp.tool()
def run_single_test(test_name: str) -> dict:
    """Run one test by name (pytest -k) within mock_repo/tests/."""
    return _run_pytest([str(MOCK_REPO / "tests"), "-k", test_name])


if __name__ == "__main__":
    mcp.run()
