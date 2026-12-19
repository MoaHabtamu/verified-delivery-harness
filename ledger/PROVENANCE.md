# Where these records come from

The records now in `ledger/`, `deliveries/`, `conversations/` and `gate_reports/`, and the rows in
`RELEASES.md` and `RESULTS.md`, come from the two graded Halden Trail runs of the interim submission
(16 December 2026). Both ran over the relay.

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

Friday's run and the sandbox run add their own rows here under their own run ids.
