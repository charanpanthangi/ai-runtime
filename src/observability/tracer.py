"""OpenTelemetry tracing setup, shared by every instrumented layer.

configure_tracing() sets up one global TracerProvider with two exporters: a
ConsoleSpanExporter (immediate, for local dev visibility) and an OTLP HTTP
exporter pointed at Phoenix. Everything else in the runtime (nodes.py,
ollama_client.py, security_agent.py, mcp_client.py) just calls start_span()
-- as long as those calls happen within the same async call chain, spans
nest automatically via OpenTelemetry's context propagation, so the resulting
trace tree mirrors the harness's own call tree with no manual parent-id
plumbing required.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.trace import Span, Tracer

TRACER_NAME = "ai-runtime-demo"
PHOENIX_OTLP_ENDPOINT = "http://localhost:6006/v1/traces"

_configured = False


def configure_tracing() -> None:
    """Set up the global TracerProvider once. Safe to call repeatedly (every
    get_tracer() call does) -- OpenTelemetry only allows one provider per
    process and just logs a warning on a second set_tracer_provider(), so
    this guards on a module flag rather than relying on that."""
    global _configured
    if _configured:
        return

    # The HTTP OTLP exporter logs a WARNING+ELROR pair on every failed batch
    # ("Transient error ... retrying", then "Failed to export span batch...")
    # -- harmless (never raises, confirmed in smoke_observability.py) but
    # noisy every single run until Phoenix is started, which during a demo
    # is a normal, expected state, not a fault worth surfacing as log noise.
    logging.getLogger("opentelemetry.exporter.otlp.proto.http.trace_exporter").setLevel(logging.CRITICAL)

    provider = TracerProvider(resource=Resource.create({"service.name": TRACER_NAME}))
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    # BatchSpanProcessor exports off the hot path; if Phoenix isn't running,
    # export attempts fail in the background and are swallowed there -- this
    # deliberately never raises into caller code (see smoke_observability.py).
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=PHOENIX_OTLP_ENDPOINT)))
    trace.set_tracer_provider(provider)
    _configured = True


def get_tracer() -> Tracer:
    configure_tracing()
    return trace.get_tracer(TRACER_NAME)


@contextmanager
def start_span(name: str, attributes: dict | None = None) -> Iterator[Span]:
    """Convenience wrapper for tracer.start_as_current_span(). The span it
    yields becomes the current span for the duration of the `with` block, so
    any start_span() opened inside nests under it automatically."""
    tracer = get_tracer()
    with tracer.start_as_current_span(name, attributes=attributes or {}) as span:
        yield span


# -- standard attribute builders -----------------------------------------------------
# One place for the attribute key names in the spec, so every call site uses
# exactly the same keys instead of hand-typing strings that could drift.


def llm_attributes(model: str, input_tokens: int, output_tokens: int, duration_ms: float) -> dict:
    return {
        "llm.model": model,
        "llm.input_tokens": input_tokens,
        "llm.output_tokens": output_tokens,
        "llm.duration_ms": duration_ms,
    }


def mcp_attributes(server: str, tool: str, tool_input: dict, success: bool) -> dict:
    return {
        "mcp.server": server,
        "mcp.tool": tool,
        "mcp.input": json.dumps(tool_input, default=str),
        "mcp.success": success,
    }


def a2a_attributes(target_agent: str, verdict: str | None = None) -> dict:
    attrs: dict = {"a2a.target_agent": target_agent}
    if verdict is not None:
        attrs["a2a.verdict"] = verdict
    return attrs


def root_attributes(
    task_id: str,
    task_description: str,
    status: str,
    total_steps: int,
    final_answer: str | None,
) -> dict:
    return {
        "agent.task_id": task_id,
        "agent.task_description": task_description,
        "agent.status": status,
        "agent.total_steps": total_steps,
        "agent.final_answer": (final_answer or "")[:500],
    }
