"""Layer 7 smoke test: list, load, select, and format all agent skills.

Run with: uv run python scripts/smoke_skills.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.skills.skill_loader import SkillLoader

EXPECTED_SKILLS = ["bug_diagnosis", "patch_generation", "security_review", "verification"]


def check(label: str, condition: bool, failures: list[str]) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def main() -> int:
    failures: list[str] = []
    loader = SkillLoader()

    print("--- list_available ---")
    available = loader.list_available()
    print(f"  {available}")
    for name in EXPECTED_SKILLS:
        check(f"'{name}' is present", name in available, failures)

    print("\n--- load each skill ---")
    loaded = {}
    for name in EXPECTED_SKILLS:
        skill = loader.load(name)
        loaded[name] = skill
        print(f"  {name}: {list(skill.keys())}")
        check(f"{name}.name populated", bool(skill["name"]), failures)
        check(f"{name}.description populated", bool(skill["description"]), failures)
        check(f"{name}.triggers populated", bool(skill["triggers"]), failures)
        check(f"{name}.steps populated", bool(skill["steps"]), failures)
        check(f"{name}.mcp_tools populated", bool(skill["mcp_tools"]), failures)
        check(f"{name}.output_schema populated", bool(skill["output_schema"]), failures)

    print("\n--- select() ---")
    query1 = "login failing after recent commit, need to diagnose the bug"
    selected1 = loader.select(query1)
    print(f"  select({query1!r}) -> {selected1}")
    check("bug_diagnosis returned first for diagnosis query", bool(selected1) and selected1[0] == "bug_diagnosis", failures)

    query2 = "apply a fix to auth_service.py"
    selected2 = loader.select(query2)
    print(f"  select({query2!r}) -> {selected2}")
    check("patch_generation returned for fix-application query", "patch_generation" in selected2, failures)

    print("\n--- format_for_prompt(bug_diagnosis) ---")
    formatted = loader.format_for_prompt(loaded["bug_diagnosis"])
    print(formatted)

    print("\n--- assertions on formatted output ---")
    check("contains 'SKILL:' header", "SKILL:" in formatted, failures)
    check("contains 'STEPS:' header", "STEPS:" in formatted, failures)
    check("contains 'TOOLS:' header", "TOOLS:" in formatted, failures)
    check("contains 'OUTPUT:' header", "OUTPUT:" in formatted, failures)

    print("\n" + "=" * 64)
    if not failures:
        print("Skills smoke test PASSED")
        return 0

    print(f"Skills smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
