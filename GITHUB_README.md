# ai-runtime-demo

An autonomous software engineering agent that fixes a real bug in a mock codebase end-to-end — diagnosis, patch proposal, security review, human approval, test verification, and evaluation — with every step traced live into Arize Phoenix.

## Talk context

Built for **Kicks Conference 2026 — Beyond the LLM: Engineering the AI Runtime**.

## Central thesis

A useful coding agent isn't one model call — it's a runtime: retrieval, context construction, tool access, memory, human oversight, and observability engineered around the LLM.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│ 17. Streamlit UI            — task input, trace view, approval  │
├─────────────────────────────────────────────────────────────────┤
│ 16. Evaluation               — 8 evaluators score agent behavior │
├─────────────────────────────────────────────────────────────────┤
│ 15. Observability            — OpenTelemetry spans → Phoenix     │
├─────────────────────────────────────────────────────────────────┤
│ 14. Computer use              — Playwright browser verification  │
├─────────────────────────────────────────────────────────────────┤
│ 13. Supervisor agent          — task routing                     │
├─────────────────────────────────────────────────────────────────┤
│ 12. Security review (A2A)     — agent-to-agent patch review      │
├─────────────────────────────────────────────────────────────────┤
│ 11. Human-in-the-loop         — approve / reject the patch       │
├─────────────────────────────────────────────────────────────────┤
│ 10. Agent harness (LangGraph) — diagnose → propose → apply loop  │
├─────────────────────────────────────────────────────────────────┤
│  9. Local LLM (Ollama)        — qwen2.5-coder:7b, on-device       │
├─────────────────────────────────────────────────────────────────┤
│  8. MCP servers               — repo, testing, knowledge, action │
├─────────────────────────────────────────────────────────────────┤
│  7. Agent Skills (SKILL.md)   — diagnosis/patch/security/verify  │
├─────────────────────────────────────────────────────────────────┤
│  6. Memory (SQLite)           — task/step/resolution history     │
├─────────────────────────────────────────────────────────────────┤
│  5. Context graph             — task-focused subgraph extraction │
├─────────────────────────────────────────────────────────────────┤
│  4. Vector RAG (Chroma)       — semantic code retrieval          │
├─────────────────────────────────────────────────────────────────┤
│  3. Knowledge graph (NetworkX)— static call/structure graph      │
├─────────────────────────────────────────────────────────────────┤
│  2. Mock repository           — a real bug in a small codebase   │
├─────────────────────────────────────────────────────────────────┤
│  1. Project scaffold          — imports, config, layout          │
└─────────────────────────────────────────────────────────────────┘
```

## What the demo does

`mock_repo/` is a small auth codebase with a real, intentional bug: the last commit added a required `issued_at` claim to `TokenValidator`, but `AuthService.login()` was never updated to include it — every login fails with `TokenValidationError`.

Given the task *"Login started failing after yesterday's change. Find the cause and fix it,"* the agent:

1. Retrieves relevant context via the knowledge graph, vector store, and a task-focused context graph.
2. Loads the matching Agent Skill (`bug_diagnosis`) and reasons over it with a local LLM (Ollama).
3. Inspects the codebase and proposes a patch through MCP tools.
4. Sends the patch to a separate security-review agent over A2A before it can be applied.
5. Pauses for human approval in the Streamlit UI, showing the diff and the security verdict.
6. Applies the patch and re-runs the test suite to confirm the fix.
7. Optionally drives a real headless browser through the login form (Playwright) as an independent check.
8. Scores its own run across 8 evaluators (skill selection, context quality, tool selection, patch correctness, groundedness, security review quality, test recovery, task completion).
9. Records the outcome to memory, and traces every step into Phoenix.

## Tech stack

| Tool | Purpose |
|---|---|
| Ollama (`qwen2.5-coder:7b`) | Local LLM inference — diagnosis, patching, judging |
| LangGraph | Agent harness / state graph orchestration |
| MCP (`mcp`, `a2a-sdk`) | Tool access and agent-to-agent delegation |
| Chroma | Vector store for semantic code retrieval |
| NetworkX | Static knowledge graph of the mock repo |
| SQLite (`aiosqlite`) | Persistent task/step/resolution memory |
| Playwright | Computer-use browser verification |
| OpenTelemetry + Arize Phoenix | Distributed tracing of the full run |
| Streamlit | Interactive demo UI |
| FastAPI / Uvicorn | Mock login web app used for browser verification |
| pytest | Test execution, both by the agent and for patch scoring |
| Pydantic | Structured LLM outputs and schemas |

## Prerequisites

- **Python 3.12** (`brew install python@3.12`)
- **[uv](https://docs.astral.sh/uv/)** for dependency management
- **[Ollama](https://ollama.com)** (`brew install ollama`)
- **Playwright browsers** (installed via `uv run playwright install`)

## Installation

```bash
git clone <your-repo-url>
cd ai-runtime-demo
uv sync
uv run playwright install
cp .env.example .env
brew services start ollama
```

The model is pulled automatically on first run by `scripts/smoke_ollama.py`, or pull it manually:

```bash
ollama pull qwen2.5-coder:7b
```

## How to run

```bash
# Terminal 1 — traces (optional but recommended)
uv run python scripts/start_phoenix.py

