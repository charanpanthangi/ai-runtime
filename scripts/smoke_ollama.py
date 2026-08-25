"""Layer 9 smoke test: verify Ollama connectivity, ensure the model is
pulled, and exercise both plain and structured chat.

Run with: uv run python scripts/smoke_ollama.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.models.ollama_client import Message, OllamaClient
from src.models.schemas import BugAnalysis

SCENARIO = (
    "You are a software engineering agent. The login flow is broken after "
    "a recent commit. What is your first diagnostic step? Be concise."
)

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


async def main() -> int:
    client = OllamaClient()

    print(f"Checking Ollama availability at {client.config.base_url} ...")
    if not await _ollama_reachable(client):
        print(
            "\nOllama does not appear to be running.\n"
            "Install and start it, then re-run this script:\n"
            "  brew install ollama\n"
            "  brew services start ollama    # or: ollama serve\n"
        )
        return 1

    print(f"Ensuring model '{client.config.model}' is pulled ...")
    await client.ensure_model()
    print(f"  model '{client.config.model}' is available.")

    print("\n--- plain chat ---")
    print(f"prompt: {SCENARIO!r}")
    response = await client.chat([Message(role="user", content=SCENARIO)])
    print(f"\nresponse:\n{response.content}\n")
    print(
        f"model={response.model} input_tokens={response.input_tokens} "
        f"output_tokens={response.output_tokens} duration_ms={response.duration_ms:.0f}"
    )
    check("plain chat returned non-empty content", len(response.content.strip()) > 0)

    print("\n--- structured chat (BugAnalysis) ---")
    analysis = await client.chat_structured([Message(role="user", content=SCENARIO)], BugAnalysis)
    print(analysis.model_dump_json(indent=2))

    valid_actions = {"inspect_code", "run_tests", "request_context", "escalate"}
    check(f"BugAnalysis.next_action is a valid literal (got {analysis.next_action!r})", analysis.next_action in valid_actions)
    check(
        f"BugAnalysis.suspected_files is non-empty (got {analysis.suspected_files})",
        len(analysis.suspected_files) > 0,
    )
    check(
        f"response duration under 60s (got {response.duration_ms / 1000:.1f}s)",
        response.duration_ms < 60_000,
    )

    print("\n" + "=" * 64)
    print("SUMMARY:")
    print(f"  model:         {response.model}")
    print(f"  input tokens:  {response.input_tokens}")
    print(f"  output tokens: {response.output_tokens}")
    print(f"  duration:      {response.duration_ms:.0f} ms")

    print("\n" + "=" * 64)
    if not failures:
        print("Ollama smoke test PASSED")
        return 0

    print(f"Ollama smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


async def _ollama_reachable(client: OllamaClient) -> bool:
    import httpx

    try:
        async with httpx.AsyncClient(timeout=5.0) as http_client:
            resp = await http_client.get(f"{client.config.base_url}/api/tags")
            resp.raise_for_status()
        return True
    except (httpx.HTTPError, httpx.TransportError):
        return False


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
