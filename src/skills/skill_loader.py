"""Agent Skills: procedural knowledge loaded on demand from SKILL.md files,
rather than stuffed into the system prompt upfront.

System prompt -> who the agent is and how it behaves (static).
Skills        -> what the agent knows how to do for a specific task, loaded
                 only when the task calls for it.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_FRONTMATTER_DELIMITER = "---"


class SkillLoader:
    """Discovers, parses, selects, and formats SKILL.md files."""

    def __init__(self, skills_dir: str | Path | None = None) -> None:
        self.skills_dir = Path(skills_dir) if skills_dir else Path(__file__).resolve().parent

    def list_available(self) -> list[str]:
        return sorted(path.parent.name for path in self.skills_dir.glob("*/SKILL.md"))

    def load(self, skill_name: str) -> dict:
        path = self.skills_dir / skill_name / "SKILL.md"
        if not path.exists():
            raise FileNotFoundError(f"No SKILL.md found for skill '{skill_name}' at {path}")

        frontmatter_text, instructions = self._split_frontmatter(path.read_text())
        frontmatter = yaml.safe_load(frontmatter_text) or {}

        return {
            "name": frontmatter.get("name", skill_name),
            "description": frontmatter.get("description", ""),
            "triggers": self._as_list(frontmatter.get("triggers")),
            "mcp_tools": self._as_list(frontmatter.get("mcp_tools")),
            "steps": frontmatter.get("steps") or [],
            "output_schema": (frontmatter.get("output_schema") or "").strip(),
            "instructions": instructions.strip(),
        }

    def select(self, task_description: str) -> list[str]:
        text = task_description.lower()
        scored: list[tuple[str, int]] = []

        for name in self.list_available():
            skill = self.load(name)
            match_count = sum(
                1
                for trigger in skill["triggers"]
                if re.search(rf"\b{re.escape(trigger.lower())}\b", text)
            )
            if match_count > 0:
                scored.append((name, match_count))

        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return [name for name, _ in scored]

    def format_for_prompt(self, skill: dict) -> str:
        steps = "\n".join(f"  {i}. {step}" for i, step in enumerate(skill["steps"], start=1))
        tools = ", ".join(skill["mcp_tools"])

        return "\n".join(
            [
                f"SKILL: {skill['name']}",
                "STEPS:",
                steps,
                f"TOOLS: {tools}",
                f"OUTPUT: {skill['output_schema']}",
                _FRONTMATTER_DELIMITER,
                skill["instructions"],
            ]
        )

    @staticmethod
    def _split_frontmatter(raw: str) -> tuple[str, str]:
        if not raw.startswith(_FRONTMATTER_DELIMITER):
            raise ValueError("SKILL.md must start with YAML frontmatter delimited by '---'")
        parts = raw.split(_FRONTMATTER_DELIMITER, 2)
        if len(parts) < 3:
            raise ValueError("SKILL.md frontmatter is not properly closed with '---'")
        return parts[1], parts[2]

    @staticmethod
    def _as_list(value) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value]
        return [item.strip() for item in str(value).split(",") if item.strip()]
