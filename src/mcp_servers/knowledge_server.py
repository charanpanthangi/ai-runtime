"""MCP server exposing knowledge graph and vector store queries.

Run standalone: python src/mcp_servers/knowledge_server.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import networkx as nx
from mcp.server.fastmcp import FastMCP

from src.context.context_graph import (
    ContextGraphBuilder,
    ContextGraphSerializer,
)
from src.context.knowledge_graph import KnowledgeGraphStore
from src.context.vector_store import VectorStoreRetriever

KG_PATH = PROJECT_ROOT / "data" / "knowledge_graph.graphml"
VECTOR_STORE_DIR = PROJECT_ROOT / "data" / "vector_store"

mcp = FastMCP("knowledge")

_kg: nx.DiGraph | None = None
_collection = None


def _get_kg() -> nx.DiGraph:
    global _kg
    if _kg is None:
        _kg = KnowledgeGraphStore.load(str(KG_PATH))
    return _kg


def _get_collection():
    global _collection
    if _collection is None:
        _collection = VectorStoreRetriever.load(str(VECTOR_STORE_DIR))
    return _collection


def _resolve_node_id(kg: nx.DiGraph, node_name: str) -> str | None:
    if kg.has_node(node_name):
        return node_name
    for node_id, data in kg.nodes(data=True):
        if data.get("name") == node_name:
            return node_id
    return None


@mcp.tool()
def query_vector_store(query: str, n_results: int = 5) -> list[dict]:
    """Query the Chroma vector store. Returns [{text, metadata, distance}]."""
    return VectorStoreRetriever.query(_get_collection(), query, n_results=n_results)


@mcp.tool()
def get_node_neighbors(node_name: str, edge_type: str | None = None) -> list[dict]:
    """Return neighbors of a named KG node, optionally filtered by edge type.
    node_name may be a full node id or a bare name (e.g. "TokenValidator")."""
    kg = _get_kg()
    node_id = _resolve_node_id(kg, node_name)
    if node_id is None:
        raise ValueError(f"No KG node found matching '{node_name}'")

    neighbors: list[dict] = []
    for _, target, data in kg.out_edges(node_id, data=True):
        if edge_type and data.get("type") != edge_type:
            continue
        neighbors.append(
            {
                "node": target,
                "type": kg.nodes[target].get("type"),
                "edge_type": data.get("type"),
                "metadata": dict(kg.nodes[target]),
            }
        )
    for source, _, data in kg.in_edges(node_id, data=True):
        if edge_type and data.get("type") != edge_type:
            continue
        neighbors.append(
            {
                "node": source,
                "type": kg.nodes[source].get("type"),
                "edge_type": data.get("type"),
                "metadata": dict(kg.nodes[source]),
            }
        )
    return neighbors


@mcp.tool()
def get_context_graph(task: str) -> dict:
    """Build the task-focused context graph and return to_summary() + to_text()."""
    builder = ContextGraphBuilder(_get_kg(), VectorStoreRetriever, _get_collection())
    subgraph = builder.build(task)
    return {
        "summary": ContextGraphSerializer.to_summary(subgraph),
        "text": ContextGraphSerializer.to_text(subgraph),
    }


if __name__ == "__main__":
    mcp.run()
