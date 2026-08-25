"""Layer 3 smoke test: build the knowledge graph from mock_repo/, persist it,
reload it, and verify the expected nodes and call edges are present.

Run with: uv run python scripts/smoke_knowledge_graph.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.context.knowledge_graph import KnowledgeGraphBuilder, KnowledgeGraphStore

MOCK_REPO = ROOT / "mock_repo"
GRAPH_PATH = ROOT / "data" / "knowledge_graph.graphml"


def find_node(graph: nx.DiGraph, node_type: str, name: str) -> str | None:
    for node_id, data in graph.nodes(data=True):
        if data.get("type") == node_type and data.get("name") == name:
            return node_id
    return None


def find_function(graph: nx.DiGraph, class_name: str, func_name: str) -> str | None:
    for node_id, data in graph.nodes(data=True):
        if (
            data.get("type") == "FUNCTION"
            and data.get("name") == func_name
            and data.get("class_name") == class_name
        ):
            return node_id
    return None


def check(label: str, condition: bool, failures: list[str]) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def main() -> int:
    failures: list[str] = []

    print("Building knowledge graph from mock_repo/ ...")
    graph = KnowledgeGraphBuilder().build(str(MOCK_REPO))

    print(f"Saving to {GRAPH_PATH} ...")
    KnowledgeGraphStore.save(graph, str(GRAPH_PATH))

    print("Reloading from disk ...")
    reloaded = KnowledgeGraphStore.load(str(GRAPH_PATH))

    print("\n--- summary (built) ---")
    built_summary = KnowledgeGraphStore.summary(graph)
    print(json.dumps(built_summary, indent=2))

    print("\n--- summary (reloaded) ---")
    reloaded_summary = KnowledgeGraphStore.summary(reloaded)
    print(json.dumps(reloaded_summary, indent=2))

    print("\n--- round-trip check ---")
    check(
        "reloaded graph has same node/edge counts as built graph",
        built_summary["nodes_total"] == reloaded_summary["nodes_total"]
        and built_summary["edges_total"] == reloaded_summary["edges_total"],
        failures,
    )

    git_log = json.loads((MOCK_REPO / "git_log.json").read_text())
    issues = json.loads((MOCK_REPO / "issues.json").read_text())
    most_recent_commit_id = git_log[0]["commit"]
    open_issue_id = f"issue-{issues[0]['id']}"

    print("\n--- required nodes ---")
    check("CLASS LoginController exists", find_node(reloaded, "CLASS", "LoginController") is not None, failures)
    check("CLASS AuthService exists", find_node(reloaded, "CLASS", "AuthService") is not None, failures)
    check("CLASS TokenValidator exists", find_node(reloaded, "CLASS", "TokenValidator") is not None, failures)
    check("FILE token_validator.py exists", find_node(reloaded, "FILE", "token_validator.py") is not None, failures)
    check(f"COMMIT {most_recent_commit_id} (most recent) exists", reloaded.has_node(most_recent_commit_id), failures)
    check(f"ISSUE {open_issue_id} exists", reloaded.has_node(open_issue_id), failures)

    print("\n--- required call edges ---")
    login_login = find_function(reloaded, "LoginController", "login")
    auth_login = find_function(reloaded, "AuthService", "login")
    validator_validate = find_function(reloaded, "TokenValidator", "validate")

    check("LoginController.login node resolved", login_login is not None, failures)
    check("AuthService.login node resolved", auth_login is not None, failures)
    check("TokenValidator.validate node resolved", validator_validate is not None, failures)

    if login_login and auth_login:
        check(
            "LoginController.login -> calls -> AuthService.login",
            reloaded.has_edge(login_login, auth_login)
            and reloaded.edges[login_login, auth_login].get("type") == "calls",
            failures,
        )
    if auth_login and validator_validate:
        check(
            "AuthService.login -> calls -> TokenValidator.validate",
            reloaded.has_edge(auth_login, validator_validate)
            and reloaded.edges[auth_login, validator_validate].get("type") == "calls",
            failures,
        )

    print("\n" + "=" * 64)
    if not failures:
        print("Knowledge graph smoke test PASSED")
        return 0

    print(f"Knowledge graph smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
