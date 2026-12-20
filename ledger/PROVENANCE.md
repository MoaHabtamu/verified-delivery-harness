# Where these records come from

The records in `ledger/`, `deliveries/`, `conversations/` and `gate_reports/`, and the rows in
`RELEASES.md` and `RESULTS.md`, come from graded runs over the relay: the two Halden Trail runs of the
interim submission (16 December 2026) and Friday's Larkspur Pantry attempts (19 December 2026, UTC).

## Interim runs

| Sim Hours run | Product | Releases | Deliveries |
| :--- | :--- | :--- | ---: |
| `01a27fc8-3000-74e9-9a09-2acae14e2976` (run 1) | `halden-trail-0cb6fd` | v1 `bebe22c1`, v2 `9e5a6346` | 78 |
| `01a28000-bc76-7294-9758-49b255b10de6` (run 2, the submitted run) | `halden-trail-766ba5` | v1 `a0785412`, v2 `ede3b544` | 78 |

They were made by the interim build of this harness. That build had a different relay client, and its
changes were later merged into this repository (CLAIMS.md gaps 13 and 14). The files are copied without
edits. Tokens and secrets had already been redacted when they were written. The ledger JSONL files from the
two runs are joined in run order.

The product repositories these releases name (`repo_url` in `releases.jsonl`) are local `file://`
repositories on the machine that ran them. The commits listed above are in them.

They were published on GitHub afterwards.

## Friday's attempts

| Sim Hours run | Product | Releases | Delivery rows |
| :--- | :--- | :--- | ---: |
| `01a28eb2-5938-7084-b4cd-d7a07dc92e93` (attempt 1) | `larkspur-pantry-0f1e14` | v1 `104099f5` (safe fallback) | 174 |
| `01a28f00-3648-7003-868d-e6f51d4d7eeb` (attempt 2) | `larkspur-pantry-f3fb22` | v1 `50a221c8` | 119 |
| `01a28f52-e0b8-739c-9445-0b059db702cb` (attempt 3) | `larkspur-pantry-2a4ee5` | v1 `6c5c8de5` | 353 |
| `01a28ffb-6b06-74ba-b4b8-21ab8afa3bc4` (attempt 4, the best) | `larkspur-pantry-063a36` | v1 `28ecb0db`, v2 `8f0637bc` | 384 |

Made by this harness, each attempt with the code of its day; copied without edits after the run ended.

| Attempt | Harness commit that ran it |
| :--- | :--- |
| 1 | `e65995a` |
| 2 | `ef81d58` |
| 3 | `9c5b370` |
| 4 | `6dfb106` |

Checked on 20 December by comparing `src/` in the container image of each attempt with `src/` in that commit: no file differs. Later commits hold
the records of these runs, corrections and fixes; no graded run has used the code after `6dfb106`.

## Files added after the runs

- `sim_hours_grades.json`: the grade part of Sim Hours' own report on each of the six runs, and on one contract check (CLAIMS.md, gap 13). Two contract checks that scored 0 are listed with their run id, score and times only. The customers' tickets and the rest of each report were left out.
- `product_commits.jsonl`, `github_issues.jsonl`: exported from the product repositories and GitHub (CLAIMS.md, gap 25).
- `routing_changes.jsonl`, `routing_note.md`: written on 20 December, after the runs, by `tools/routing_effects.py` from the stage, delivery and grade records.

## Where the products are

Every commit in `RELEASES.md` is in a public repository of the GitHub App, with the product's checks beside it:

- https://github.com/w2-Harness-bot/halden-trail-0cb6fd and https://github.com/w2-Harness-bot/halden-trail-0cb6fd-checks
- https://github.com/w2-Harness-bot/halden-trail-766ba5 and https://github.com/w2-Harness-bot/halden-trail-766ba5-checks
- https://github.com/w2-Harness-bot/larkspur-pantry-0f1e14 and https://github.com/w2-Harness-bot/larkspur-pantry-0f1e14-checks
- https://github.com/w2-Harness-bot/larkspur-pantry-f3fb22 and https://github.com/w2-Harness-bot/larkspur-pantry-f3fb22-checks
- https://github.com/w2-Harness-bot/larkspur-pantry-2a4ee5 and https://github.com/w2-Harness-bot/larkspur-pantry-2a4ee5-checks
- https://github.com/w2-Harness-bot/larkspur-pantry-063a36 and https://github.com/w2-Harness-bot/larkspur-pantry-063a36-checks
