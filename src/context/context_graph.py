"""Runtime context graph: given a natural-language task, extract the small
subgraph of the knowledge graph (Layer 3) that's actually relevant to it,
seeded by semantic search over the vector store (Layer 4).

Knowledge graph -> everything the system knows about the repo (persistent).
Context graph   -> the minimal subgraph relevant to *this* task (built at
                    query time, discarded after use).
"""

from __future__ import annotations

from collections import Counter

import networkx as nx

from src.context.vector_store import VectorStoreRetriever

_CHANGE_KEYWORDS = ("feat", "fix", "breaking")


class ContextGraphBuilder:
    """Builds a task-focused subgraph from the full knowledge graph."""

    def __init__(self, kg: nx.DiGraph, retriever: VectorStoreRetriever, collection) -> None:
        self.kg = kg
        self.retriever = retriever
        self.collection = collection

    def build(self, task: str, max_nodes: int = 20) -> nx.DiGraph:
        # Step 1 + 2: vector seed -> KG anchors
        anchors = self._resolve_anchors(task)
        selected: set[str] = set(anchors)

        # Step 3: 1-hop expansion (both directions) from each anchor
        for node in anchors:
            selected.update(self.kg.successors(node))
            selected.update(self.kg.predecessors(node))

        # Step 4: pull in any COMMIT/ISSUE node within 2 hops of an anchor.
        # A function/class's own file is definitional metadata (stored
        # directly on the node), not a graph hop -- so a commit that only
        # touches the *file* a newly-expanded function lives in should still
        # count as "close", even though walking FUNCTION -> CLASS -> FILE in
        # the graph itself would take 2 hops on its own. We seed the hop
        # search from every selected node's file to capture that.
        seeds = set(selected)
        for node in list(selected):
            file_node = self._file_of(node)
            if file_node and self.kg.has_node(file_node):
                seeds.add(file_node)
                selected.add(file_node)

        undirected = self.kg.to_undirected(as_view=True)
        pulled_in: set[str] = set()
        for seed in seeds:
            lengths = nx.single_source_shortest_path_length(undirected, seed, cutoff=2)
            for node in lengths:
                if node not in selected and self.kg.nodes[node].get("type") in ("COMMIT", "ISSUE"):
                    pulled_in.add(node)
        selected |= pulled_in

        # Keep the file(s) each pulled-in commit/issue actually connects to,
        # so trimming can't strand it as an edge-less node with no visible
        # reason for being there.
        pullin_context: set[str] = set()
        for node in pulled_in:
            pullin_context.update(self.kg.successors(node))
        selected |= pullin_context

        # Step 5: trim to max_nodes. Anchors and step-4 pull-ins are the
        # explicit evidence this graph exists to surface, so they're never
        # trimmed; everything else competes for the remaining budget by
        # distance from the anchors, then by degree (well-connected nodes
        # first).
        if len(selected) > max_nodes:
            selected = self._trim(selected, anchors, pulled_in | pullin_context, max_nodes)

        # Step 6: return the subgraph
        subgraph = self.kg.subgraph(selected).copy()
        subgraph.graph["anchors"] = sorted(anchors)
        return subgraph

    # -- anchor resolution ----------------------------------------------------

    def _resolve_anchors(self, task: str) -> set[str]:
        anchors: set[str] = set()
        results = self.retriever.query(self.collection, task, n_results=10)

        for result in results:
            meta = result["metadata"]
            kind = meta.get("kind")

            if kind == "code":
                file_path = meta.get("file_path")
                if file_path and self.kg.has_node(file_path):
                    anchors.add(file_path)
                func_node = self._find_function_node(
                    file_path, meta.get("class_name", ""), meta.get("function_name")
                )
                if func_node:
                    anchors.add(func_node)
            elif kind == "commit":
                commit_id = meta.get("commit_id")
                if commit_id and self.kg.has_node(commit_id):
                    anchors.add(commit_id)
            elif kind == "issue":
                issue_node = f"issue-{meta.get('issue_id')}"
                if self.kg.has_node(issue_node):
                    anchors.add(issue_node)
            # kind == "doc" (README) has no counterpart in the KG -- skip

        return anchors

    def _find_function_node(self, file_path: str | None, class_name: str, function_name: str | None) -> str | None:
        if not file_path or not function_name:
            return None
        for node_id, data in self.kg.nodes(data=True):
            if (
                data.get("type") == "FUNCTION"
                and data.get("file") == file_path
                and data.get("name") == function_name
                and data.get("class_name", "") == class_name
            ):
                return node_id
        return None

    def _file_of(self, node_id: str) -> str | None:
        data = self.kg.nodes[node_id]
        if data.get("type") == "FILE":
            return node_id
        return data.get("file")

    # -- trimming --------------------------------------------------------------

    def _trim(self, selected: set[str], anchors: set[str], pulled_in: set[str], max_nodes: int) -> set[str]:
        # Anchors and step-4 pull-ins are explicit evidence and always rank
        # ahead of ordinary 1-hop filler -- but max_nodes is still a hard
        # cap: if the protected set alone somehow exceeds it, the least
        # anchored of *those* get trimmed too, rather than blowing the budget.
        protected = (anchors | pulled_in) & selected

        undirected = self.kg.to_undirected(as_view=True)
        distances = self._multi_source_distances(undirected, anchors)
        degree = dict(self.kg.degree())

        def score(node: str) -> tuple[int, int, int]:
            tier = 0 if node in protected else 1
            return (tier, distances.get(node, len(self.kg)), -degree.get(node, 0))

        ranked = sorted(selected, key=score)
        return set(ranked[:max_nodes])

    @staticmethod
    def _multi_source_distances(undirected: nx.Graph, sources: set[str]) -> dict[str, int]:
        distances: dict[str, int] = {}
        for source in sources:
            for node, dist in nx.single_source_shortest_path_length(undirected, source).items():
                if node not in distances or dist < distances[node]:
                    distances[node] = dist
        return distances


