"""Shared path-safety helpers for MCP servers that operate on mock_repo/."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
MOCK_REPO = (PROJECT_ROOT / "mock_repo").resolve()


def resolve_in_repo(relative_path: str) -> Path:
    """Resolve relative_path against mock_repo/, rejecting anything that
    escapes it via '..', an absolute path, or a symlink."""
    candidate = (MOCK_REPO / relative_path).resolve()
    try:
        candidate.relative_to(MOCK_REPO)
    except ValueError:
        raise ValueError(f"Path '{relative_path}' is outside mock_repo/") from None
    return candidate
