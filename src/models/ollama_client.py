"""Single entry point for local LLM inference via Ollama.

Nothing else in the system (harness, agents, skills) talks to Ollama
directly -- everything goes through OllamaClient, so the model backend can
be swapped without touching any other layer.
"""

from __future__ import annotations

import json
import time
from typing import Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from src.observability.tracer import llm_attributes, start_span

T = TypeVar("T", bound=BaseModel)


class ModelConfig(BaseModel):
    model: str = "qwen2.5-coder:7b"
    temperature: float = 0.1
    max_tokens: int = 4096
    timeout: float = 120.0
    base_url: str = "http://localhost:11434"


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ModelResponse(BaseModel):
    content: str
    model: str
    input_tokens: int
    output_tokens: int
    duration_ms: float
    raw: dict


def _extract_json_object(text: str) -> str:
    """Best-effort cleanup of a model's JSON output: strips markdown code
    fences, and falls back to slicing between the first '{' and last '}'
    if there's leading/trailing prose despite instructions not to."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text[:4].lower() == "json":
            text = text[4:]
        text = text.strip()

    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


class OllamaClient:
    """Thin async wrapper around the Ollama HTTP API.

    Tracks cumulative token usage across every call made through this
    instance (total_input_tokens / total_output_tokens / call_count) so a
    caller that shares one instance across a whole harness run -- e.g. the
    UI's harness thread -- can report totals without threading token counts
    through every node's return value.
    """

    def __init__(self, config: ModelConfig | None = None) -> None:
        self.config = config or ModelConfig()
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.call_count = 0

    async def chat(self, messages: list[Message], system: str | None = None) -> ModelResponse:
        return await self._chat_raw(messages, system=system)

    async def chat_structured(
        self, messages: list[Message], output_schema: type[T], system: str | None = None
    ) -> T:
        schema = output_schema.model_json_schema()
        instruction = (
            "\n\nRespond with ONLY a single JSON object matching this schema. "
            f"No prose, no markdown fences, no commentary:\n{json.dumps(schema)}"
        )

        augmented = list(messages)
        if augmented and augmented[-1].role == "user":
            last = augmented[-1]
            augmented[-1] = Message(role="user", content=last.content + instruction)
        else:
            augmented.append(Message(role="user", content=instruction.strip()))

        last_error: Exception | None = None
        for attempt in range(2):
            # First attempt is freeform (format_schema=None): Ollama's
            # grammar-constrained JSON decoding guarantees valid shape but
            # measurably degrades reasoning quality for some local models --
            # observed qwen2.5-coder:7b correctly diagnosing a bug in
            # freeform text, then reverting to a rote/incorrect answer under
            # constrained decoding for the identical prompt. So we only fall
            # back to the schema constraint if freeform output fails to
            # parse at all.
            format_schema = schema if attempt > 0 else None
            response = await self._chat_raw(augmented, system=system, format_schema=format_schema)
            try:
                return output_schema.model_validate_json(_extract_json_object(response.content))
            except (ValidationError, ValueError) as exc:
                last_error = exc
                continue

        raise ValueError(f"Failed to parse structured output after 2 attempts: {last_error}")

    async def is_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{self.config.base_url}/api/tags")
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, httpx.TransportError):
            return False

        names = {m.get("name") or m.get("model") for m in data.get("models", [])}
        return self.config.model in names

    async def ensure_model(self) -> None:
        if await self.is_available():
            return

        async with httpx.AsyncClient(timeout=None) as client, client.stream(
            "POST",
            f"{self.config.base_url}/api/pull",
            json={"model": self.config.model, "stream": True},
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if "error" in event:
                    raise RuntimeError(f"Failed to pull model '{self.config.model}': {event['error']}")

                status = event.get("status", "")
                if "total" in event and "completed" in event and event["total"]:
                    pct = event["completed"] / event["total"] * 100
                    print(f"  pulling {self.config.model}: {status} {pct:.1f}%", end="\r")
                else:
                    print(f"  {status}")
        print()

        if not await self.is_available():
            raise RuntimeError(f"Model '{self.config.model}' still not available after pull.")

    async def _chat_raw(
        self,
        messages: list[Message],
        system: str | None = None,
        format_schema: dict | None = None,
    ) -> ModelResponse:
        payload_messages = []
        if system:
            payload_messages.append({"role": "system", "content": system})
        payload_messages.extend(m.model_dump() for m in messages)

        payload = {
            "model": self.config.model,
            "messages": payload_messages,
            "stream": False,
            "options": {
                "temperature": self.config.temperature,
                "num_predict": self.config.max_tokens,
            },
        }
        if format_schema is not None:
            payload["format"] = format_schema

        with start_span("llm.chat") as span:
            start = time.monotonic()
            async with httpx.AsyncClient(timeout=self.config.timeout) as client:
                response = await client.post(f"{self.config.base_url}/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
            duration_ms = (time.monotonic() - start) * 1000

            response_obj = ModelResponse(
                content=data["message"]["content"],
                model=data.get("model", self.config.model),
                input_tokens=data.get("prompt_eval_count", 0),
                output_tokens=data.get("eval_count", 0),
                duration_ms=duration_ms,
                raw=data,
            )
            for key, value in llm_attributes(
                response_obj.model, response_obj.input_tokens, response_obj.output_tokens, duration_ms
            ).items():
                span.set_attribute(key, value)

        self.total_input_tokens += response_obj.input_tokens
        self.total_output_tokens += response_obj.output_tokens
        self.call_count += 1
        return response_obj
