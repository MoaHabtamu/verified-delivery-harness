# Verified Delivery Harness — Architecture & Design

## 1. Front Door (Factory Contract v1)

The front door (`src/delivery_harness/server.py`) is a Starlette + official `mcp` (`>=2.3,<3`) Streamable-HTTP server exposing `describe`, `submit_order`, `order_status`, and `deliver` at `/mcp`. `SimHoursAuthAndRouteMiddleware` verifies the Standard Webhooks signature (`security.py`) over the exact raw body, refuses timestamps more than 300 s off, and answers a repeated `webhook-id` with the first successful answer. `submit_order` is idempotent on `order_id` and builds in the background.

**Relay** (`relay.py`) is the second transport. The harness connects out, claims inbox items and replies; both transports run the same `HarnessOrchestrator.call_contract_tool`. Three pollers claim items, work starts before the acknowledgement returns, and up to 64 items run at once. Traffic is logged with secrets redacted.

**Events** (`approval.decided`, `refund.settled`) arrive at `/webhooks/{product_id}`, signed with `world.webhook_secret`, or as relay items. The front door verifies them and forwards them to the live version as a delivery whose `request_id` is the event's own key (`event:approval.decided:<approval_id>`), so neither a repeated `webhook-id` nor a copy under a new one acts twice. It answers within 5 s; a slower event is accepted and finished, with retries, in the background.

## 2. Discovery and the Mold

`DiscoveryStage` (`discovery.py`) connects to the World MCP server with `factory_token`, paginates `tools/list`, reads published resources (`resources/list` + `resources/read`), probes safe read-only practice tools, and interviews personas via `ask_person` within the 60-question budget. It starts with the questions the world suggests, follows up on topics a person offers, and asks again in other words for published clauses nobody stated.

- All Q&A turns persist verbatim to `conversations/<product_id>-<order_id>.json` and `.md` (even if a later step hits a budget or synthesis failure).
- Discovery synthesizes `mold.yaml` with `delivery_kinds`, `payload_schemas`, `sample_tool_outputs`, and `rules` carrying `source`, `reason`, and `is_default`, checking each citation's turn, speaker, figures and tool names, and marking what fails as `is_default: true` (CLAIMS gap 3 says what this misses).
- The examiner's model then reads the new mold against the interview and adds every detail nobody stated as a marked default of its own (`_mark_unsaid`, a ledger row with harness `mold-reviewer`). Added after Friday's runs.

- The mold of each release is copied to `molds/`, whose README lists what `is_default` misses.

## 3. Stage Loop, Routing, and Ledger

