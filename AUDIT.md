# Audit of the records

Written by `python tools/audit_records.py` from the files named in each section. Nothing here is typed by hand.

## Each release, traced

`ledger/releases.jsonl` against the product repository's own commit message (`ledger/product_commits.jsonl`), the stage rows, the issue ledger and the GitHub issue (`ledger/github_issues.jsonl`).

| Release | Commit | Commit names issue, run | Stage rows with this commit | Issue closed in ledger | GitHub issue opened by | Friday product dated after Friday 06:00 UTC |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `halden-trail-0cb6fd v1` | `bebe22c1eb9d` | yes (#0001) | yes (implement, evaluate, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | not a Friday product |
| `halden-trail-0cb6fd v2` | `9e5a6346eef7` | yes (#0002) | yes (implement, evaluate, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | not a Friday product |
| `halden-trail-766ba5 v1` | `a0785412ae83` | yes (#0001) | yes (implement, evaluate, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | not a Friday product |
| `halden-trail-766ba5 v2` | `ede3b544a608` | yes (#0002) | yes (implement, evaluate, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | not a Friday product |
| `larkspur-pantry-0f1e14 v1` | `104099f582f8` | yes (#0001) | yes (implement, evaluate, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | yes |
| `larkspur-pantry-f3fb22 v1` | `50a221c8ffe3` | yes (#0001) | yes (implement, evaluate, practice, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | yes |
| `larkspur-pantry-2a4ee5 v1` | `6c5c8de598fc` | yes (#0001) | yes (implement, evaluate, practice, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | yes |
| `larkspur-pantry-063a36 v1` | `28ecb0db2489` | yes (#0001) | yes (implement, evaluate, practice, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | yes |
| `larkspur-pantry-063a36 v2` | `8f0637bc732e` | yes (#0002) | yes (implement, evaluate, deploy) | yes | yes (`w2-harness-delivery-bot[bot]`) | yes |

## Every product commit, failed builds included

Each commit in the product repositories (`ledger/product_commits.jsonl`) against its one `analyse` or `implement` row in `ledger/stages.jsonl`: same product, version, run, order and issue. *Checks* is what the gate counted for that commit (`gate_reports/`); two figures mean that the examiner changed its checks in between. Cost and time are of that one step, not of the whole release. Writing the checks, questions and gate runs have rows of their own.

| Commit | Product, version | Run | Order | Issue | Step | Made by | Cost | Seconds | Checks | Released |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |
| `b803565c47bf` | `halden-trail-0cb6fd` v1 | `01a27fc8…2976` | `halden-order-1` | #0001 | analyse: add mold and implementation plan for v1 | `template-planner` | $0.0000000 | 0.0 | - | no |
| `bebe22c1eb9d` | `halden-trail-0cb6fd` v1 | `01a27fc8…2976` | `halden-order-1` | #0001 | implement: implement v1 (attempt 1) | `deterministic-generator` | $0.0000000 | 1.1 | 10/10 | yes |
| `7377983bb14d` | `halden-trail-0cb6fd` v2 | `01a27fc8…2976` | `halden-change-1` | #0002 | analyse: add mold and implementation plan for v2 | `template-planner` | $0.0000000 | 0.0 | - | no |
| `9e5a6346eef7` | `halden-trail-0cb6fd` v2 | `01a27fc8…2976` | `halden-change-1` | #0002 | implement: implement v2 (attempt 1) | `deterministic-generator` | $0.0000000 | 1.1 | 10/10 | yes |
| `828d117b2148` | `halden-trail-766ba5` v1 | `01a28000…0de6` | `halden-order-1` | #0001 | analyse: add mold and implementation plan for v1 | `template-planner` | $0.0000000 | 0.0 | - | no |
| `a0785412ae83` | `halden-trail-766ba5` v1 | `01a28000…0de6` | `halden-order-1` | #0001 | implement: implement v1 (attempt 1) | `deterministic-generator` | $0.0000000 | 1.2 | 10/10 | yes |
| `3295b937d928` | `halden-trail-766ba5` v2 | `01a28000…0de6` | `halden-change-1` | #0002 | analyse: add mold and implementation plan for v2 | `template-planner` | $0.0000000 | 0.0 | - | no |
| `ede3b544a608` | `halden-trail-766ba5` v2 | `01a28000…0de6` | `halden-change-1` | #0002 | implement: implement v2 (attempt 1) | `deterministic-generator` | $0.0000000 | 1.1 | 10/10 | yes |
| `df88948e6dec` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | analyse: add mold and implementation plan for v1 | `openai/gpt-6.2-sol` | $0.0372835 | 21.1 | - | no |
| `cce81d2855bf` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 1) | `openai/gpt-6.2-sol` | $0.6839980 | 343.8 | 16/34, then 16/34 | no |
| `d3546aaa42fb` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 2) | `openai/gpt-6.2-sol` | $0.5241410 | 273.4 | 17/34, then 17/35 | no |
| `0cb11f0d7c20` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 3) | `openai/gpt-6.2-sol` | $0.4703315 | 271.7 | 17/35 | no |
| `096ff4d90f1e` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 4) | `openai/gpt-6.2-sol` | $0.4158115 | 204.9 | 17/35 | no |
| `e19469bfd51e` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 5) | `openai/gpt-6.2-sol` | $0.5133175 | 249.1 | 17/35 | no |
| `104099f582f8` | `larkspur-pantry-0f1e14` v1 | `01a28eb2…2e93` | `larkspur-order-1` | #0001 | implement: safe degraded fallback for v1 | `safe-degraded-fallback` | $0.0000000 | 0.0 | 1/1 | yes |
| `827ee871b754` | `larkspur-pantry-f3fb22` v1 | `01a28f00…7eeb` | `larkspur-order-1` | #0001 | analyse: add mold and implementation plan for v1 | `openai/gpt-6.2-sol` | $0.0461810 | 25.5 | - | no |
| `832f8606bdf3` | `larkspur-pantry-f3fb22` v1 | `01a28f00…7eeb` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 1) | `openai/gpt-6.2-sol` | $0.3990090 | 223.8 | 35/39, then 40/41 | no |
| `482e8a779926` | `larkspur-pantry-f3fb22` v1 | `01a28f00…7eeb` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 2) | `openai/gpt-6.2-sol` | $0.5051515 | 276.8 | 40/41, then 42/45 | no |
| `50a221c8ffe3` | `larkspur-pantry-f3fb22` v1 | `01a28f00…7eeb` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 3) | `openai/gpt-6.2-sol` | $0.5856050 | 298.5 | 45/45 | yes |
| `acf7d5acd3a1` | `larkspur-pantry-2a4ee5` v1 | `01a28f52…02cb` | `larkspur-order-1` | #0001 | analyse: add mold and implementation plan for v1 | `openai/gpt-6.2-sol` | $0.0475335 | 24.0 | - | no |
| `cb7084960da6` | `larkspur-pantry-2a4ee5` v1 | `01a28f52…02cb` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 1) | `openai/gpt-6.2-sol` | $0.4337365 | 259.4 | 28/34, then 34/35 | no |
| `637238c86674` | `larkspur-pantry-2a4ee5` v1 | `01a28f52…02cb` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 2) | `openai/gpt-6.2-sol` | $0.9199730 | 414.7 | 35/35 | no |
| `6c5c8de598fc` | `larkspur-pantry-2a4ee5` v1 | `01a28f52…02cb` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 3) | `openai/gpt-6.2-sol` | $0.3716515 | 106.9 | 35/35 | yes |
| `b3ffad495313` | `larkspur-pantry-063a36` v1 | `01a28ffb…3bc4` | `larkspur-order-1` | #0001 | analyse: add mold and implementation plan for v1 | `openai/gpt-6.2-sol` | $0.0567385 | 23.4 | - | no |
| `83de3f92b3a0` | `larkspur-pantry-063a36` v1 | `01a28ffb…3bc4` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 1) | `openai/gpt-6.2-sol` | $0.6181950 | 299.9 | 40/47, then 42/48 | no |
| `78f7c61aa231` | `larkspur-pantry-063a36` v1 | `01a28ffb…3bc4` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 2) | `openai/gpt-6.2-sol` | $0.1969160 | 110.0 | 46/48, then 47/48 | no |
| `28ecb0db2489` | `larkspur-pantry-063a36` v1 | `01a28ffb…3bc4` | `larkspur-order-1` | #0001 | implement: implement v1 (attempt 3) | `openai/gpt-6.2-sol` | $0.1309860 | 42.6 | 48/48 | yes |
| `98611150bfd2` | `larkspur-pantry-063a36` v2 | `01a28ffb…3bc4` | `larkspur-change-1` | #0002 | analyse: add mold and implementation plan for v2 | `change-notes` | $0.0000000 | 0.0 | - | no |
| `8f0637bc732e` | `larkspur-pantry-063a36` v2 | `01a28ffb…3bc4` | `larkspur-change-1` | #0002 | implement: implement v2 (attempt 1) | `openai/gpt-6.2-sol` | $0.1596060 | 62.7 | 53/54, then 54/54 | yes |

