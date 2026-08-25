"""SQLite-backed memory: what the agent has worked on across tasks, the
steps it took, and the resolutions that worked -- so it isn't starting from
zero on a similar future task.

Memory  -> everything the agent can remember across tasks (persistent).
Context -> what gets selected from memory + knowledge + vector store for
           one specific task (ephemeral, built fresh each time).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL,
    outcome TEXT,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS task_steps (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    step_index INTEGER NOT NULL,
    step_type TEXT NOT NULL,
    input TEXT,
    output TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resolutions (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    symptom TEXT NOT NULL,
    root_cause TEXT,
    fix_applied TEXT,
    files_changed TEXT,
    tests_passed INTEGER,
    human_comment TEXT,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _row_to_dict(row: aiosqlite.Row) -> dict:
    return dict(zip(row.keys(), row))


class MemoryStore:
    """Async SQLite store for task history, steps, and resolutions."""

    def __init__(self) -> None:
        self._db: aiosqlite.Connection | None = None

    async def init(self, db_path: str) -> None:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_SCHEMA)
        # CREATE TABLE IF NOT EXISTS above only handles a brand-new db file --
        # a db created before human_comment existed already has a resolutions
        # table without it, and executescript won't retroactively add a
        # column. ALTER TABLE ... ADD COLUMN is the standard idempotent
        # migration for that; SQLite has no "IF NOT EXISTS" for columns, so
        # the duplicate-column error (already migrated) is simply ignored.
        try:
            await self._db.execute("ALTER TABLE resolutions ADD COLUMN human_comment TEXT")
        except aiosqlite.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
        await self._db.commit()

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    async def create_task(self, description: str) -> str:
        task_id = str(uuid.uuid4())
        await self._db.execute(
            "INSERT INTO tasks (id, created_at, description, status, outcome, resolved_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, _now(), description, "in_progress", None, None),
        )
        await self._db.commit()
        return task_id

    async def update_task(self, task_id: str, status: str, outcome: str | None = None) -> None:
        resolved_at = _now() if status in ("completed", "failed") else None
        await self._db.execute(
            "UPDATE tasks SET status = ?, outcome = ?, resolved_at = ? WHERE id = ?",
            (status, outcome, resolved_at, task_id),
        )
        await self._db.commit()

    async def add_step(
        self, task_id: str, step_index: int, step_type: str, input: dict, output: dict
    ) -> str:
        step_id = str(uuid.uuid4())
        await self._db.execute(
            "INSERT INTO task_steps (id, task_id, step_index, step_type, input, output, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (step_id, task_id, step_index, step_type, json.dumps(input), json.dumps(output), _now()),
        )
        await self._db.commit()
        return step_id

    async def record_resolution(
        self,
        task_id: str,
        symptom: str,
        root_cause: str,
        fix_applied: str,
        files_changed: list[str],
        tests_passed: bool,
    ) -> str:
        resolution_id = str(uuid.uuid4())
        await self._db.execute(
            "INSERT INTO resolutions "
            "(id, task_id, symptom, root_cause, fix_applied, files_changed, tests_passed, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                resolution_id,
                task_id,
                symptom,
                root_cause,
                fix_applied,
                json.dumps(files_changed),
                int(tests_passed),
                _now(),
            ),
        )
        await self._db.commit()
        return resolution_id

    async def update_resolution_comment(self, task_id: str, comment: str) -> None:
        """Attach a human's approval-time comment to the resolution recorded
        for this task. Called separately from record_resolution() itself
        (which runs inside the harness's own save_outcome() node, with no
        access to anything the UI collected) -- the UI calls this after the
        run completes, once a resolution row is known to exist. A no-op if
        no resolution was recorded for this task (e.g. the patch never
        applied), since the UPDATE simply matches zero rows."""
        await self._db.execute(
            "UPDATE resolutions SET human_comment = ? WHERE task_id = ?", (comment, task_id)
        )
        await self._db.commit()

    async def get_task(self, task_id: str) -> dict | None:
        cursor = await self._db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = await cursor.fetchone()
        return _row_to_dict(row) if row else None

    async def get_steps(self, task_id: str) -> list[dict]:
        cursor = await self._db.execute(
            "SELECT * FROM task_steps WHERE task_id = ? ORDER BY step_index ASC", (task_id,)
        )
        rows = await cursor.fetchall()
        steps = []
        for row in rows:
            step = _row_to_dict(row)
            step["input"] = json.loads(step["input"]) if step["input"] is not None else None
            step["output"] = json.loads(step["output"]) if step["output"] is not None else None
            steps.append(step)
        return steps

    async def search_resolutions(self, symptom_keywords: str, limit: int = 5) -> list[dict]:
        pattern = f"%{symptom_keywords}%"
        cursor = await self._db.execute(
            "SELECT * FROM resolutions WHERE symptom LIKE ? OR root_cause LIKE ? "
            "ORDER BY created_at DESC LIMIT ?",
            (pattern, pattern, limit),
        )
        rows = await cursor.fetchall()
        resolutions = []
        for row in rows:
            resolution = _row_to_dict(row)
            resolution["files_changed"] = json.loads(resolution["files_changed"] or "[]")
            resolution["tests_passed"] = bool(resolution["tests_passed"])
            resolutions.append(resolution)
        return resolutions

    async def get_recent_tasks(self, limit: int = 10) -> list[dict]:
        cursor = await self._db.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        rows = await cursor.fetchall()
        return [_row_to_dict(row) for row in rows]
