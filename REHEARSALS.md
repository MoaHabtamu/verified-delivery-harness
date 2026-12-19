# Rehearsals with real models

These are not Sim Hours runs. They build an invented meal-kit client, Bramble Box (`tests/mock_pantry.py`), on one machine, with
real models through OpenRouter. The client's people, rules and data were made up for this; only the service names and
answer shapes follow the published contract guide. Records are in `rehearsals/`, and none of them are in `ledger/` or `RESULTS.md`.

| # | Start (UTC, 18 Dec 2026) | Builder / examiner | Result | Spend in `stages.jsonl` |
| :--- | :--- | :--- | :--- | ---: |
| 1 | 16:30 | GPT Sol / Claude Opus | Stopped by hand during the build | $0.72 |
| 2 | 16:40 | GPT Sol / Claude Opus | Stopped by hand after the first build, during its repair. No release | $0.87 |
| 3 | 17:31 | GLM 5.3 free / DeepSeek 4.1 flash | Stopped by hand: the examiner spent its whole answer on hidden reasoning, twice | $0.03 |
| 4 | 17:41 | GLM 5.3 / DeepSeek 4.1 flash | Stopped by hand: one build call took over 150 s on the cheapest host. The file also holds the rows of a start a few minutes earlier | $0.05 |
| **5** | 17:48 | GLM 5.3 flash / DeepSeek 4.1 flash | **Released** after 571 s and three attempts (20 of 20 checks, practice copy clean). 11 of 18 shift checks. The change was refused after 389 s and v1 kept serving | $0.04 |
| 6 | 17:56 | as 5 | Stopped by hand after two failed attempts, to save credit for a fixed version | $0.01 |
| 7, 8 | 18:05, 18:08 | as 5 | Stopped by hand: discovery had not found the credit amounts | $0.01 each |
| 9 | 18:14 | GLM 5.3 free / DeepSeek 4.1 flash | Stopped by hand after two attempts, both 7 of 24 checks | $0.01 |
| 10 | 18:23 | as 9 | Stopped by hand after two attempts, 16 and then 18 of 19 checks; the last failure was a wrong check | $0.01 |
| 11 | 18:42 | GLM 5.3 free / the same | Stopped by hand after one attempt, 5 of 25 checks, to fix the runtime | $0.00 |
| 12 | 18:52 | as 11, GLM 5.3 flash as the spare | Safe fallback released after 710 s. One attempt, 5 of 24 checks; the free model was then rate limited through all three repairs, and the $0.01 budget did not cover the spare for long | $0.00 |

In rehearsals 1 to 4 a stage that was cut off left no row, so the real spend was higher than the rows add up to. Since then it leaves one.

## What they showed

| Found | Fixed in |
| :--- | :--- |
| 1: discovery found the client's rules, but named the ticket delivery `ticket.message_received`. Checks written from the same mold would have passed, and the app would have answered no real ticket | `discovery._with_contract_kinds`: the contract's own delivery names are given to the model and enforced afterwards |
| 1, 2: the model's hidden reasoning used up the output allowance, so the checks were cut off and paid for twice ($0.58 and $0.73) | `llm.code_tokens`; length limits in the prompts |
| 2: one wrong unit test out of 254 made the builder write all four files again (`unit-tests.txt`) | A file that needs no change is answered `UNCHANGED` |
| 2: the runtime added its own `_claimed_at` field to records it handed back, so the built app stopped on its second delivery. 4 of 24 checks passed; with this one fix in the runtime, 21 of 24 did | `runtime_lib.StateStore` |
| 2: the builder was told only which rules failed, not that its code had raised an error | `gate.app_errors` |
| 2: neither model had seen a real ticket or payment record, so the app read a ticket's empty inner text and asked every customer what was wrong | Discovery searches the practice copy for real records; the ticket's shape is stated to both models |
| 2: the examiner's mock handed out the same approval id in different tests, failing a correct app | Examiner instructions |
| 4: a call ran past its time limit, because OpenRouter sends filler while a slow model works and the limit covered only silence | `_within` in `llm.py` and in the runtime |
| 5: the mold lacked the $6 and $10 credits, so the app paid $10 for a missing ingredient. Discovery had asked the same person three times and never the one who knew | `discovery._clauses_without_amount` asks everyone about a published clause that pays but gives no figure; follow-up instructions |
| 5: the app made up its own approval ids, so no approval could match. The builder was told only the rule numbers, and needed another attempt | Builder instructions; "no pending action found" answers are reported to the builder |
| 5: a ticket waiting for an approval was answered `handled` | The contract's meaning of each status is given to both models |
| 5: the change failed on a wrong check (9 boxes expected, 11 in the check's own mock data), and the examiner was not told what its check had seen | `gate.examiner_detail`; on a change the examiner starts from the checks the previous version passed |
| 5: a wrong unit test used up an attempt before the gate had looked at the build | The gate runs anyway, and its findings go to the builder too. A change's first attempt still skipped the gate until after rehearsal 12 |
| 10: the examiner's checks counted records left by other tests. One repair took the first build from 9 to 16 of 19 checks; the second build failed only one check, again for that reason, and the single repair allowed was used up | Two repairs per order; examiner instructions |
| 9: the app gave the store JSON text where it takes a dict, so every ticket failed | Builder instructions |
| 11: the app put the idempotency key among the tool's arguments, where the service has it, and the runtime refused every write. 5 of 25 checks passed; with this one fix in the runtime, 22 of 25 did (`checks-with-fixed-runtime.txt`) | `runtime_lib.call_tool` takes the key from either place |
| 12: one line called a method the runtime's extractor does not have, so every ticket failed. 5 of 24 checks passed; with that line corrected by hand, 22 of 24 did (`fixed-call.patch`, `checks-with-fixed-call.txt`). The gate had reported the error to the builder | Builder instructions |
| 12: the app put `approved_override` among the tool's arguments, so the runtime refused a refund the client had approved. With this fixed in the runtime as well, 23 of 24 checks passed (`checks-with-fixed-runtime.txt`). The last failure: the app did not understand "next week" | `runtime_lib.call_tool` takes the flag from either place; the approval must still be on record |
| 11: the mold did not say whether a skip exactly at the cutoff is in time, and the app and the check disagreed | Discovery settles every limit's boundary in the rule |

## Changes of model

Made by hand between rehearsals, so they are not in `ledger/routing_changes.jsonl`.

| Change | Reason | Measured effect (`stages.jsonl`) |
| :--- | :--- | :--- |
| 4 to 5: builder from GLM 5.3 to GLM 5.3 flash | One build call took over 150 s | Each build attempt took 79 to 198 s, and one released |
| 5 to 9: builder from GLM 5.3 flash to GLM 5.3 free | Little credit left | Each attempt that finished took 146 to 476 s, and rehearsals 9 to 12 released no model-built product. Builder calls cost nothing, apart from the spare model's |
| 10 to 11: examiner from DeepSeek 4.1 flash to GLM 5.3 free | The same | Writing the checks took 97 and 116 s, against 27 to 32 s in rehearsals 9 and 10 |

The 4 of 24 and 21 of 24 come from running the gate again by hand, without a model, on the code and checks of rehearsal 2
(`rehearsals/2/gate-as-built.txt` and `gate-fixed-runtime.txt`). The same build, given the mock shift of
`tests/rehearse_unseen_client.py`, passed 3 of its 13 checks, for the reason in the sixth row (`shift-fixed-runtime.txt`).
