# Audit of the records

Written by `python tools/audit_records.py` from the files named in each section. Nothing here is typed by hand.

## Each release, traced

`ledger/releases.jsonl` against the product repository's own commit message (`ledger/product_commits.jsonl`), the stage rows, the issue ledger and the GitHub issue (`ledger/github_issues.jsonl`).

| Release | Commit | Commit names issue, run | Stage rows with this commit | Issue closed in ledger | GitHub issue opened by | Friday product released after it opened |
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

Everything above adds up.