29 commits, 9 released. Every one agrees with its stage row: yes.

## Figures

`RESULTS.md` against sums made here from `ledger/stages.jsonl` and `deliveries/`.

| Figure | From the records | Agrees with `RESULTS.md` |
| :--- | ---: | :--- |
| Cost of all stages | $17.0864254 | yes |
| Time of all stages | 8436.70 s | yes |
| Cost and time of each of the 9 releases | sum $17.0864254 | yes |

## Every delivery and the version that answered it

`deliveries/<run>.jsonl`. A ticket that arrives during a change is *held*: it gets a first answer (`deferred`, logged as `harness-hold`) and is processed under `<request id>:after-change` once the new version is live.

| Run | Product | Rows by version | Held | Held, then processed by the new version | Held and never processed | Rows with no version | Still `deferred` in their last row |
| :--- | :--- | :--- | ---: | :--- | ---: | ---: | ---: |
| `01a27fc8-3000-74e9-9a09-2acae14e2976` | `halden-trail-0cb6fd` | v1 39, v2 39 | 0 | 0 | 0 | 0 | 20 |
| `01a28000-bc76-7294-9758-49b255b10de6` | `halden-trail-766ba5` | v1 40, v2 38 | 0 | 0 | 0 | 0 | 20 |
| `01a28eb2-5938-7084-b4cd-d7a07dc92e93` | `larkspur-pantry-0f1e14` | v1 174 | 0 | 0 | 0 | 0 | 138 |
| `01a28f00-3648-7003-868d-e6f51d4d7eeb` | `larkspur-pantry-f3fb22` | v1 119 | 0 | 0 | 0 | 0 | 93 |
| `01a28f52-e0b8-739c-9445-0b059db702cb` | `larkspur-pantry-2a4ee5` | v1 353 | 0 | 0 | 0 | 0 | 22 |
| `01a28ffb-6b06-74ba-b4b8-21ab8afa3bc4` | `larkspur-pantry-063a36` | harness-hold 39, v1 160, v2 185 | 39 | 39 (deferred 1, handled 38) | 0 | 0 | 4 |

