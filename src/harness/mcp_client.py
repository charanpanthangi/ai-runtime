"""Routes tool calls to MCP server modules directly via import.

All four servers are local Python modules in this prototype, so calls are
dispatched as plain function calls rather than going over the MCP stdio
transport -- the servers remain independently runnable as real MCP servers
(see src/mcp_servers/), this client just gives the harness one uniform,
introspectable entry point to them.
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from src.mcp_servers import (
    action_server,
    browser_server,
    knowledge_server,
    repository_server,
    testing_server,
)
from src.observability.tracer import mcp_attributes, start_span

_SERVERS = {
    "repo": repository_server,
    "testing": testing_server,
    "knowledge": knowledge_server,
    "action": action_server,
    "browser": browser_server,
}

_TOOL_NAMES = {
    "repo": ["read_file", "search_code", "list_files", "get_git_log", "get_issues"],
    "testing": ["run_tests", "run_single_test"],
    "knowledge": ["query_vector_store", "get_node_neighbors", "get_context_graph"],
    "action": ["propose_patch", "apply_patch", "restore_backup"],
    "browser": [
        "open_browser",
        "click_element",
        "fill_form",
        "submit_login",
        "get_page_text",
        "take_screenshot",
        "close_browser",
    ],
}


class MCPToolClient:
    """Uniform dispatcher for MCP server tool functions."""

    def call(self, server: str, tool: str, **kwargs):
        # Instrumented here, at the client call site, rather than inside the
        # MCP server modules themselves -- this is the single choke point
        # every harness node calls through (act, apply_action,
        # verify_browser, build_context), so the span naturally becomes a
        # child of whichever node span is currently open.
        with start_span("mcp.tool_call", mcp_attributes(server, tool, kwargs, success=True)) as span:
            try:
                module = _SERVERS.get(server)
                if module is None:
                    raise ValueError(f"Unknown MCP server '{server}'")
                if tool not in _TOOL_NAMES.get(server, []):
                    raise ValueError(f"Unknown tool '{tool}' on server '{server}'")
                return getattr(module, tool)(**kwargs)
            except Exception:
                span.set_attribute("mcp.success", False)
                raise

    def catalog(self) -> dict[str, dict]:
        """{tool_name: {server, params, description}}, introspected live from
        the actual tool functions so it can never drift from reality."""
        catalog: dict[str, dict] = {}
        for server, tool_names in _TOOL_NAMES.items():
            module = _SERVERS[server]
            for tool_name in tool_names:
                func = getattr(module, tool_name)
                params = list(inspect.signature(func).parameters)
                doc = (func.__doc__ or "").strip().splitlines()[0] if func.__doc__ else ""
                catalog[tool_name] = {"server": server, "params": params, "description": doc}
        return catalog