# Terminal 2 — the demo UI
uv run streamlit run src/ui/app.py
```

Open the URL Streamlit prints (default `http://localhost:8501`), then:

1. Enter the sample question: *"Login started failing after yesterday's change. Find the cause and fix it."*
2. Click **Run** and watch the trace stream in.
3. Review the proposed patch and the security verdict, then **Approve**.
4. Check the **Evaluation Results** table once the run completes.
5. View the full trace tree in Phoenix at `http://localhost:6006`.
6. Use the sidebar's **🔄 Reset mock repo** button before running again.

## Project structure

```
src/
├── harness/          LangGraph agent graph, nodes, run state
├── context/           Knowledge graph, context graph, vector RAG
├── memory/            SQLite memory layer
├── skills/             SKILL.md files + loader
├── mcp_servers/       MCP tool servers (repo, testing, knowledge, action, browser)
├── agents/             Supervisor, security review, A2A client
├── models/             Ollama client, structured-output schemas
├── observability/      OpenTelemetry tracer setup
├── evaluation/         Evaluators + evaluation runner
└── ui/                  Streamlit app + mock login web app
mock_repo/              Fake auth codebase carrying the demo bug
scripts/                One smoke test per layer, plus Phoenix launcher
tests/                  Project-level tests
```

## The 17 layers

1. **Project scaffold** — importable package layout, config, dependencies.
2. **Mock repository** — a small auth codebase with a real, traceable bug.
3. **Knowledge graph** — NetworkX graph of the mock repo's structure and call edges.
4. **Vector RAG** — Chroma-backed semantic search over the mock repo.
5. **Context graph** — task-focused subgraph extraction from the knowledge graph.
6. **Memory** — SQLite store for task, step, and resolution history.
7. **Agent Skills** — SKILL.md files defining diagnosis/patch/security/verification playbooks.
8. **MCP servers** — tool servers exposing repo, testing, knowledge, and action operations.
9. **Local LLM** — Ollama client for plain and structured chat with `qwen2.5-coder:7b`.
10. **Agent harness** — LangGraph state machine driving diagnose → propose → apply.
11. **Human-in-the-loop** — the graph pauses for a real approve/reject decision.
12. **Security review (A2A)** — a separate agent reviews every patch before it can apply.
13. **Supervisor agent** — classifies and routes incoming tasks.
14. **Computer use** — Playwright drives a real browser against the fix.
15. **Observability** — OpenTelemetry spans exported to Arize Phoenix.
16. **Evaluation** — eight evaluators score the agent's behavior, not just its answer.
17. **Streamlit UI** — the interactive demo surface tying every layer together.

## License

MIT