Model cost of all deliveries: $0.0188360; agrees with `RESULTS.md`: yes.

Each of the 949 replies to a delivery in `ledger/relay_traffic.jsonl` was compared with the rows in `deliveries/`, for status and version. 3 have no matching row: `TK-120`, `TK-121`, `TK-136`, all in interim run 1. Their first answer, `deferred` while the change was put live, was not logged (`CLAIMS.md`, gap 16).

## Gate

The report of each released commit in `gate_reports/`. Which check covers which rule is in its `rule_coverage`.

| Release | Checks passed | Rules with a passing check | Rules without | Money checks run | Planted bugs caught | Planted bugs missed |
| :--- | ---: | ---: | :--- | ---: | ---: | :--- |
| `halden-trail-0cb6fd v1` | 10/10 | 12 | none | 3 times | 4 of 5 | MUT-NO-IDEMPOTENCY |
| `halden-trail-0cb6fd v2` | 10/10 | 13 | none | 3 times | 4 of 5 | MUT-NO-IDEMPOTENCY |
| `halden-trail-766ba5 v1` | 10/10 | 12 | none | 3 times | 4 of 5 | MUT-NO-IDEMPOTENCY |
| `halden-trail-766ba5 v2` | 10/10 | 13 | none | 3 times | 4 of 5 | MUT-NO-IDEMPOTENCY |
| `larkspur-pantry-0f1e14 v1` (safe fallback) | 1/1 | 0 | all: it hands every request to a person | - | - | - |
| `larkspur-pantry-f3fb22 v1` | 45/45 | 21 | none | 3 times | 4 of 7 | AST-FLIP-LTE, AST-BOUNDARY-LT, MUT-NO-IDEMPOTENCY |
| `larkspur-pantry-2a4ee5 v1` | 35/35 | 18 | none | 3 times | 4 of 7 | AST-BOUNDARY-LT, AST-FLIP-EQ, MUT-NO-IDEMPOTENCY |
| `larkspur-pantry-063a36 v1` | 48/48 | 20 | none | 3 times | 6 of 7 | AST-BOUNDARY-LT |
| `larkspur-pantry-063a36 v2` | 54/54 | 20 | none | 3 times | 6 of 7 | AST-BOUNDARY-LT |

## Molds

`molds/`, each copied from the released commit. `is_default: true` marks what nobody said; `molds/README.md` lists what those marks miss.

| Mold | Rules | Marked as default | Decisions | Marked as default | Rules or decisions without a reason | Without a source | Cites an answer that is not in `conversations/` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `halden-trail-0cb6fd-v1` | 12 | 0 | 4 | 4 | 0 | 0 | 0 |
| `halden-trail-0cb6fd-v2` | 13 | 0 | 4 | 4 | 0 | 0 | 0 |
| `halden-trail-766ba5-v1` | 12 | 0 | 4 | 4 | 0 | 0 | 0 |
| `halden-trail-766ba5-v2` | 13 | 0 | 4 | 4 | 0 | 0 | 0 |
| `larkspur-pantry-0f1e14-v1` | 16 | 4 | 4 | 4 | 0 | 0 | 0 |
| `larkspur-pantry-f3fb22-v1` | 21 | 4 | 4 | 4 | 0 | 0 | 0 |
| `larkspur-pantry-2a4ee5-v1` | 18 | 1 | 5 | 5 | 0 | 0 | 0 |
| `larkspur-pantry-063a36-v1` | 20 | 5 | 4 | 4 | 0 | 0 | 0 |
| `larkspur-pantry-063a36-v2` | 20 | 5 | 9 | 9 | 0 | 0 | 0 |

## Result

Everything above adds up, except the first answers to 3 tickets of interim run 1 that were not logged (named above).
