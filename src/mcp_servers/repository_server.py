"""MCP server exposing read/search access to mock_repo/.

Run standalone: python src/mcp_servers/repository_server.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from mcp.server.fastmcp import FastMCP

from src.mcp_servers._repo_utils import MOCK_REPO, resolve_in_repo

mcp = FastMCP("repo")


@mcp.tool()
def read_file(path: str) -> str:
    """Read a file from mock_repo/. Rejects paths outside mock_repo/."""
    target = resolve_in_repo(path)
    if not target.is_file():
        raise FileNotFoundError(f"No such file: {path}")
    return target.read_text()


@mcp.tool()
def search_code(query: str, file_pattern: str = "*.py") -> list[dict]:
    """ripgrep-style search across mock_repo/src/. Returns [{file, line, text}]."""
    results: list[dict] = []
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    src_root = MOCK_REPO / "src"

    for file_path in sorted(src_root.rglob(file_pattern)):
        if not file_path.is_file():
            continue
        rel_path = file_path.relative_to(MOCK_REPO).as_posix()
        for lineno, line in enumerate(file_path.read_text().splitlines(), start=1):
            if pattern.search(line):
                results.append({"file": rel_path, "line": lineno, "text": line.strip()})

    return results


@mcp.tool()
def list_files(directory: str = "") -> list[str]:
    """List files under mock_repo/src/ or a subdirectory of it."""
    rel = f"src/{directory}" if directory else "src"
    base = resolve_in_repo(rel)
    if not base.is_dir():
        raise NotADirectoryError(f"No such directory: {rel}")
    return sorted(p.relative_to(MOCK_REPO).as_posix() for p in base.rglob("*") if p.is_file())


@mcp.tool()
def get_git_log() -> list[dict]:
    """Return parsed git_log.json entries."""
    return json.loads((MOCK_REPO / "git_log.json").read_text())


@mcp.tool()
def get_issues() -> list[dict]:
    """Return parsed issues.json entries."""
    return json.loads((MOCK_REPO / "issues.json").read_text())


if __name__ == "__main__":
    mcp.run()