class ContextGraphSerializer:
    """Renders a context (sub)graph as plain text or a summary dict."""

    _TYPE_ORDER = ("FILE", "CLASS", "FUNCTION", "COMMIT", "ISSUE")

    @staticmethod
    def to_text(subgraph: nx.DiGraph) -> str:
        lines: list[str] = []
        by_type: dict[str, list[tuple[str, dict]]] = {t: [] for t in ContextGraphSerializer._TYPE_ORDER}
        for node_id, data in subgraph.nodes(data=True):
            by_type.setdefault(data.get("type", "UNKNOWN"), []).append((node_id, data))

        lines.append("=== NODES ===")
        for node_type in ContextGraphSerializer._TYPE_ORDER:
            nodes = sorted(by_type.get(node_type, []))
            if not nodes:
                continue
            lines.append(f"\n[{node_type}] ({len(nodes)})")
            for node_id, data in nodes:
                flag = ContextGraphSerializer._flag_for(node_type, data)
                lines.append(f"  - {node_id}{flag}")

        lines.append("\n=== EDGES ===")
        for u, v, data in sorted(subgraph.edges(data=True)):
            lines.append(f"  {u} → [{data.get('type', 'related')}] → {v}")

        return "\n".join(lines)

    @staticmethod
    def _flag_for(node_type: str, data: dict) -> str:
        if node_type == "COMMIT":
            message = str(data.get("message", "")).lower()
            if any(keyword in message for keyword in _CHANGE_KEYWORDS):
                return "  [RECENT CHANGE]"
        elif node_type == "ISSUE":
            return "  [OPEN ISSUE]"
        return ""

    @staticmethod
    def to_summary(subgraph: nx.DiGraph) -> dict:
        node_types = Counter(data.get("type", "UNKNOWN") for _, data in subgraph.nodes(data=True))

        recent_commits = [
            node_id
            for node_id, data in subgraph.nodes(data=True)
            if data.get("type") == "COMMIT"
            and any(keyword in str(data.get("message", "")).lower() for keyword in _CHANGE_KEYWORDS)
        ]
        open_issues = [
            node_id for node_id, data in subgraph.nodes(data=True) if data.get("type") == "ISSUE"
        ]

        return {
            "node_count": subgraph.number_of_nodes(),
            "edge_count": subgraph.number_of_edges(),
            "node_types": dict(sorted(node_types.items())),
            "anchor_nodes": subgraph.graph.get("anchors", []),
            "recent_commits": sorted(recent_commits),
            "open_issues": sorted(open_issues),
        }
