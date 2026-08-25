"""Static knowledge graph over a repository: files, classes, functions, call
edges (via AST), commit history, and issues.

Node "type" values: FILE, CLASS, FUNCTION, COMMIT, ISSUE
Edge "type" values: defines, calls, modifies, related_to

Node ids are stable, human-readable strings so the graph can be inspected
directly:
  FILE     -> repo-relative posix path, e.g. "src/auth/token_validator.py"
  CLASS    -> dotted qualname, e.g. "src.auth.token_validator.TokenValidator"
  FUNCTION -> dotted qualname, e.g. "src.auth.token_validator.TokenValidator.validate"
              (module-level functions omit the class segment)
  COMMIT   -> commit hash, e.g. "a1b2c3d"
  ISSUE    -> "issue-<id>", e.g. "issue-482"
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx

_MIN_KEYWORD_LEN = 4


@dataclass
class _CallableRecord:
    """A function or method whose body still needs call-edge resolution."""

    node: ast.FunctionDef
    qualname: str
    class_qualname: str | None
    local_scope: dict[str, str]
    self_attr_types: dict[str, str] = field(default_factory=dict)


class KnowledgeGraphBuilder:
    """Builds a NetworkX knowledge graph from a repository on disk."""

    def build(self, repo_path: str) -> nx.DiGraph:
        repo_root = Path(repo_path)
        graph = nx.DiGraph()
        callables: list[_CallableRecord] = []

        for file_path in sorted((repo_root / "src").rglob("*.py")):
            self._process_file(graph, repo_root, file_path, callables)

        self._resolve_calls(graph, callables)
        self._add_commits(graph, repo_root)
        self._add_issues(graph, repo_root)

        return graph

    # -- file / class / function extraction --------------------------------

    def _process_file(
        self,
        graph: nx.DiGraph,
        repo_root: Path,
        file_path: Path,
        callables: list[_CallableRecord],
    ) -> None:
        rel_path = file_path.relative_to(repo_root).as_posix()
        module_qualname = rel_path[: -len(".py")].replace("/", ".")

        graph.add_node(rel_path, type="FILE", name=file_path.name, path=rel_path)

        source = file_path.read_text()
        tree = ast.parse(source, filename=str(file_path))

        local_scope = self._build_local_scope(tree, module_qualname)

        for stmt in tree.body:
            if isinstance(stmt, ast.ClassDef):
                self._process_class(graph, rel_path, module_qualname, stmt, local_scope, callables)
            elif isinstance(stmt, ast.FunctionDef):
                func_qualname = f"{module_qualname}.{stmt.name}"
                graph.add_node(
                    func_qualname,
                    type="FUNCTION",
                    name=stmt.name,
                    file=rel_path,
                    lineno=stmt.lineno,
                )
                graph.add_edge(rel_path, func_qualname, type="defines")
                callables.append(
                    _CallableRecord(
                        node=stmt,
                        qualname=func_qualname,
                        class_qualname=None,
                        local_scope=local_scope,
                    )
                )

    def _build_local_scope(self, tree: ast.Module, module_qualname: str) -> dict[str, str]:
        """Map names visible at module scope to their dotted qualname:
        imports of in-repo symbols, and this module's own classes/functions.
        """
        local_scope: dict[str, str] = {}

        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.module and stmt.module.startswith("src"):
                for alias in stmt.names:
                    local_name = alias.asname or alias.name
                    local_scope[local_name] = f"{stmt.module}.{alias.name}"
            elif isinstance(stmt, (ast.ClassDef, ast.FunctionDef)):
                local_scope[stmt.name] = f"{module_qualname}.{stmt.name}"

        return local_scope

    def _process_class(
        self,
        graph: nx.DiGraph,
        rel_path: str,
        module_qualname: str,
        class_node: ast.ClassDef,
        local_scope: dict[str, str],
        callables: list[_CallableRecord],
    ) -> None:
        class_qualname = f"{module_qualname}.{class_node.name}"
        graph.add_node(
            class_qualname,
            type="CLASS",
            name=class_node.name,
            file=rel_path,
            lineno=class_node.lineno,
        )
        graph.add_edge(rel_path, class_qualname, type="defines")

        self_attr_types = self._infer_self_attr_types(class_node, local_scope)

        for member in class_node.body:
            if not isinstance(member, ast.FunctionDef):
                continue
            func_qualname = f"{class_qualname}.{member.name}"
            graph.add_node(
                func_qualname,
                type="FUNCTION",
                name=member.name,
                class_name=class_node.name,
                file=rel_path,
                lineno=member.lineno,
            )
            graph.add_edge(class_qualname, func_qualname, type="defines")
            callables.append(
                _CallableRecord(
                    node=member,
                    qualname=func_qualname,
                    class_qualname=class_qualname,
                    local_scope=local_scope,
                    self_attr_types=self_attr_types,
                )
            )

    def _infer_self_attr_types(
        self, class_node: ast.ClassDef, local_scope: dict[str, str]
    ) -> dict[str, str]:
        """Best-effort: for `self.attr = <expr>` in __init__, if <expr>
        contains a call to a known class (e.g. `x or SomeClass()`), record
        attr -> SomeClass's qualname. Lets later call-edge resolution follow
        `self.attr.method()` to the right class.
        """
        attr_types: dict[str, str] = {}
        init = next(
            (n for n in class_node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"),
            None,
        )
        if init is None:
            return attr_types

        for stmt in ast.walk(init):
            if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                continue
            target = stmt.targets[0]
            if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"):
                continue
            for sub in ast.walk(stmt.value):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name):
                    candidate = local_scope.get(sub.func.id)
                    if candidate:
                        attr_types[target.attr] = candidate
                        break

        return attr_types

    # -- call edge resolution ------------------------------------------------

    def _resolve_calls(self, graph: nx.DiGraph, callables: list[_CallableRecord]) -> None:
        for record in callables:
            for node in ast.walk(record.node):
                if not isinstance(node, ast.Call):
                    continue
                target = self._resolve_call_target(node.func, record)
                if target and graph.has_node(target) and graph.nodes[target].get("type") == "FUNCTION":
                    graph.add_edge(record.qualname, target, type="calls")

    def _resolve_call_target(self, func: ast.expr, record: _CallableRecord) -> str | None:
        if isinstance(func, ast.Name):
            return record.local_scope.get(func.id)

        if isinstance(func, ast.Attribute):
            value = func.value
            if isinstance(value, ast.Name) and value.id == "self" and record.class_qualname:
                return f"{record.class_qualname}.{func.attr}"
            if (
                isinstance(value, ast.Attribute)
                and isinstance(value.value, ast.Name)
                and value.value.id == "self"
            ):
                attr_class = record.self_attr_types.get(value.attr)
                if attr_class:
                    return f"{attr_class}.{func.attr}"

        return None

    # -- commits / issues -----------------------------------------------------

    def _add_commits(self, graph: nx.DiGraph, repo_root: Path) -> None:
        commits = json.loads((repo_root / "git_log.json").read_text())
        for commit in commits:
            commit_id = commit["commit"]
            graph.add_node(
                commit_id,
                type="COMMIT",
                message=commit["message"],
                author=commit["author"],
                date=commit["date"],
            )
            for changed_file in commit.get("files_changed", []):
                if graph.has_node(changed_file):
                    graph.add_edge(commit_id, changed_file, type="modifies")

    def _add_issues(self, graph: nx.DiGraph, repo_root: Path) -> None:
        issues = json.loads((repo_root / "issues.json").read_text())
        file_nodes = [
            n for n, d in graph.nodes(data=True) if d.get("type") == "FILE" and n.startswith("src/")
        ]

        for issue in issues:
            issue_id = f"issue-{issue['id']}"
            graph.add_node(
                issue_id,
                type="ISSUE",
                title=issue["title"],
                status=issue["status"],
                labels=",".join(issue.get("labels", [])),
            )

            blob = " ".join(
                [issue.get("title", ""), issue.get("body", ""), " ".join(issue.get("labels", []))]
            ).lower()

            for file_node in file_nodes:
                stem = Path(file_node).stem
                if stem == "__init__":
                    continue
                parts = [p for p in stem.split("_") if len(p) >= _MIN_KEYWORD_LEN]
                matched = [p for p in parts if p in blob]
                if matched:
                    graph.add_edge(issue_id, file_node, type="related_to", matched_keywords=",".join(matched))


class KnowledgeGraphStore:
    """Persists / reloads a knowledge graph as GraphML, and summarizes it."""

    @staticmethod
    def save(graph: nx.DiGraph, path: str) -> None:
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        nx.write_graphml(graph, out_path)

    @staticmethod
    def load(path: str) -> nx.DiGraph:
        return nx.read_graphml(path, force_multigraph=False)

    @staticmethod
    def summary(graph: nx.DiGraph) -> dict:
        node_types = Counter(data.get("type", "UNKNOWN") for _, data in graph.nodes(data=True))
        edge_types = Counter(data.get("type", "UNKNOWN") for _, _, data in graph.edges(data=True))
        return {
            "nodes_total": graph.number_of_nodes(),
            "edges_total": graph.number_of_edges(),
            "nodes_by_type": dict(sorted(node_types.items())),
            "edges_by_type": dict(sorted(edge_types.items())),
        }
