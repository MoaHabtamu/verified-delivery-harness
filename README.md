# Verified Delivery Harness

An automated delivery harness implementing **Sim Hours Factory contract v1**: it accepts client orders over a signed MCP Streamable-HTTP front door or the Sim Hours relay, interviews client personas to synthesize a traceable **mold**, builds a deterministic+bounded-LLM app inside a jailed product repository, gates releases using a process-isolated holdout harness + verified rule coverage + `pass^3` repeats + mechanical Python AST mutation testing, deploys exact `git archive` commit snapshots with non-blocking blue-green switching, and logs every stage run and delivery.

## Start Here: the Submitted Run

The submitted run is Friday's fourth attempt: run `01a28ffb-6b06-74ba-b4b8-21ab8afa3bc4`, client Larkspur Pantry, 19 December 2026. It scored 96, with 37 of 42
outcomes right (`ledger/sim_hours_grades.json`). The harness that made it is commit `6dfb106` of this repository (`ledger/PROVENANCE.md`). Below is one change order from
the client's request to the customers, with the record of each step.

| Step | What happened | Record |
| :--- | :--- | :--- |
| Request | Order `larkspur-change-1`: refunds for missing items over €20 need Aoife's approval, spoiled items with a photo go back to the card, and Thursday's cutoff moves to Tuesday 12:00 | `conversations/larkspur-pantry-063a36-larkspur-change-1.md` |
| Rules | 12 questions to four people; the mold has 20 rules and 9 decisions marked as defaults. GPT Sol, $0.6847395 | `molds/larkspur-pantry-063a36-v2.yaml`, `ledger/stages.jsonl` line 89 |
| Issue and plan | Issue [#0002](https://github.com/w2-Harness-bot/larkspur-pantry-063a36/issues/2), opened by the harness's GitHub App. The plan is written from the changed rules without a model, $0 | `ledger/stages.jsonl` line 90 |
| Build | Commit [`8f0637bc`](https://github.com/w2-Harness-bot/larkspur-pantry-063a36/commit/8f0637bc732e447e9f6b0dda035a69331dd94854), one attempt. GPT Sol, 62.7 s, $0.1596060 | `ledger/stages.jsonl` line 91 |
| Checks | Written from the mold alone by another model, Claude Opus, $0.4221200. After the first gate it changed its own checks, $0.3573640; **that change let a mistake through** (`CLAIMS.md`, gap 3) | `checks_record/larkspur-pantry-063a36-v2/`, `ledger/stages.jsonl` lines 92 and 94 |
| Gate | 53 of 54 checks passed, then 54 of 54; 6 of 7 planted bugs caught | `gate_reports/larkspur-pantry-063a36-v2.json`, `ledger/stages.jsonl` lines 93 and 95 |
| Release | v2 live at 21:14:22 UTC, 469 s of stage time and $1.6238295 in all (the sum of the four costs above) | `RELEASES.md`, `ledger/stages.jsonl` line 96 |
| Customers | 39 tickets that arrived during the build got a first answer, `deferred`, from the harness. v2 then processed all 39: 38 handled, 1 left waiting (`LK-21`, gap 1) | `RESULTS.md`, *Deliveries Held During a Change*; `deliveries/` |

**Why these models.** GPT Sol builds, because the free model used before it kept failing its checks in rehearsal 12. Claude Opus writes the checks, so that one model's misreading of a
rule is not built and approved by the same model. The plan of a change uses no model, because in rehearsal 15 the change ran out of time.
`RESULTS.md`, *Routing Changes*, has all nine changes with what was measured before and after.

**Two kinds of commit.** A commit named in `RELEASES.md` belongs to a client's product: the harness made it, and it names its issue and run. Commits of this repository change the harness itself.
They were made between runs, so they have no issue in the ledger; `ledger/PROVENANCE.md` says which of them ran each of Friday's attempts.

## Repositories

| What | Link | Commits |
| :--- | :--- | :--- |
| Friday's product, Larkspur Pantry | [larkspur-pantry-063a36](https://github.com/w2-Harness-bot/larkspur-pantry-063a36) | v1 `28ecb0db`, v2 `8f0637bc` |
| Its checks | [larkspur-pantry-063a36-checks](https://github.com/w2-Harness-bot/larkspur-pantry-063a36-checks) | v2 was gated on `8784da7d` |
| Interim product, Halden Trail | [halden-trail-766ba5](https://github.com/w2-Harness-bot/halden-trail-766ba5) | v1 `a0785412`, v2 `ede3b544` |
| Its checks | [halden-trail-766ba5-checks](https://github.com/w2-Harness-bot/halden-trail-766ba5-checks) | v2 was gated on `177244ea` |

The products of the other runs are listed in `ledger/PROVENANCE.md`.

## Evidence by Area

For the submitted run (Friday's attempt 4) unless it says otherwise. The last column is what we know does not hold; `CLAIMS.md` has all of it.

| Area | What the records show | Where | Where it stops |
| :--- | :--- | :--- | :--- |
| Discovery and molds | Each of the nine molds has its logged interview. Every rule and decision has a source and a reason. 5 of 20 rules and all 9 decisions of v2 are marked as defaults; copies made after the run also mark the details nobody stated inside the other rules, 26 in v2 | `conversations/`, `molds/`, `molds/marked-afterwards/`, `AUDIT.md` (*Molds*) | The molds as released miss those 26 marks (gap 3) |
| Build and traceability | 29 product commits and 9 releases, each matched to its issue, run, order and ledger row. Repositories and issues were made by the harness's GitHub App. Every total adds up | `AUDIT.md`, `RELEASES.md`, `ledger/`, `src/delivery_harness/github_app.py` | The two interim products and Friday's first two were built in local repositories and published afterwards (gap 2) |
| Checks and gate | The checks are in a repository the builder's account cannot read. All 20 rules have a passing check. Checks of rules that move money ran three times. 6 of 7 planted bugs were caught, and the missed one is named | `gate_reports/larkspur-pantry-063a36-v2.json`, `checks_record/`, `DESIGN.md` section 4 | A check can cover only part of its rule, and one was loosened before the release (gap 3) |
| Deployment and traffic | Both versions run during the switch, which moves one pointer. All 345 delivery rows that an app answered name their version, and all 39 tickets held during the build were then processed by v2 | `src/delivery_harness/deployer.py`, `deliveries/`, `RESULTS.md` (*Deliveries Held During a Change*) | For about 7 minutes a new ticket got only a first answer, `deferred` (gap 16) |
| Routing and cost | Cost and time per stage, release and delivery are sums of the ledger. All nine routing changes have a reason and a measured effect | `RESULTS.md`, `ledger/stages.jsonl`, `ledger/routing_changes.jsonl` | The changes were logged after the runs, and some comparisons include other changes (gaps 11 and 24) |
| Claims | Each claim names its file; the known gaps are numbered, and the client's note says what to check first | `CLAIMS.md` | Gaps nobody has found yet |

## Where to Look

| Question | File |
| :--- | :--- |
| Do the records agree with each other? | `AUDIT.md` (written by `python tools/audit_records.py`) |
| What was the client asked, and what rules came of it? | `conversations/`, `molds/` |
| What was released, when, and from which issue and run? | `RELEASES.md`, `AUDIT.md`, `ledger/` |
| Which checks gated it, and what did they miss? | `gate_reports/`, `checks_record/` |
| What did each request, stage and change of route cost? | `RESULTS.md` |
| What does not work? | `CLAIMS.md` |
| What did the first grading find, and what is true now? | `CLAIMS.md`, *Since the First Grading* |

## Quick Start

```bash
uv venv
uv pip install -e ".[dev]"

export OPENAI_API_KEY="sk-..."        # and/or ANTHROPIC_API_KEY / SIMHOURS_MODEL_API_KEY
export HARNESS_REPO_URL="https://github.com/<you>/<repo>"
```

Sim Hours sends no `model_gateway` in Week 2, so model calls use your own keys. Register the harness under **My agents → Endpoints** with the contract `factory` and one of two transports.

**Relay** (no public address; the harness connects out):

```bash
export SIMHOURS_RELAY_URL="https://<sim-hours-host>"   # optional; /api/mcp/relay is added if missing
export SIMHOURS_RELAY_KEY="swrelay.v1..."
.venv/bin/delivery-harness relay
```

**HTTPS** (Sim Hours calls you):

```bash
export SIMHOURS_SIGNING_SECRET="whsec_..."            # or SIMHOURS_REGISTRATION_SECRET
export HARNESS_PUBLIC_URL="https://<your-host>"        # used for webhook_url; port 443 or 8443
.venv/bin/delivery-harness serve --port 8080
```

Set `HARNESS_DELIVERY_TIMEOUT` (seconds, default 50) below the scenario's delivery deadline if it is shorter than 60 s; over the relay each delivery's own deadline is used as well.

Set `HARNESS_REVIEW_BEFORE_LIVE=1` to make the first release wait for a go-ahead file (its path is in `order_status.note`) before the shift starts. Read the rest of that note first: it gives the gate's result, and says `DEGRADED SAFE FALLBACK` if the build failed and only an app that moves no money is waiting.

Expose port 8080 at that address (Cloudflare Tunnel, ngrok or a reverse proxy) and register `https://<your-host>/mcp`. Without `HARNESS_PUBLIC_URL`, the harness uses the host of the last verified call, if the proxy sets `X-Forwarded-Proto: https`.

Before a run that counts, run the health check and the contract check on the endpoint's page in Sim Hours, with `serve` running. The contract check calls every tool, signed as in a run, and shows a pass or a failure for each rule. Both count towards a daily limit.

| Path | Use | Authentication |
| :--- | :--- | :--- |
| `POST /mcp` | `describe`, `submit_order`, `order_status`, `deliver` | Standard Webhooks, `SIMHOURS_REGISTRATION_SECRET` |
| `POST /webhooks/{product_id}` | `approval.decided`, `refund.settled` and other events for a product | Standard Webhooks, the order's `world.webhook_secret` |
| `GET /health`, `/healthz`, `/health/{product_id}` | Liveness of the harness, or of a product's live version | none |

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

To run the relay transport in the container, which graded runs of model-built products should do so that built code cannot read the checks (CLAIMS gap 7):

```bash
docker run --rm --env-file ../harness.env -v "$PWD/simhours-evidence:/simhours-work" -e SIMHOURS_WORKDIR=/simhours-work \
  verified-delivery-harness:latest delivery-harness relay
```

Keep `SIMHOURS_RELAY_KEY`, the model key and the `HARNESS_*` settings in `harness.env`, outside the repository, one `NAME=value` a line with no `export` and no quotes: docker would take the quotes as part of the value. Add `SIMHOURS_GIT_REMOTE` with a new, empty repository for that client: without it the product's commits exist only in the mounted folder.

The container writes as root, so take the records over once the run has ended and add them to the ones here:

```bash
sudo chown -R "$USER" simhours-evidence
for f in stages releases issues routing_changes relay_traffic; do
  [ -f simhours-evidence/ledger/$f.jsonl ] && cat simhours-evidence/ledger/$f.jsonl >> ledger/$f.jsonl
done
cp simhours-evidence/ledger/factory_calls-*.jsonl ledger/
cp -r simhours-evidence/{deliveries,conversations,gate_reports} .
delivery-harness report   # writes RELEASES.md and RESULTS.md again from the records
delivery-harness learn-records <run folder or debrief.json> --client "<name>" --source "<which run>"   # real record formats for that client's next order
```

The client's product repository is in `simhours-evidence/products/` and its checks repository in `simhours-evidence/checks/`. Publish both: every commit in `RELEASES.md` has to be found in a product repository a reader can open.

In the sandbox (any `SIMHOURS_MODEL_*` or `SIMHOURS_WORKDIR` set) with no signing secret, the front door accepts unsigned calls and says so in the log. The run's records are force-pushed to `SIMHOURS_GIT_REMOTE` on the branch `harness-evidence` after each release and at shutdown. Without a public https address, approvals are polled with `teamchat_get_approval` (CLAIMS gap 10).

Outside the container, or in one started with `--user` or `--cap-drop ALL`, the harness warns at start-up that built code shares its account, and the gate reports say `same account`.

## Publishing Products as a GitHub App

With these three settings, and no `SIMHOURS_GIT_REMOTE`, the harness creates one public repository per product as a GitHub App, opens and closes its issues, and pushes each release:

```
HARNESS_GITHUB_APP_ID=<App ID>
HARNESS_GITHUB_OWNER=<organisation>
HARNESS_GITHUB_APP_KEY_FILE=/run/github-app.pem
```

- The App needs Administration, Contents and Issues (read and write) and must be installed on an organisation: an App cannot create repositories in a personal account.
- In the container, mount the key read-only with mode `600` (`-v /path/to/key.pem:/run/github-app.pem:ro`), so that built code, which runs under other accounts, cannot read it.
- The log says at startup whether the App could sign in. A release does not wait on GitHub for more than about 45 seconds, and a failure only leaves out its link.
- Checks are pushed to `<product_id>-checks` at shutdown. Give it time (`docker stop -t 90`).
- `delivery-harness publish-github [product_id ...]` publishes whatever is missing. Running it again changes nothing.

## Registered Harnesses and Models

Configured in `src/delivery_harness/config.py` (overridable via `HARNESS_*` env vars):

| Stage | Harness | Default Provider & Model | Role |
| :--- | :--- | :--- | :--- |
| `discover` | `builtin-discovery-agent` | Anthropic `claude-sonnet-4-6` (or OpenAI `gpt-4o`) | Stakeholder Q&A via `ask_person`, resource/tool probing, `mold.yaml` synthesis |
| `analyse` | `builtin-coder` | Anthropic `claude-sonnet-4-6` (or OpenAI `gpt-4o`) | Architecture plan (`PLAN.md`) and tracked issue creation |
| `implement` | `builtin-coder` | Anthropic `claude-sonnet-4-6` (or OpenAI `gpt-4o`) | Jailed per-file code generation (`rules.py`, `extractor.py`, `app.py`, `test_unit.py`) |
| `examine` | `isolated-examiner` | Independent second provider (`gpt-4o` vs `claude-sonnet-4-6`) | Process-isolated black-box holdout tests and honest `coverage_map.json` from `mold.yaml` only |
| `evaluate` | `deterministic-gate` | `deterministic:pytest+ast-mutation` | Runs holdout suite on exact `git archive` snapshot, `pass^3` repeats, and AST mutation tests |
| `practice` | `practice-copy-check` | The app's own `runtime_extract` model | Runs a new product that passed the gate against the client's practice services |
| `deploy` | `blue-green-deployer` | `deterministic:uvicorn-blue-green` | Immutable snapshot deployment, health gate, atomic switchover, graceful drain, rollback |
| `runtime_extract` | `app-extractor` | `gpt-4o-mini` (or `claude-haiku-4-5`) | Low-cost, tool-less structured fact extraction for customer text only |

On Friday the models were GPT Sol (`openai/gpt-6.2-sol`) for `discover`, `analyse`, `implement` and `runtime_extract`, and Claude Opus (`anthropic/claude-opus-5.5`) for `examine`, both through OpenRouter (`ledger/stages.jsonl`). The defaults in this table were never used in a graded run.

### OpenRouter

It speaks the OpenAI format, so it needs only the OpenAI variables. Name every model, because the defaults carry no provider prefix:

```bash
export OPENAI_BASE_URL="https://openrouter.ai/api/v1" OPENAI_API_KEY="sk-or-..."
export HARNESS_BUILDER_PROVIDER=openai HARNESS_EXAMINER_PROVIDER=openai
export HARNESS_OPENAI_MODEL="openai/gpt-6.2-sol" HARNESS_OPENAI_FAST_MODEL="openai/gpt-6.2-sol"
export HARNESS_BUILDER_MODEL="openai/gpt-6.2-sol" HARNESS_EXTRACTOR_MODEL="z-ai/glm-5.3-flash"
export HARNESS_EXAMINER_MODEL="anthropic/claude-opus-5.5"
```

The live app gives each model call 6 s, then reads the ticket with its own patterns. Before a run that counts, time about ten extraction calls
with the model in `HARNESS_EXTRACTOR_MODEL`. If several come near 6 s, choose a faster model. Friday's runs used GPT Sol here; the setting above was chosen
afterwards by a trial of both (`tools/reading_trial.py`, *Routing Changes* in `RESULTS.md`) because it costs a seventeenth as much, and no graded run has used it.
In that trial 4 of its 57 reads took 5.5 to 6.9 s, and GPT Sol's slowest 3.5 s: if your own timing looks like that, set `openai/gpt-6.2-sol`.

This cheaper set is for trying the harness out, not for a run that counts: rehearsals 9 and 10 in `REHEARSALS.md` used it and were stopped
without a release. The only set that has released a product in a full rehearsal is rehearsal 5's, with `z-ai/glm-5.3-flash` as the builder, and that product passed
11 of 18 shift checks. `:floor` asks OpenRouter for the cheapest host:

```bash
export HARNESS_BUILDER_MODEL="z-ai/glm-5.3:free" HARNESS_OPENAI_MODEL="z-ai/glm-5.3-flash:floor"
export HARNESS_EXAMINER_MODEL="deepseek/deepseek-v4.1-flash-1214:floor"
export HARNESS_EXTRACTOR_MODEL="z-ai/glm-5.3-flash:floor" HARNESS_OPENAI_FAST_MODEL="z-ai/glm-5.3-flash:floor"
export HARNESS_REASONING_EFFORT="low,deepseek=none"
```

`HARNESS_REASONING_EFFORT` is sent as `reasoning.effort`: one word for every model, or `name=effort` for those that differ. GLM
refuses `none`; DeepSeek with `low` spent its whole answer on hidden reasoning. Leave it unset for gateways that do not know the field.
A call that stays rate limited makes its last try with `HARNESS_OPENAI_MODEL`, so free models need a paid one there.

With no credit for DeepSeek, `HARNESS_EXAMINER_MODEL="z-ai/glm-5.3:free"` costs nothing (rehearsals 11 and 12), but rate limits stopped the repairs and
rehearsal 12 ended in the safe fallback. The same model then writes
the product and its checks, so they can share a misreading (CLAIMS.md gap 12).

## Running Tests

```bash
.venv/bin/pytest -v
```

`tests/rehearse_unseen_client.py` builds an invented client with a real model and runs a small shift and a change order against a mock world. It costs money, so pytest does not collect it; `REHEARSALS.md` records each time it was run. `tests/rehearse_larkspur.py` does the same for a stand-in of Friday's client.

## My Contribution

I directed this project and made its main decisions. The code was written with Claude Code, under my direction.

- I decided when to rehearse, when to stop a run, and when to start each graded attempt.
- I chose to publish the harness, its products and their checks openly.
- I had independent models grade the repository blind, and had the weaknesses they found corrected or disclosed in `CLAIMS.md`.

## Attribution & Reused Work

- **Written with:** Claude Code, an AI coding assistant, directed by the repository's owner.
- **Own work:** All code under `src/delivery_harness/` and `tests/` was written specifically for this harness (Standard Webhooks signing and verification, relay client, world MCP client, discovery/mold synthesizer, jailed builder, process-isolated holdout harness & examiner, AST mutation release gate, blue-green deployer, shared SQLite commit-after-act runtime with approval guard, and local Sim Hours simulator).
- **Open-source libraries:** `fastapi`, `starlette`, `uvicorn`, `mcp` (`>=2.3,<3`, official Model Context Protocol Python SDK), `httpx`, `pydantic`, `pyyaml`, `pytest`.