Orders execute seven tracked stages: `discover -> analyse -> examine -> implement -> evaluate -> practice -> deploy`, plus live `runtime_extract`. `practice` runs a new product that passed the gate against the client's practice copy; changes skip it. If the gate fails, the examiner may repair its own checks at most twice per order (twice more if they only miss too many planted bugs), and every repair is a commit in the checks repository. The builder's model then compares each changed check with the rules, and one it finds loosened is put back; its calls are ledger rows of their own (`check-reviewer`). For a new product the same model first names cases of the rules that no check tries, and the examiner adds checks for them before anything is judged (`_untested`, `_add_checks`; added after Friday's runs). No repair in the graded runs had this review, and one of them let a mistake through (CLAIMS gap 3).

| Stage | Component | Default Provider / Model | Rationale |
| :--- | :--- | :--- | :--- |
| `discover` | `builtin-discovery-agent` | Builder primary (`claude-sonnet-4-6` / `gpt-4o`) | Strong reasoning for adaptive interviews and grounded `mold.yaml` synthesis. |
| `analyse` | `builtin-coder` | Builder primary | Translates mold and tool schemas into `PLAN.md` and tracked issues. |
| `implement` | `builtin-coder` | Builder primary | Generates deterministic `rules.py`, `extractor.py`, `app.py`, `test_unit.py`. |
| `examine` | `isolated-examiner` | Opposite provider when both configured | Independent second-opinion black-box holdout suite from `mold.yaml` alone. |
| `evaluate` | `deterministic-gate` | Deterministic (`pytest+ast-mutation`) | Reproducible zero-token holdout, `pass^3`, and AST mutation gate. |
| `practice` | `practice-copy-check` | Runs the app, so `runtime_extract`'s model | Finds calls the client's real practice services refuse, which the examiner's mock may accept. On Friday it had only the weekly report to run (CLAIMS gap 3). |
| `deploy` | `blue-green-deployer` | Deterministic (`uvicorn-blue-green`) | Immutable snapshot deploy, `/health` version check, cutover, and drain. |
| `runtime_extract` | `app-extractor` | Fast tier (`gpt-4o-mini` / `claude-haiku-4-5`) | Low-cost, tool-less structured extraction on untrusted customer text only. |

On Friday the models were GPT Sol (`openai/gpt-6.2-sol`) for `discover`, `analyse`, `implement` and `runtime_extract`, and Claude Opus (`anthropic/claude-opus-5.5`) for `examine`, both through OpenRouter (`ledger/stages.jsonl`). The defaults in this table were never used in a graded run.

- **Deterministic Core + Guardrails:** All money math (`Decimal`, `ROUND_HALF_UP`), `virtual_now` date windows, caps, fees, approval limits, and escalations run in pure Python (`rules.py`). `ProductWorldClient` inspects live `tools/list` schemas plus conservative write-first verb rules to enforce mandatory `idempotency_key` and a `Decimal` approval guard. If a client has several limits, the lowest holds unless the app names the higher one that applies (`limit_usd`), which must be one of the mold's.
- **Non-Blocking & Traceable:** Git, archive, and pytest work runs in `asyncio.to_thread` under a per-product build lock. `implement`, `evaluate`, `deploy`, `GateReport`, `RELEASES.md`, the deployed `git archive` snapshot, and the `ls-remote`-verified push share the exact same `commit_sha`. All build stages reconcile exact task-isolated spend via `MeteredLLMClient.track_stage_spend()`, and `LedgerStore` serializes all JSONL I/O and `RELEASES.md` / `RESULTS.md` updates under an `RLock`.

## 4. Process-Isolated Holdout Checks and AST Mutation Gate

Holdout checks live in a physically separate git repository (`checks/<product_id>/`) outside `products/<product_id>/`. Copies made after the submitted runs are in `checks_record/`. The harness writes the mold's approval limits beside the checks (`limits.json`), so an app is checked with the limits it goes live with:

1. **OS & Workspace Isolation:** `BuilderStage` uses `JailedWorkspace`. Inside the `linux/amd64` Docker image, `checks/`, `gate_reports/`, `deliveries/`, and `ledger/` are `0o700`, `examiner.py` is `0o404 root:dh-no-examiner` with zero `examiner*.pyc`, builder verification and `BlackBoxTestSession` drop privileges fail-closed to `dh-candidate` (UID 65501, group `dh-no-examiner` 65510), and live apps run as `dh-live` (UID 65502) with `0o700` state, zero startup credentials (injected via `POST /_activate` at promotion), and per-deployment `X-Harness-Internal-Secret` auth. Retry feedback sent to the builder contains rule IDs, coarse error classes, the errors its own code raised (long numbers masked), which tools its app called, its own messages and status, the field names of the records it read and, for a new product, the calls the practice services refused. It never contains a check's code, customer text, record values or what a check expected.
2. **Honest Coverage, `pass^3`, and AST Mutations:** `ReleaseGate` (`gate.py`) archives both committed SHAs, fails on any skipped/`XFAIL`/`XPASS` test, requires every mold rule to map to an actually passing test (zero waivers), repeats money tests `k=3` times on full parameterized node IDs, and applies up to 7 mechanical AST + idempotency mutations (`>`/`>=`, `<=`/`<`, off-by-one boundaries, `Decimal` constants, `if` guards, `==`/`!=`, `in`/`not in`, `and`/`or`, plus `runtime_lib.py` idempotency), classifying `killed`/`survived`/`invalid`/`unapplied` and enforcing `>=50%` kill rate separately on `rules.py` policy mutants.

## 5. Deployment, Traffic Channel, and Live Change-Over

`BlueGreenDeployer` (`deployer.py`) runs each released `commit_sha` snapshot on its own localhost port with a scrubbed environment and shared SQLite WAL database (`request_id` cache, commit-after-act `is_event_done`/`mark_event_done`, side-effect keys, and TTL-bounded `claim_pending_once` locks). Outage-deferred requests and early approvals cache their first `deferred` reply for exact replay consistency while persisting `pending_retry:*` (stamped with `accepted_version` so post-cutover retries honor their opening version's `policy_config:{version}`) for bounded background retries with human-handoff fallback.

New tickets wait for `v2` on purpose: answered by `v1`, they would be decided under rules the client has just withdrawn. The price is that customers get only a first answer while the change is built. In attempt 4 that took about 7 minutes. 39 tickets got their first answer from the harness, all before their deadline (logged as `harness-hold`), and `v2` then processed every one under `<request_id>:after-change`, so each has a version that served it (`AUDIT.md`). `LR-120` arrived seconds before the switch, waited through it and was answered by `v2` directly. The switch itself is one pointer, changed while both versions are running.

On a mid-shift `change` order: (1) while `examine` and `implement` run in parallel, `v1` keeps serving product events and work opened before the change, and new work waits for `v2` as described in (3); (2) `v2` passes the gate, pushes & verifies `commit_sha`, starts on a new port, and passes `/health` version verification; (3) the per-product switch lock wraps credential activation, a time-bounded `report_change_live` call and the pointer swap, in that order, so the world is told about a version only when it is ready to serve (if that report times out the two can still disagree, CLAIMS gap 8); tickets opened after the change wait for `v2` up to 15 s or a third of their own deadline, whichever is shorter; after that they are answered `deferred`, and `v2` processes them under an internal id once it is live; (4) `v1` stops retries (`/_stop_retries`), drains past the delivery deadline (`>= delivery_timeout + 10s`), exits, and hands pending retries to `v2` (`/_resume_retries`).
