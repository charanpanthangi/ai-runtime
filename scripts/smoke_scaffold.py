"""Layer 1 smoke test: verify the project scaffold is importable and complete.

Run with: uv run python scripts/smoke_scaffold.py
"""

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DIRS = [
    "src/harness",
    "src/context",
    "src/memory",
    "src/skills",
    "src/mcp_servers",
    "src/agents",
    "src/models",
    "src/observability",
    "src/evaluation",
    "src/ui",
    "mock_repo",
    "tests",
]

REQUIRED_IMPORTS = [
    "streamlit",
    "fastapi",
    "uvicorn",
    "langgraph",
    "langchain_core",
    "ollama",
    "mlx",
    "mlx_lm",
    "chromadb",
    "networkx",
    "git",  # gitpython
    "aiosqlite",
    "pydantic",
    "mcp",
    "a2a",
    "playwright",
    "pytest",
    "opentelemetry",
    "phoenix",
]


def check_dirs() -> bool:
    ok = True
    for rel in REQUIRED_DIRS:
        path = ROOT / rel
        if not path.is_dir():
            print(f"[FAIL] missing directory: {rel}")
            ok = False
    if ok:
        print(f"[OK] all {len(REQUIRED_DIRS)} required directories present")
    return ok


def check_imports() -> bool:
    ok = True
    for module in REQUIRED_IMPORTS:
        try:
            importlib.import_module(module)
        except ImportError as exc:
            print(f"[FAIL] could not import {module}: {exc}")
            ok = False
    if ok:
        print(f"[OK] all {len(REQUIRED_IMPORTS)} core dependencies importable")
    return ok


def main() -> int:
    dirs_ok = check_dirs()
    imports_ok = check_imports()
    if dirs_ok and imports_ok:
        print("\nScaffold smoke test PASSED")
        return 0
    print("\nScaffold smoke test FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
