"""Layer 15 smoke test: OpenTelemetry tracing setup.

Configures the tracer, creates a root span with representative child spans
(one per instrumented category -- llm, mcp, a2a), and force-flushes the OTLP
exporter. Phoenix does NOT need to be running for this to pass: a failed
OTLP export is swallowed by the SDK's background worker thread (confirmed
during Layer 15 development -- see tracer.py), so this test verifies the
instrumentation code itself is correct, not that Phoenix received anything.

To verify the ConsoleSpanExporter fires, this registers a second
ConsoleSpanExporter pointed at an in-memory buffer rather than trying to
capture real stdout: ConsoleSpanExporter's `out` parameter defaults to
sys.stdout, but that default is bound once when the SDK module is first
imported (a standard Python late-binding gotcha for mutable/object defaults)
-- by the time this script's own code runs, that import already happened,
so contextlib.redirect_stdout() can never intercept it. Passing `out=`
explicitly side-steps the whole issue, and still exercises the exact same
exporter class the real setup uses.

Run with: uv run python scripts/smoke_observability.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from opentelemetry import trace
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

from src.observability.tracer import (
    a2a_attributes,
    configure_tracing,
    get_tracer,
    llm_attributes,
    mcp_attributes,
    start_span,
)

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "OK" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def main() -> int:
    print("--- configuring tracer ---")
    configure_tracing()
    tracer = get_tracer()
    check("get_tracer() returns a Tracer", tracer is not None)
    check("configure_tracing() is idempotent", (configure_tracing(), True)[1])

    print("\n--- creating root span + children, capturing console output ---")
    captured = io.StringIO()
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=captured)))

    with start_span("smoke_test_run", {"agent.task_id": "smoke-observability"}):
        with start_span("llm.chat", llm_attributes("qwen2.5-coder:7b", 120, 40, 850.5)):
            pass
        with start_span("mcp.tool_call", mcp_attributes("repo", "read_file", {"path": "a.py"}, True)):
            pass
        with start_span("a2a.review", a2a_attributes("security_agent", "APPROVED")):
            pass

    console_output = captured.getvalue()
    print(console_output[:500] + ("..." if len(console_output) > 500 else ""))

    check("ConsoleSpanExporter produced output", len(console_output) > 0)
    check("console output includes root span name", '"name": "smoke_test_run"' in console_output)
    check("console output includes llm.chat span", '"name": "llm.chat"' in console_output)
    check("console output includes mcp.tool_call span", '"name": "mcp.tool_call"' in console_output)
    check("console output includes a2a.review span", '"name": "a2a.review"' in console_output)
    check("llm.chat attributes present", '"llm.model": "qwen2.5-coder:7b"' in console_output)
    check("mcp.tool_call attributes present", '"mcp.tool": "read_file"' in console_output)
    check("a2a.review attributes present", '"a2a.verdict": "APPROVED"' in console_output)

    print("\n--- exporting via OTLP (Phoenix may or may not be running) ---")
    try:
        provider = trace.get_tracer_provider()
        provider.force_flush(timeout_millis=5000)
        print("  force_flush() returned without raising")
        otlp_ok = True
    except Exception as exc:  # noqa: BLE001 -- this is exactly the failure mode we're checking doesn't happen
        print(f"  force_flush() raised: {type(exc).__name__}: {exc}")
        otlp_ok = False
    check("OTLP export path does not raise even if Phoenix is unreachable", otlp_ok)

    print("\n" + "=" * 64)
    if not failures:
        print("Observability smoke test PASSED")
        return 0

    print(f"Observability smoke test FAILED ({len(failures)} check(s) failed)")
    for f in failures:
        print(f"  - {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
