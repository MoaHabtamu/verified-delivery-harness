# Verified Delivery Harness

An automated delivery harness implementing **Sim Hours Factory contract v1**: it accepts client orders over an authenticated MCP Streamable-HTTP front door, interviews client personas to synthesize a traceable **mold**, builds a deterministic+bounded-LLM app inside a jailed product repository, gates releases using a process-isolated holdout harness + verified rule coverage + `pass^3` repeats + mechanical Python AST mutation testing, deploys exact `git archive` commit snapshots with non-blocking blue-green switching, and logs every stage run and delivery.

## Quick Start

```bash
uv venv
uv pip install -e ".[dev]"

# Set Sim Hours registration secret and model credentials
export SIMHOURS_REGISTRATION_SECRET="your-secret-from-simhours"
export OPENAI_API_KEY="sk-..."        # and/or ANTHROPIC_API_KEY / SIMHOURS_MODEL_API_KEY
export HARNESS_REPO_URL="https://github.com/<you>/<repo>"
export PORT=8080

# Start the Factory contract v1 front door
.venv/bin/delivery-harness serve --port "$PORT"
```

Expose `http://127.0.0.1:$PORT/mcp` over HTTPS (e.g., via Cloudflare Tunnel, ngrok, or a reverse proxy) and register the URL in Sim Hours under **My agents -> Harness (Factory contract v1)**.

## Running the Sandbox Container (`linux/amd64`)

```bash
docker build --platform linux/amd64 -t verified-delivery-harness:latest .
mkdir -p ./simhours-evidence
docker run --rm -p 8080:8080 \
  -v "$PWD/simhours-evidence:/simhours-work" \
  -e PORT=8080 \
  -e SIMHOURS_REGISTRATION_SECRET="..." \
  -e SIMHOURS_MODEL_OPENAI_BASE_URL="..." \
  -e SIMHOURS_MODEL_ANTHROPIC_BASE_URL="..." \
  -e SIMHOURS_MODEL_API_KEY="..." \
  -e SIMHOURS_BUDGET_USD="10" \
  -e SIMHOURS_GIT_REMOTE="..." \
  -e SIMHOURS_WORKDIR="/simhours-work" \
  verified-delivery-harness:latest
```

## Registered Harnesses and Models

Configured in `src/delivery_harness/config.py` (overridable via `HARNESS_*` env vars):

| Stage | Harness | Default Provider & Model | Role |
| :--- | :--- | :--- | :--- |
| `discover` | `builtin-discovery-agent` | Anthropic `claude-sonnet-4-6` (or OpenAI `gpt-4o`) | Stakeholder Q&A via `ask_person`, resource/tool probing, `mold.yaml` synthesis |
| `analyse` | `builtin-coder` | Anthropic `claude-sonnet-4-6` (or OpenAI `gpt-4o`) | Architecture plan (`PLAN.md`) and tracked issue creation |
| `implement` | `builtin-coder` | Anthropic `claude-sonnet-4-6` (or OpenAI `gpt-4o`) | Jailed per-file code generation (`rules.py`, `extractor.py`, `app.py`, `test_unit.py`) |
| `examine` | `isolated-examiner` | Independent second provider (`gpt-4o` vs `claude-sonnet-4-6`) | Process-isolated black-box holdout tests and honest `coverage_map.json` from `mold.yaml` only |
| `evaluate` | `deterministic-gate` | `deterministic:pytest+ast-mutation` | Runs holdout suite on exact `git archive` snapshot, `pass^3` repeats, and AST mutation tests |
| `deploy` | `blue-green-deployer` | `deterministic:uvicorn-blue-green` | Immutable snapshot deployment, health gate, atomic switchover, graceful drain, rollback |
| `runtime_extract` | `app-extractor` | `gpt-4o-mini` (or `claude-haiku-4-5`) | Low-cost, tool-less structured fact extraction for customer text only |

## Running Tests

```bash
.venv/bin/pytest -v
```

## Attribution & Reused Work

- **Own work:** All code under `src/delivery_harness/` and `tests/` was written specifically for this harness (front-door HMAC auth middleware, world MCP client, discovery/mold synthesizer, jailed builder, process-isolated holdout harness & examiner, AST mutation release gate, blue-green deployer, shared SQLite commit-after-act runtime with approval guard, and local Sim Hours simulator).
- **Open-source libraries:** `fastapi`, `starlette`, `uvicorn`, `mcp` (`>=2.3,<3`, official Model Context Protocol Python SDK), `httpx`, `pydantic`, `pyyaml`, `pytest`.
