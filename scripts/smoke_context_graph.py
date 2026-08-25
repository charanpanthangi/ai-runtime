"""Layer 5 smoke test: build a task-focused context graph from the
persisted knowledge graph + vector store, render it, and verify the
expected nodes survive seeding, expansion, and trimming.

Run with: uv run python scripts/smoke_context_graph.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.context.context_graph import (
    ContextGraphBuilder,
    ContextGraphSerializer,
)
from src.context.knowledge_graph import KnowledgeGraphStore
from src.context.vector_store import VectorStoreRetriever

MOCK_REPO = ROOT / "mock_repo"
KG_PATH = ROOT / "data" / "knowledge_graph.graphml"
VECTOR_STORE_DIR = ROOT / "data" / "vector_store"

TASK = "login started failing after yesterday's change, find the cause"


def check(label: str, condition: bool, failures: list[str]) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def main() -> int:
    failures: list[str] = []

    print(f"Loading knowledge graph from {KG_PATH} ...")
    kg = KnowledgeGraphStore.load(str(KG_PATH))
    print(f"  {kg.number_of_nodes()} nodes, {kg.number_of_edges()} edges")

    print(f"Loading vector store from {VECTOR_STORE_DIR} ...")
    collection = VectorStoreRetriever.load(str(VECTOR_STORE_DIR))
    print(f"  {collection.count()} chunks")

    print(f"\nBuilding context graph for task: {TASK!r}")
    builder = ContextGraphBuilder(kg, VectorStoreRetriever, collection)
    subgraph = builder.build(TASK, max_nodes=20)

    print("\n" + "=" * 64)
    print(ContextGraphSerializer.to_text(subgraph))

    summary = ContextGraphSerializer.to_summary(subgraph)
    print("\n" + "=" * 64)
    print("SUMMARY:")
    print(json.dumps(summary, indent=2))

    git_log = json.loads((MOCK_REPO / "git_log.json").read_text())
    issues = json.loads((MOCK_REPO / "issues.json").read_text())
    most_recent_commit_id = git_log[0]["commit"]
    open_issue_id = f"issue-{issues[0]['id']}"

    print("\n" + "=" * 64)
    print("--- assertions ---")

    check(
        "subgraph contains TokenValidator (class or a method under it)",
        any(
            data.get("name") == "TokenValidator" or data.get("class_name") == "TokenValidator"
            for _, data in subgraph.nodes(data=True)
        ),
        failures,
    )
    check(
        f"subgraph contains the most recent commit ({most_recent_commit_id})",
        subgraph.has_node(most_recent_commit_id),
        failures,
    )
    check(f"subgraph contains the open issue ({open_issue_id})", subgraph.has_node(open_issue_id), failures)
    check(f"node count <= 20 (got {subgraph.number_of_nodes()})", subgraph.number_of_nodes() <= 20, failures)

    print("\n" + "=" * 64)
    if not failures:
        print("Context graph smoke test PASSED")
        return 0

    print(f"Context graph smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
