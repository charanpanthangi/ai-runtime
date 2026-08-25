# Beyond the LLM: Engineering the AI Runtime

Conference demo for Kicks Conference 2026. An autonomous software engineering
agent that fixes a bug in a mock repository end-to-end — bug report →
knowledge retrieval → context graph → skill loading → code inspection →
security review via A2A → human-approved patch → test verification → memory
— with every step traced via OpenTelemetry into Arize Phoenix.

## Running the demo

```bash
# 1. Start Phoenix (optional, for traces)
uv run python scripts/start_phoenix.py &

# 2. Start the Streamlit UI
uv run streamlit run src/ui/app.py

# 3. In the UI:
#    - Type: "Login started failing after yesterday's change. Find the cause and fix it."
#    - Click Run
#    - Watch the agent work through the problem
#    - Approve the patch when prompted
#    - See the evaluation results
```

Between runs, use the "🔄 Reset mock repo" button in the sidebar to restore
`mock_repo/` to its broken state without leaving the UI, so the demo can be
replayed as many times as needed.

## Architecture

See the layer-by-layer build plan tracked in project instructions. Layers are
built and smoke-tested one at a time:

1. Project scaffold (this layer)
2. Mock repository with a real bug
3. Knowledge graph (NetworkX)
4. Vector RAG (Chroma)
5. Context graph (runtime subgraph extraction)
6. Memory layer (SQLite)
7. Agent Skills (SKILL.md)
8. MCP servers (tools)
9. Local LLM (Ollama)
10. Agent harness (LangGraph)
11. Human-in-the-loop approval
12. Security review agent (A2A)
13. Supervisor agent
14. Computer use (Playwright)
15. Observability (OpenTelemetry + Phoenix)
16. Evaluation
17. Streamlit UI

## Project layout

```
src/
├── harness/          # LangGraph agent graphs
├── context/          # knowledge graph, context graph, vector RAG
├── memory/           # SQLite memory layer
├── skills/           # SKILL.md files + loader
├── mcp_servers/      # MCP tool servers
├── agents/           # supervisor, engineering agent, security agent
├── models/           # Ollama client, structured outputs
├── observability/    # OpenTelemetry setup, Phoenix config
├── evaluation/        # evaluators
└── ui/               # Streamlit app
mock_repo/            # fake codebase with the bug
scripts/              # per-layer smoke tests
tests/
```

## Prerequisites

- **Python 3.12** — installed via Homebrew (`brew install python@3.12`), not
  via `uv python install`. On this machine, `uv`'s bundled Python downloader
  fails TLS validation against `release-assets.githubusercontent.com` under
  the corporate network (`invalid peer certificate: UnknownIssuer`), while
  `curl`/Homebrew succeed via the system trust store. `pyproject.toml` pins
  `python-preference = "only-system"` and `native-tls = true` under
  `[tool.uv]` so `uv sync` uses the Homebrew interpreter and the OS keychain
  instead of hitting that broken path.
