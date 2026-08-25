"""Layer 4 smoke test: build the vector store from mock_repo/, run three
semantic queries, and verify each returns results from the expected source.

Run with: uv run python scripts/smoke_vector_store.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.context.vector_store import VectorStoreBuilder, VectorStoreRetriever

MOCK_REPO = ROOT / "mock_repo"
PERSIST_DIR = ROOT / "data" / "vector_store"


def print_results(label: str, results: list[dict]) -> None:
    print(f"\nQuery: {label!r}")
    for i, r in enumerate(results[:3], start=1):
        meta = r["metadata"]
        print(f"  {i}. distance={r['distance']:.4f} kind={meta.get('kind')} meta={meta}")
        preview = r["text"].strip().replace("\n", " ")[:100]
        print(f"     text: {preview}...")


def check(label: str, condition: bool, failures: list[str]) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def main() -> int:
    failures: list[str] = []

    print(f"Building vector store from {MOCK_REPO} ...")
    collection = VectorStoreBuilder().build(str(MOCK_REPO), str(PERSIST_DIR))
    print(f"Collection count: {collection.count()}")

    print(f"\nReloading from {PERSIST_DIR} ...")
    reloaded = VectorStoreRetriever.load(str(PERSIST_DIR))
    print(f"Reloaded collection count: {reloaded.count()}")

    queries = {
        "login authentication failing": "login authentication failing",
        "token validation issued_at": "token validation issued_at",
        "recent commit breaking change": "recent commit breaking change",
    }

    results_by_query = {}
    for label, text in queries.items():
        results = VectorStoreRetriever.query(reloaded, text, n_results=10)
        results_by_query[label] = results
        print_results(label, results)

    print("\n--- assertions ---")

    q1 = results_by_query["login authentication failing"]
    check(
        "query 1 returns a result from login_controller.py or auth_service.py",
        any(
            r["metadata"].get("kind") == "code"
            and r["metadata"].get("file_path") in ("src/auth/login_controller.py", "src/auth/auth_service.py")
            for r in q1
        ),
        failures,
    )

    q2 = results_by_query["token validation issued_at"]
    check(
        "query 2 returns a result from token_validator.py",
        any(
            r["metadata"].get("kind") == "code" and r["metadata"].get("file_path") == "src/auth/token_validator.py"
            for r in q2
        ),
        failures,
    )

    q3 = results_by_query["recent commit breaking change"]
    check(
        "query 3 returns a result from a git_log commit entry",
        any(r["metadata"].get("kind") == "commit" for r in q3),
        failures,
    )

    print("\n" + "=" * 64)
    if not failures:
        print("Vector store smoke test PASSED")
        return 0

    print(f"Vector store smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
