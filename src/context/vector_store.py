"""Chroma-backed vector store over a repository: source functions/methods,
README paragraphs, issues, and commits — so the agent can retrieve
semantically relevant context for a natural-language bug report.

Chunking:
  .py files   -> one chunk per top-level function and per method (via AST),
                 using the exact source text of the function body
  README.md   -> one chunk per paragraph (fenced code blocks kept intact)
  issues.json -> one chunk per issue
  git_log.json -> one chunk per commit
"""

from __future__ import annotations

import ast
import json
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.errors import NotFoundError
from chromadb.utils import embedding_functions

COLLECTION_NAME = "mock_repo"


@lru_cache(maxsize=1)
def _get_embedding_function() -> embedding_functions.DefaultEmbeddingFunction:
    """Local, no-API-key sentence-transformers embedding (ONNX MiniLM-L6-v2).
    Cached so the model is only loaded once per process.
    """
    return embedding_functions.DefaultEmbeddingFunction()


class VectorStoreBuilder:
    """Builds a Chroma collection from a repository on disk."""

    def build(self, repo_path: str, persist_dir: str) -> Collection:
        repo_root = Path(repo_path)
        client = chromadb.PersistentClient(path=persist_dir)

        try:
            client.delete_collection(COLLECTION_NAME)
        except NotFoundError:
            pass

        collection = client.create_collection(
            name=COLLECTION_NAME, embedding_function=_get_embedding_function()
        )

        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict] = []

        self._collect_code_chunks(repo_root, ids, documents, metadatas)
        self._collect_readme_chunks(repo_root, ids, documents, metadatas)
        self._collect_issue_chunks(repo_root, ids, documents, metadatas)
        self._collect_commit_chunks(repo_root, ids, documents, metadatas)

        collection.add(ids=ids, documents=documents, metadatas=metadatas)
        return collection

    # -- source code: one chunk per function / method -----------------------

    def _collect_code_chunks(
        self, repo_root: Path, ids: list[str], documents: list[str], metadatas: list[dict]
    ) -> None:
        for file_path in sorted((repo_root / "src").rglob("*.py")):
            rel_path = file_path.relative_to(repo_root).as_posix()
            source = file_path.read_text()
            tree = ast.parse(source, filename=str(file_path))

            for stmt in tree.body:
                if isinstance(stmt, ast.ClassDef):
                    for member in stmt.body:
                        if isinstance(member, ast.FunctionDef):
                            self._add_function_chunk(
                                source, rel_path, member, stmt.name, ids, documents, metadatas
                            )
                elif isinstance(stmt, ast.FunctionDef):
                    self._add_function_chunk(source, rel_path, stmt, "", ids, documents, metadatas)

    def _add_function_chunk(
        self,
        source: str,
        rel_path: str,
        func_node: ast.FunctionDef,
        class_name: str,
        ids: list[str],
        documents: list[str],
        metadatas: list[dict],
    ) -> None:
        text = ast.get_source_segment(source, func_node)
        if text is None:
            return

        qualname_parts = [rel_path]
        if class_name:
            qualname_parts.append(class_name)
        qualname_parts.append(func_node.name)
        chunk_id = "::".join(qualname_parts)

        ids.append(chunk_id)
        documents.append(text)
        metadatas.append(
            {
                "kind": "code",
                "file_path": rel_path,
                "class_name": class_name,
                "function_name": func_node.name,
                "start_line": func_node.lineno,
                "end_line": func_node.end_lineno or func_node.lineno,
            }
        )

    # -- README.md: one chunk per paragraph ----------------------------------

    def _collect_readme_chunks(
        self, repo_root: Path, ids: list[str], documents: list[str], metadatas: list[dict]
    ) -> None:
        readme_path = repo_root / "README.md"
        if not readme_path.exists():
            return

        for i, paragraph in enumerate(self._split_markdown_paragraphs(readme_path.read_text())):
            ids.append(f"README.md::paragraph_{i}")
            documents.append(paragraph)
            metadatas.append({"kind": "doc", "file_path": "README.md", "chunk_index": i})

    @staticmethod
    def _split_markdown_paragraphs(text: str) -> list[str]:
        paragraphs: list[str] = []
        current: list[str] = []
        in_fence = False

        for line in text.splitlines():
            if line.strip().startswith("```"):
                in_fence = not in_fence
                current.append(line)
                continue
            if not in_fence and line.strip() == "":
                if current:
                    paragraphs.append("\n".join(current).strip())
                    current = []
            else:
                current.append(line)

        if current:
            paragraphs.append("\n".join(current).strip())

        return [p for p in paragraphs if p]

    # -- issues.json: one chunk per issue ------------------------------------

    def _collect_issue_chunks(
        self, repo_root: Path, ids: list[str], documents: list[str], metadatas: list[dict]
    ) -> None:
        issues = json.loads((repo_root / "issues.json").read_text())
        for issue in issues:
            labels = issue.get("labels", [])
            text = f"{issue['title']}\n\n{issue.get('body', '')}"

            ids.append(f"issue::{issue['id']}")
            documents.append(text)
            metadatas.append(
                {
                    "kind": "issue",
                    "issue_id": issue["id"],
                    "title": issue["title"],
                    "severity": self._infer_severity(labels),
                }
            )

    @staticmethod
    def _infer_severity(labels: list[str]) -> str:
        for label in labels:
            if len(label) >= 2 and label[0].upper() == "P" and label[1:].isdigit():
                return label.upper()
        return "unknown"

    # -- git_log.json: one chunk per commit ----------------------------------

    def _collect_commit_chunks(
        self, repo_root: Path, ids: list[str], documents: list[str], metadatas: list[dict]
    ) -> None:
        commits = json.loads((repo_root / "git_log.json").read_text())
        for commit in commits:
            files_changed = commit.get("files_changed", [])
            text = f"{commit['message']}\n\nFiles changed: {', '.join(files_changed)}"

            ids.append(f"commit::{commit['commit']}")
            documents.append(text)
            metadatas.append(
                {
                    "kind": "commit",
                    "commit_id": commit["commit"],
                    "message": commit["message"],
                    "author": commit["author"],
                    "date": commit["date"],
                    "files_changed": ",".join(files_changed),
                }
            )


class VectorStoreRetriever:
    """Loads a persisted Chroma collection and runs semantic queries."""

    @staticmethod
    def load(persist_dir: str) -> Collection:
        client = chromadb.PersistentClient(path=persist_dir)
        return client.get_collection(name=COLLECTION_NAME, embedding_function=_get_embedding_function())

    @staticmethod
    def query(collection: Collection, query_text: str, n_results: int = 10) -> list[dict]:
        results = collection.query(query_texts=[query_text], n_results=n_results)
        return VectorStoreRetriever._format_results(results)

    @staticmethod
    def query_with_filter(
        collection: Collection, query_text: str, filter: dict, n_results: int = 5
    ) -> list[dict]:
        results = collection.query(query_texts=[query_text], n_results=n_results, where=filter)
        return VectorStoreRetriever._format_results(results)

    @staticmethod
    def _format_results(results: dict) -> list[dict]:
        documents = results.get("documents") or [[]]
        metadatas = results.get("metadatas") or [[]]
        distances = results.get("distances") or [[]]

        return [
            {"text": text, "metadata": metadata, "distance": distance}
            for text, metadata, distance in zip(documents[0], metadatas[0], distances[0])
        ]