- **[uv](https://docs.astral.sh/uv/)** for dependency management.
- **[ripgrep](https://github.com/BurntSushi/ripgrep)** (`brew install ripgrep`) —
  used by the repo-search tooling. Already installed.
- **[Ollama](https://ollama.com)** — installed via `brew install ollama`, running
  as a background service (`brew services start ollama`). Model in use:
  `qwen2.5-coder:7b` (~4.7GB; pulled automatically by `scripts/smoke_ollama.py`
  on first run — on this network, via the Netskope proxy, that pull runs at
  roughly 0.8%/min, so budget ~2 hours for a cold pull. Once pulled it's
  cached locally and startup is fast).
- **Arize Phoenix** — run locally via `uv run python scripts/start_phoenix.py`
  (serves both the UI and the OTLP trace ingestion endpoint on :6006). Not
  required for earlier layers, and not required for the harness itself to
  run -- tracing degrades gracefully (see Observability below) when it's
  down.
- **Playwright browsers** — run `uv run playwright install` before layer 14.

### Corporate network TLS interception (Netskope)

This network runs a Netskope TLS-inspecting proxy, which breaks any Python
HTTP client that doesn't trust its issuing CA (`ca.oss.de.goskope.com`). Two
places this bit us:

1. `uv`'s bundled Python downloader (see above) — worked around via
   `python-preference = "only-system"`.
2. Chroma's default embedding model download (`chromadb.utils.embedding_functions.DefaultEmbeddingFunction`,
   ~79MB from an S3-hosted ONNX model, used by layer 4's vector store) —
   `httpx` (which Chroma uses) only trusts `certifi`'s bundled CA list, not
   the system Keychain and not the `SSL_CERT_FILE` env var some other tools
   on this machine rely on (which itself points at an unrelated cert).
   Fixed by appending the Netskope CA chain from the System Keychain into
   this venv's own `certifi` bundle:
   ```bash
   security find-certificate -a -c "goskope" -p /Library/Keychains/System.keychain > /tmp/netskope_certs.pem
   security find-certificate -a -c "netskope" -p /Library/Keychains/System.keychain >> /tmp/netskope_certs.pem
   cat /tmp/netskope_certs.pem >> "$(uv run python -c 'import certifi; print(certifi.where())')"
   rm /tmp/netskope_certs.pem
   ```
   This only needs to run once per venv (re-run after any `uv sync` that
   reinstalls `certifi`, or on a fresh clone). Once the model is downloaded,
   it's cached under `~/.cache/chroma/onnx_models/` and no further network
   access is needed — the fix mainly matters for the *first* run on a new
   machine.

## Setup

```bash
cd ai-runtime-demo
uv sync
cp .env.example .env
```

## Smoke tests

Each layer has a standalone smoke script under `scripts/` so you can verify
it independently:

```bash
uv run python scripts/smoke_scaffold.py         # layer 1: scaffold + imports
uv run python scripts/smoke_mock_repo.py        # layer 2: mock repo bug is present/traceable
uv run python scripts/smoke_knowledge_graph.py  # layer 3: knowledge graph build + round-trip
uv run python scripts/smoke_vector_store.py     # layer 4: vector store build + semantic queries
uv run python scripts/smoke_context_graph.py    # layer 5: task-focused context graph extraction
uv run python scripts/smoke_memory.py           # layer 6: task/step/resolution memory store
uv run python scripts/smoke_skills.py           # layer 7: SKILL.md loading, selection, formatting
uv run python scripts/smoke_mcp_servers.py      # layer 8: MCP server tools (repo, testing, knowledge, action)
uv run python scripts/smoke_ollama.py           # layer 9: Ollama client, plain + structured chat
uv run python scripts/smoke_harness.py          # layer 10: full LangGraph agent harness, end to end
uv run python scripts/smoke_ui.py               # layer 11: Streamlit UI static structure check
uv run python scripts/smoke_a2a.py              # layer 12: security agent + A2A delegation
uv run python scripts/smoke_supervisor.py       # layer 13: supervisor agent task routing
uv run python scripts/smoke_browser.py          # layer 14: computer use (Playwright via MCP)
uv run python scripts/smoke_observability.py    # layer 15: OpenTelemetry tracing setup
uv run python scripts/smoke_evaluation.py       # layer 16: evaluators + evaluation runner
uv run python scripts/smoke_e2e.py              # layer 17: full end-to-end run, every layer together
```

## Running the UI

```bash
uv run streamlit run src/ui/app.py
```

Enter a task, click Run, and watch the observation trace stream in as the
agent works -- each observation badge is color-coded by type and stamped
with elapsed time, and a live "Step N of max 10" counter tracks progress
against the harness's step guard. When it proposes a patch, the right panel
activates with the syntax-highlighted diff, a green "SECURITY: APPROVED"
badge (surfacing the a2a_review the patch already passed), an optional
comment box, and Approve/Reject buttons — the harness (running on a
background thread) blocks on a real `threading.Event` until you click one.
Once the run completes, an "Evaluation Results" table shows all eight
evaluators with per-row score bars, and a "🔁 Run again" button resets the
page for another task (the task text box is left as-is, since re-running
the same canonical task is the common case for a demo).

Like `smoke_harness.py`, a successful run applies a real patch to
`mock_repo/`; unlike the smoke test, the UI does not auto-restore it
afterward. Use the sidebar's "🔄 Reset mock repo" button to restore it to
its broken state without leaving the UI (this is the recommended way to
reset between demo runs), or re-run `scripts/smoke_harness.py` (which
restores automatically), before relying on other layers' smoke tests
against an unmodified `mock_repo/`.

`smoke_harness.py` runs the real agent loop against the live Ollama model and
will actually apply a patch to `mock_repo/` (with a backup) as part of a
successful pass. It restores every file it touched under `mock_repo/src/`
from backup at the end of the run (success, failure, or error), so
`mock_repo`'s intentional bug is left intact for other layers afterward.

**A note on reliability:** `smoke_harness.py` drives `qwen2.5-coder:7b`
through several autonomous tool-use rounds (diagnose → propose → security
review → apply → verify). In testing this converges to a correct fix in
roughly 2 out of 3 runs; the rest hit the 10-step guard without a genuine
`complete` recommendation (a wrong tool-call query, a slightly-off patch,
etc.), which the harness handles safely -- `mock_repo/` is always restored
regardless -- but does mean an occasional failed smoke run reflects model
variability, not necessarily a code regression. Re-run it if you hit one.

`smoke_e2e.py` inherits this same variability, plus one more: even on a run
that fully converges (patch applied, `mock_repo/` genuinely fixed),
`qwen2.5-coder:7b` consistently writes a terse final answer when tests
cleanly pass -- verbatim "All tests passed successfully." (32 chars) across
every converged run seen in testing -- which fails
`evaluators.task_completion()`'s exact, deliberate `> 50 chars` requirement.
Seen in 3 out of 3 fully-converged runs during development. This is a real,
characterized model behavior, not flakiness to paper over -- if it should
stop tripping, the fix belongs in `reflect()`'s prompt (`nodes.py`), asking
for a more descriptive summary, not in loosening the evaluator's threshold.

## Browser verification (computer use)

Layer 14 adds an optional post-fix step: after a patch is applied and tests
pass, the agent can open a real (headless) Chromium browser against a
minimal mock login web app (`src/ui/mock_app.py`, port 8001) and drive the
actual login form through Playwright, exposed as MCP tools
(`src/mcp_servers/browser_server.py`). This is a genuinely different check
from `run_tests` -- it exercises the fix through a real UI, not the code
path directly.

`mock_app.py` is started once per run and stays alive while the agent
patches `mock_repo/` mid-session; its `/login` handler reloads the auth
modules (`importlib.reload`) on every request specifically so it reflects
whatever is currently on disk, including a patch applied seconds earlier in
the same process, without needing a restart. This matters because a plain
module-level import would freeze `AuthService`'s bytecode at process
startup and never observe an in-flight patch.

Turn it on with the "Browser verification" checkbox in the Streamlit
sidebar (off by default) -- the UI starts `mock_app.py` as a subprocess
before launching the harness and tears it down once the run finishes, and
shows the resulting screenshot plus a pass/fail badge in the trace.
`scripts/smoke_browser.py` exercises the same mock app and browser tools
directly (broken state → 401, patch applied with no subprocess restart →
200, screenshot saved), independent of the LLM.

## Observability (OpenTelemetry + Phoenix)

Layer 15 wraps every significant step in an OpenTelemetry span
(`src/observability/tracer.py`), so a full run shows up in
[Phoenix](https://github.com/Arize-ai/phoenix) as one trace tree rooted at
`agent_run`. Spans are instrumented at four call sites, not scattered
through the codebase: `OllamaClient._chat_raw()` (`llm.chat`),
`MCPToolClient.call()` (`mcp.tool_call`, with the tool name as an
attribute), `SecurityAgent.review()` (`a2a.security_review`), and each node
function in `nodes.py` gets its own span named after the node. Because
`start_span()` is just `tracer.start_as_current_span()` under the hood,
nesting is automatic via OpenTelemetry's own context propagation -- no
manual parent-span plumbing anywhere. A real converged run produces
exactly:

```
agent_run
├── understand_task
├── build_context
│   └── mcp.tool_call (get_context_graph)
├── reason                      # one pair per loop iteration
│   ├── llm.chat                #   stage 1: freeform decision
│   └── llm.chat                #   stage 2: formalize into schema
├── act
│   ├── mcp.tool_call (tool name varies: read_file, propose_patch, ...)
│   └── a2a.security_review     # only on a propose_patch call that validated
│       ├── llm.chat
│       └── llm.chat
├── human_approval               # spans the actual wait, not the node itself --
│                                 # see runner.py's run_until_done()
├── apply_action
│   ├── mcp.tool_call (apply_patch)
│   └── mcp.tool_call (run_tests)
├── verify_browser                # only when browser_verification is on
│   ├── mcp.tool_call (open_browser)
│   ├── mcp.tool_call (submit_login)
│   └── mcp.tool_call (take_screenshot)
├── reflect
│   └── llm.chat
└── save_outcome
```

(Verified against a real run's actual span tree fetched from Phoenix's API,
not just inspected in isolation.) `human_approval`'s span lives in
`runner.py`, not in its node function in `nodes.py` -- the node itself just
resolves already-decided state and returns immediately, so the span that
matters is the one wrapping the actual blocking wait for a decision.
`memory_store.py`, `skill_loader.py`, and the MCP server modules themselves
are deliberately not instrumented (per the layer's own instructions,
spans belong at the client call site, not inside the servers) -- so a node
like `understand_task` that only calls those has no children of its own,
just its own span.

Start Phoenix with `uv run python scripts/start_phoenix.py` (serves both
the UI and OTLP ingestion on :6006 -- note its CLI has no `--port` flag;
the port is set via the `PHOENIX_PORT` env var instead, which the script
sets explicitly). The harness works fine with Phoenix not running: the
OTLP exporter's background batch thread fails to connect, logs are
suppressed (see `tracer.py`), and nothing raises -- only the OTLP export
is lost, not the run itself. A `ConsoleSpanExporter` always prints spans
locally regardless. The "View traces in Phoenix" link in the Streamlit
sidebar is shown unconditionally for the same reason.

## Evaluation

Layer 16 scores the agent's *behavior*, not just whether the final answer
reads well. `src/evaluation/evaluators.py` has eight evaluators
(`skill_selection`, `context_quality`, `tool_selection`, `patch_correctness`,
`groundedness`, `security_review_quality`, `test_recovery`,
`task_completion`), each a plain function taking exactly the slice of state
it needs and returning an `EvalResult` (score, passed, reason, details).
`EvaluationRunner.run_all()` (`src/evaluation/runner.py`) runs all eight
against a harness's final state and rolls them into one `EvaluationReport`.
`save_outcome()` runs it after every task, attaches the report to state as
`evaluation_report`, and emits an `evaluation.run` span with `overall_score`
as an attribute. The Streamlit UI shows one row per evaluator (score bar +
pass/fail badge + reason) under "Evaluation Results" once a run completes.

Two things worth knowing if you're reading the evaluator code:

- **`patch_correctness` never touches the real `mock_repo/`.** It copies
  the whole directory to a temp location, runs pytest there *before*
  applying the proposed patch and *after*, and compares test-by-test --
  passing only if at least one previously-failing test now passes and
  nothing that passed before broke. This is a real pytest subprocess run
  twice, not a heuristic.
- **`patch_correctness` and `security_review_quality` can't read
  `state["patch_proposal"]` directly**, because `human_approval()`
  unconditionally clears that field back to `None` on every resume (see
  `nodes.py`) -- by the time `save_outcome()` runs, it's always `None`
  regardless of whether a patch was proposed and applied earlier in the
  run. `EvaluationRunner` instead re-derives the actual patch
  (`file_path`/`original`/`replacement`) from the last successful
  `propose_patch` observation, the same way `apply_action()` itself does.

`groundedness` is the only evaluator that calls an LLM (an Ollama
judge call rating 0-10, normalized to 0-1) and so is the only `async def`
among the eight -- `EvaluationRunner.run_all()` awaits it like any other
I/O and calls the rest as plain sync functions.
