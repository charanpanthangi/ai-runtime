# Local Testing Guide

How to get `ai-runtime-demo` running and verified on a fresh machine, layer by layer, in under 30 minutes.

## 1. Prerequisites

- macOS (Apple Silicon recommended) or Linux
- Python 3.12 — `brew install python@3.12` (not `uv python install`; see the SSL note below)
- uv — `pip install uv` or `brew install uv`
- Ollama — `brew install ollama`
- Playwright browsers (installed in step 2)
- Git

## 2. One-time setup

```bash
git clone <your-repo-url>
cd ai-runtime-demo
uv sync
uv run playwright install chromium
ollama pull qwen2.5-coder:7b
cp .env.example .env   # if .env.example is present
```

### Corporate proxy SSL fix (Netskope or similar)

On a managed machine behind a TLS-inspecting proxy (e.g. Netskope), two things break:

1. **`uv`'s bundled Python downloader** fails TLS validation. Already worked around in this project's `pyproject.toml` via `python-preference = "only-system"` and `native-tls = true` under `[tool.uv]` — no action needed as long as you installed Python via Homebrew, not `uv python install`.
2. **Chroma's embedding model download** (~79MB ONNX model, needed for the vector store in layer 4) fails because `httpx`/Chroma only trust `certifi`'s bundled CA list, not the system Keychain. Fix by appending your proxy's CA chain (exported from the System Keychain) into this venv's `certifi` bundle:

```bash
security find-certificate -a -c "goskope" -p /Library/Keychains/System.keychain > /tmp/netskope_certs.pem
security find-certificate -a -c "netskope" -p /Library/Keychains/System.keychain >> /tmp/netskope_certs.pem
cat /tmp/netskope_certs.pem >> "$(uv run python -c 'import certifi; print(certifi.where())')"
rm /tmp/netskope_certs.pem
```

Run this once per venv — re-run it after any `uv sync` that reinstalls `certifi`, or on a fresh clone. Once the embedding model is downloaded it's cached under `~/.cache/chroma/onnx_models/`, and no further network access is needed.

## 3. Verify the environment

```bash
brew services start ollama
curl http://localhost:11434/api/tags     # should return JSON listing installed models
ollama list                               # should show qwen2.5-coder:7b
```

## 4. Run every smoke test in order

Run each from the project root with `uv run python scripts/<name>.py`.

| # | Command | Tests | Passing result | If it fails |
|---|---|---|---|---|
| 1 | `smoke_scaffold.py` | Project scaffold is importable and complete | Prints OK for every module import | Check `uv sync` completed; check for typos in recently added modules |
| 2 | `smoke_mock_repo.py` | The intentional bug is present and traceable via pytest | `test_login.py`/`test_token_validator.py` FAIL, `test_user_repository.py` PASSES | If `mock_repo/` is already fixed, run this to confirm, then reset it (§5) |
| 3 | `smoke_knowledge_graph.py` | Knowledge graph build, persist, reload round-trip | Expected nodes and call edges present after reload | Check `mock_repo/` structure hasn't changed; check `data/knowledge_graph.graphml` is writable |
| 4 | `smoke_vector_store.py` | Vector store build + 3 semantic queries against Chroma | Each query returns results from the expected source file | Embedding model download failing → apply the certifi fix in §2 |
| 5 | `smoke_context_graph.py` | Task-focused context graph extraction (seed/expand/trim) | Expected nodes survive extraction | Depends on layers 3–4 passing first; re-run those |
| 6 | `smoke_memory.py` | SQLite memory store: record and read back a full task lifecycle | Steps, completion, and resolution all read back correctly | Check `data/memory.db` is writable; delete it to reset if corrupted |
| 7 | `smoke_skills.py` | SKILL.md loading, selection, and prompt formatting | All skills list, load, and format without error | Check `src/skills/*/SKILL.md` files exist and are valid |
| 8 | `smoke_mcp_servers.py` | Each MCP server's tools called directly (repo, testing, knowledge, action) | All tool calls return expected structured results | Check `mock_repo/` is in its normal (unpatched or patched) state matching the assertions |
| 9 | `smoke_ollama.py` | Ollama connectivity, model presence, plain + structured chat | Both chat calls return valid responses | Ollama not running or model not pulled → see §7 |
| 10 | `smoke_harness.py` | Full LangGraph harness end-to-end against the live model | Patch applied, tests improve, `mock_repo/` restored from backup afterward | Model didn't converge in 10 steps → re-run (see §7, model variability) |
| 11 | `smoke_ui.py` | Static import/structure check of the Streamlit app | Module imports cleanly, expected session-state keys and functions exist | Check `src/ui/app.py` for syntax/import errors |
| 12 | `smoke_a2a.py` | SecurityAgent's review loop and the A2AClient delegation | Review returns an approve/reject verdict with reasoning | Depends on Ollama (layer 9) being up |
| 13 | `smoke_supervisor.py` | SupervisorAgent task routing classification | Task routed to the expected handler | Depends on Ollama (layer 9) being up |
| 14 | `smoke_browser.py` | Computer use via Playwright against the mock login app | 401 on broken state, 200 after patch, screenshot saved | Playwright browsers not installed → `uv run playwright install chromium` |
| 15 | `smoke_observability.py` | OpenTelemetry tracer setup and span export | Root span + child spans created; exits cleanly even if Phoenix is down | Genuine failure here is rare; check `src/observability/tracer.py` for import errors |
| 16 | `smoke_evaluation.py` | The 8 evaluators + `EvaluationRunner.run_all()` against a mock final state | All 8 evaluators return a score and pass/fail | Check `src/evaluation/evaluators.py` for logic errors if scores look wrong |
| 17 | `smoke_e2e.py` | Full end-to-end run, every layer together, headless | Patch applied, tests pass, browser check passes, `mock_repo/` restored | Same model-variability caveat as layer 10 — re-run |

