# Verified Delivery Harness — Architecture & Design

## 1. Front Door (Factory Contract v1)

The front door (`src/delivery_harness/server.py`) is a Starlette + official `mcp` (`>=2.3,<3`) Streamable-HTTP server exposing `describe`, `submit_order`, `order_status`, and `deliver` at `/mcp` (with `/` aliased to `/mcp`) and unauthenticated `/health` / `/healthz` probes.

`SimHoursAuthAndRouteMiddleware` (`src/delivery_harness/server.py`, delegating verification to `src/delivery_harness/security.py`) buffers exact raw body bytes once, validates `Authorization: Bearer <secret>` in constant time, rejects stale `X-SimHours-Signature` timestamps outside `±300s`, verifies `HMAC-SHA256("<t>.<raw body>")` (RFC 2104), and replays the body to the MCP app. `submit_order` is idempotent on `order_id` and returns immediately while running the build pipeline asynchronously.

## 2. Discovery and the Mold

`DiscoveryStage` (`src/delivery_harness/discovery.py`) connects to the World MCP server with `factory_token`, paginates `tools/list`, reads any published brief resources (`resources/list` + `resources/read`), probes safe zero-arg read-only practice tools, and interviews personas via `ask_person` (within the 60-question budget).

- Every Q&A turn is logged verbatim in `conversations/<product_id>-<order_id>.json` and `.md`.
- Discovery synthesizes `mold.yaml` with `delivery_kinds`, `payload_schemas`, `sample_tool_outputs`, and `rules` carrying `source`, `reason`, and `is_default`.
- Unanswered gaps (currency rounding, commit-after-act idempotency, prompt-injection defense, virtual clock) are explicitly recorded with `is_default: true`.

## 3. Stage Loop, Routing, and Ledger

Orders execute six tracked stages: `discover -> analyse -> examine -> implement -> evaluate -> deploy`.

- **Per-File Builder & Deterministic Core:** The LLM builder generates `rules.py`, `extractor.py`, `app.py`, and `test_unit.py` in separate focused calls (with compile, import, and unit-test verification in a scrubbed environment). All money math (`Decimal`, `ROUND_HALF_UP`), date rules (`virtual_now`), caps, fees, approval thresholds, and escalations live in pure Python (`rules.py`); the LLM is used only for tool-less structured fact extraction (`extractor.py`) wrapped in `<untrusted_customer_message>` tags, backed by a runtime approval-limit guard in `ProductWorldClient`.
- **Non-Blocking Event Loop:** All subprocess, git, archive, and pytest gate work executes off the asyncio event loop via `asyncio.to_thread`, with a per-product build lock so overlapping orders never corrupt the live mold.
- **Exact Commit-to-Ledger Traceability:** `implement`, `evaluate`, and `deploy` ledger entries, `GateReport.commit_sha`, `RELEASES.md`, the `git archive` deployment snapshot, and the `ls-remote`-verified push to `SIMHOURS_GIT_REMOTE` all reference the **exact same `commit_sha`**. Failed stages and per-delivery LLM costs are recorded in `ledger/stages.jsonl` and `deliveries/<run_id>.jsonl`, and `RELEASES.md` / `RESULTS.md` are computed mechanically from raw logs.

## 4. Process-Isolated Holdout Checks, Verified Coverage, and AST Mutation Gate

Holdout checks live in a **physically separate git repository** (`checks/<product_id>/`), outside `products/<product_id>/`:

1. **Filesystem Jail + OS UID/GID Process Boundary:** `BuilderStage` uses `JailedWorkspace` (blocking traversal, absolute paths, and symlink escapes). `checks/` and `gate_reports/` are locked to `0o700` for the harness user; inside the Docker sandbox (running as root), builder verification, holdout candidate apps, and deployed live product apps all drop privileges (fail-closed) to `nobody:nogroup` (`UID 65534`, `GID 65534`, `extra_groups=[]`) with a strictly allowlisted minimal environment (zero harness secrets, zero checks paths). Holdout tests communicate strictly over HTTP `/health` and `/deliver` and never import builder code, and retry feedback sent to the builder contains only rule IDs and coarse error classes (never raw holdout test names or expected values).
2. **Honest Coverage & `pass^k`:** `ReleaseGate` (`src/delivery_harness/gate.py`) parses actually collected and passing pytest tests (rejecting skips, `XFAIL`, and non-strict `XPASS`), requires every mold rule to map to at least one passing test (zero waivers), and repeats verified money-moving tests `k=3` times (`pass^3`) checking full parameterized node IDs.
3. **Mechanical Python AST Mutation Testing:** Rather than asking an isolated examiner to guess builder source substrings, `ReleaseGate` applies up to 5 deterministic AST mutations (on both new products and change orders) to temp copies of `rules.py` (flipping `>` / `<=`, zeroing non-zero `Decimal` constants, disabling eligibility/safety guards) plus an idempotency mutant on `runtime_lib.py`, classifying each mutant honestly as `killed`, `survived`, `invalid` (any infrastructure/fixture/startup error invalidates the mutant), or `unapplied`. It enforces `>=50%` kill rate overall AND scores policy (`rules.py`) mutants separately so an idempotency kill can never carry a candidate whose policy mutants survived.

## 5. Deployment, Traffic Channel, and Live Change-Over

`BlueGreenDeployer` (`src/delivery_harness/deployer.py`) runs each released `commit_sha` snapshot on its own localhost port (as `nobody:nogroup` in Docker) with a scrubbed minimal environment and a shared SQLite WAL database for `request_id` caching, commit-after-act `event_id` deduplication (`is_event_done` / `mark_event_done`), atomic cross-version pending/settlement locks (`claim_pending_once`), and side-effect keys. Transient upstream outages return uncached `deferred` (`transient=True`) with bounded background retry so work is never silently lost behind a cached deferral, and cached replays zero out usage so LLM spend is never double-attributed.

On a mid-shift `change` order:
1. `v1` continues serving live traffic without interruption while `examiner` and `implement` run in parallel off the event loop.
2. `v2` passes the process-isolated gate, pushes & verifies `commit_sha` on `SIMHOURS_GIT_REMOTE`, starts on a new port, and passes `/health`.
3. The harness acquires a per-product switch lock across a time-bounded `report_change_live` call (`<= 12s`) and the active-version pointer swap: deliveries arriving during that brief window count lock wait against their delivery deadline (`50s` default, inside Sim Hours' `60s` contract default), coalesce identical in-flight `request_id`s before the lock, never touch a rejected candidate if notification fails, and never hit `v1` once notification succeeds. `v1` then drains in-flight requests beyond the delivery deadline (`>= delivery_timeout + 10s`) before terminating.
