"""Layer 8 smoke test: call each MCP server's tool functions directly
(bypassing MCP stdio transport, which needs a running server process).

Run with: uv run python scripts/smoke_mcp_servers.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.mcp_servers.action_server import apply_patch, propose_patch
from src.mcp_servers.knowledge_server import (
    get_context_graph,
    get_node_neighbors,
    query_vector_store,
)
from src.mcp_servers.repository_server import (
    get_git_log,
    list_files,
    read_file,
    search_code,
)
from src.mcp_servers.testing_server import run_tests

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def section(title: str) -> None:
    print(f"\n--- {title} ---")


def main() -> int:
    section("repository_server")

    content = read_file("src/auth/auth_service.py")
    print(f"  read_file: {len(content)} chars")
    check("read_file returns non-empty content", len(content) > 0)
    check("read_file content mentions AuthService", "class AuthService" in content)

    search_results = search_code("issued_at")
    print(f"  search_code('issued_at'): {len(search_results)} hits")
    for r in search_results[:5]:
        print(f"    {r['file']}:{r['line']}  {r['text']}")
    check("search_code finds 'issued_at' hits", len(search_results) > 0)
    check(
        "search_code hits include token_validator.py",
        any(r["file"] == "src/auth/token_validator.py" for r in search_results),
    )

    files = list_files("auth")
    print(f"  list_files('auth'): {files}")
    check("list_files('auth') includes auth_service.py", "src/auth/auth_service.py" in files)

    git_log = get_git_log()
    print(f"  get_git_log: {len(git_log)} commits, most recent = {git_log[0]['commit']}")
    check("get_git_log returns 5 commits", len(git_log) == 5)

    section("testing_server")

    test_result = run_tests()
    print(f"  run_tests(): passed={test_result['passed']} failed={test_result['failed']} errors={test_result['errors']}")
    for t in test_result["test_results"]:
        print(f"    [{t['status']}] {t['name']}")
    check(
        "run_tests matches Layer 2 expectations (2 failed, 3 passed)",
        test_result["passed"] == 3 and test_result["failed"] == 2,
    )

    section("knowledge_server")

    vector_hits = query_vector_store("token validation")
    print(f"  query_vector_store('token validation'): {len(vector_hits)} hits")
    for h in vector_hits[:3]:
        print(f"    distance={h['distance']:.4f} kind={h['metadata'].get('kind')}")
    check("query_vector_store returns results", len(vector_hits) > 0)

    neighbors = get_node_neighbors("TokenValidator")
    print(f"  get_node_neighbors('TokenValidator'): {len(neighbors)} neighbors")
    for n in neighbors[:5]:
        print(f"    {n['edge_type']} -> {n['node']} ({n['type']})")
    check("get_node_neighbors('TokenValidator') returns neighbors", len(neighbors) > 0)

    context = get_context_graph("login started failing after yesterday's change, find the cause")
    print(f"  get_context_graph: node_count={context['summary']['node_count']}")
    check("get_context_graph returns a summary", "node_count" in context["summary"])
    check("get_context_graph returns rendered text", len(context["text"]) > 0)

    section("action_server")

    original_snippet = '        claims = {\n            "sub": user.id,\n            "exp": expires_at.isoformat(),\n        }'
    replacement_snippet = (
        '        claims = {\n            "sub": user.id,\n            "exp": expires_at.isoformat(),\n'
        '            "issued_at": datetime.now(timezone.utc).isoformat(),\n        }'
    )

    proposal = propose_patch(
        "src/auth/auth_service.py",
        original_snippet,
        replacement_snippet,
        reason="Add issued_at claim so TokenValidator accepts freshly issued tokens.",
    )
    print(f"  propose_patch: valid={proposal['valid']}")
    print("  patch_preview:")
    for line in proposal["patch_preview"].splitlines():
        print(f"    {line}")
    check("propose_patch marks the change valid", proposal["valid"] is True)
    check("propose_patch preview looks like a unified diff", proposal["patch_preview"].startswith("---"))
    check("propose_patch preview contains a hunk header", "@@" in proposal["patch_preview"])

    try:
        apply_patch("src/auth/auth_service.py", original_snippet, replacement_snippet, approved=False)
        check("apply_patch(approved=False) raises PermissionError", False)
    except PermissionError:
        check("apply_patch(approved=False) raises PermissionError", True)

    print("\n" + "=" * 64)
    if not failures:
        print("MCP servers smoke test PASSED")
        return 0

    print(f"MCP servers smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