## 5. Run the full end-to-end test

```bash
uv run python scripts/smoke_e2e.py
```

**What to expect:** the agent diagnoses the bug, proposes a patch, the patch passes security review, gets auto-approved, is applied, tests go from failing to passing, optional browser verification returns 200, and the evaluation report shows an overall score ≥ 0.7 (the same per-evaluator pass threshold used throughout `src/evaluation/evaluators.py`). `mock_repo/` is automatically restored to its broken state at the end of the run, whether it succeeded or failed.

**To reset `mock_repo/` manually between runs:**

- In the Streamlit UI: click **🔄 Reset mock repo** in the sidebar.
- From the command line: re-run `scripts/smoke_harness.py` or `scripts/smoke_e2e.py` — both restore `mock_repo/` automatically at the end.
- To check current state without changing anything: `uv run python scripts/smoke_mock_repo.py`.

## 6. Run the live demo

```bash
# Terminal 1
uv run python scripts/start_phoenix.py

# Terminal 2
uv run streamlit run src/ui/app.py
```

Open the URL Streamlit prints (default `http://localhost:8501`).

**Sample question:** *"Login started failing after yesterday's change. Find the cause and fix it."*

**What to expect at each step:**

1. Click **Run** — an observation trace streams in, color-coded by type, with a "Step N of max 10" counter.
2. The agent proposes a patch — the right panel shows a syntax-highlighted diff and a green "SECURITY: APPROVED" badge.
3. Click **Approve** — the harness (blocked on a real thread event) resumes, applies the patch, and re-runs tests.
4. An **Evaluation Results** table appears with all 8 evaluators, each with a score bar and pass/fail badge.
5. View the full trace tree at `http://localhost:6006` (Phoenix) — one tree rooted at `agent_run`.
6. Click **🔄 Reset mock repo** in the sidebar before running again.

## 7. Common failure modes and fixes

| Symptom | Fix |
|---|---|
| Ollama not running | `brew services start ollama`, then confirm with `curl http://localhost:11434/api/tags` |
| Model not pulled | `ollama pull qwen2.5-coder:7b` (~4.7GB; can be slow on a restricted network — budget time) |
| Corporate proxy SSL error (certifi) | Apply the certifi CA-chain fix in §2; re-run after every `uv sync` that touches `certifi` |
| Chroma embedding model download fails | Same certifi fix as above — Chroma uses `httpx`, which only trusts `certifi`'s bundle |
| `mock_repo/` already patched (bug already fixed) | Click **🔄 Reset mock repo** in the UI, or run `scripts/smoke_mock_repo.py` to check current state |
| `run_tests` returns 0/0/0 | Caused by a redundant `mock_repo/` prefix in the test path passed to the tool (paths are already anchored at `mock_repo/`); the server strips this defensively, but if you see it, check the exact `test_path` argument being passed |
| Streamlit port 8501 already in use | `lsof -i :8501` to find the process, stop it, or run `streamlit run src/ui/app.py --server.port <other-port>` |
| Phoenix port 6006 already in use | `lsof -i :6006` to find the process and stop it, or set `PHOENIX_PORT` to another value before running `start_phoenix.py` |
| `smoke_harness.py` takes > 10 minutes | The model is likely stuck in a loop — kill it (Ctrl+C) and retry |
| `qwen2.5-coder:7b` doesn't converge (~1 in 3 runs) | Normal model variability at 7B — the harness safely restores `mock_repo/` regardless; just retry |

## 8. Hardware requirements

- **Minimum:** Apple Silicon Mac (M1/M2/M3) with 16GB RAM
- **Recommended:** M2/M3 with 16GB+ (`qwen2.5-coder:7b` needs ~5GB RAM resident)
- **Linux with NVIDIA GPU:** set `OLLAMA_GPU_LAYERS=-1` in the environment
- **CPU-only fallback:** works, but `smoke_harness.py` and `smoke_e2e.py` will take 5–10 minutes per run

## 9. What each layer does (quick reference)

1. **Scaffold** — project imports, config, dependency wiring.
2. **Mock repo** — the target codebase carrying a real, intentional bug.
3. **Knowledge graph** — static NetworkX graph of the mock repo's structure/calls.
4. **Vector store** — Chroma-backed semantic search over the mock repo.
5. **Context graph** — task-focused subgraph pulled from the knowledge graph.
6. **Memory** — SQLite store of task/step/resolution history across runs.
7. **Skills** — SKILL.md playbooks the agent loads based on the task.
8. **MCP servers** — tool servers for repo access, test execution, knowledge queries, and patch application.
9. **Ollama** — local LLM client, plain and structured chat.
10. **Harness** — the LangGraph state machine driving the full agent loop.
11. **UI** — the Streamlit interface (also covers the human-approval surface).
12. **A2A / security review** — a separate agent that reviews every patch before it can be applied.
13. **Supervisor** — classifies and routes incoming tasks.
14. **Browser** — Playwright-driven computer-use verification of the fix.
15. **Observability** — OpenTelemetry spans exported to Phoenix.
16. **Evaluation** — 8 evaluators scoring the agent's behavior end-to-end.
17. **E2E** — the full run, every layer together, unattended.
