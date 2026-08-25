"""MCP server exposing patch proposal/application against mock_repo/.

Applying a patch is gated: apply_patch() requires approved=True exactly.
propose_patch() only validates and previews -- it never touches disk.

Run standalone: python src/mcp_servers/action_server.py
"""

from __future__ import annotations

import difflib
import shutil
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from mcp.server.fastmcp import FastMCP

from src.mcp_servers._repo_utils import PROJECT_ROOT, resolve_in_repo

BACKUPS_DIR = PROJECT_ROOT / "data" / "backups"

mcp = FastMCP("action")


def _make_diff(file_path: str, current_text: str, original: str, replacement: str) -> str:
    after_text = current_text.replace(original, replacement, 1)
    return "".join(
        difflib.unified_diff(
            current_text.splitlines(keepends=True),
            after_text.splitlines(keepends=True),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
        )
    )


def _backup_filename(file_path: str) -> str:
    safe_name = file_path.replace("/", "__")
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    token = uuid.uuid4().hex[:8]
    return f"{safe_name}~{timestamp}~{token}.bak"


def _original_relative_path_from_backup(backup_filename: str) -> str:
    return backup_filename.split("~", 1)[0].replace("__", "/")


@mcp.tool()
def propose_patch(file_path: str, original: str, replacement: str, reason: str) -> dict:
    """Validate a proposed change against mock_repo/ and preview it as a
    unified diff. Does NOT apply anything -- only validates and previews."""
    target = resolve_in_repo(file_path)
    if not target.is_file():
        return {"valid": False, "patch_preview": "", "reason": f"File not found: {file_path}"}

    current_text = target.read_text()
    if original not in current_text:
        return {
            "valid": False,
            "patch_preview": "",
            "reason": "Original text not found in file; cannot generate a precise patch.",
        }

    diff = _make_diff(file_path, current_text, original, replacement)
    return {"valid": True, "patch_preview": diff, "reason": reason}


@mcp.tool()
def apply_patch(file_path: str, original: str, replacement: str, approved: bool) -> dict:
    """Apply a previously-proposed change. Requires approved is True exactly
    -- passing any other truthy value (1, "yes", ...) is rejected."""
    if approved is not True:
        raise PermissionError("Patch not approved: apply_patch requires approved=True.")

    target = resolve_in_repo(file_path)
    if not target.is_file():
        raise FileNotFoundError(f"No such file: {file_path}")

    current_text = target.read_text()
    if original not in current_text:
        raise ValueError("Original text not found in file; refusing to apply patch.")

    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUPS_DIR / _backup_filename(file_path)
    shutil.copy2(target, backup_path)

    target.write_text(current_text.replace(original, replacement, 1))

    return {
        "success": True,
        "file_path": file_path,
        "backup_path": str(backup_path.relative_to(PROJECT_ROOT)),
    }


@mcp.tool()
def restore_backup(backup_path: str) -> dict:
    """Restore a file from a backup in data/backups/."""
    backup_full = (PROJECT_ROOT / backup_path).resolve()
    try:
        backup_full.relative_to(BACKUPS_DIR.resolve())
    except ValueError:
        raise ValueError(f"'{backup_path}' is not a backup under data/backups/") from None
    if not backup_full.is_file():
        raise FileNotFoundError(f"No such backup: {backup_path}")

    original_relative_path = _original_relative_path_from_backup(backup_full.name)
    target = resolve_in_repo(original_relative_path)
    shutil.copy2(backup_full, target)

    return {"success": True, "file_path": original_relative_path, "restored_from": backup_path}


if __name__ == "__main__":
    mcp.run()
