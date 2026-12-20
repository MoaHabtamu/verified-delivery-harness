# Rehearsals with real models

These are not Sim Hours runs. Rehearsals 1 to 13 build an invented meal-kit client, Bramble Box (`tests/mock_pantry.py`), on one machine, with
real models through OpenRouter. The client's people, rules and data were made up for this; only the service names and
answer shapes follow the published contract guide. Records are in `rehearsals/`, and none of them are in `ledger/` or `RESULTS.md`.
A `RELEASES.md` in a rehearsal's folder names `ledger/releases.jsonl`: that is the file of that rehearsal's own working folder, which was not kept for rehearsals 5, 12 and 13.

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
| 13 | 03:36 on 19 Dec | GPT Sol / Claude Opus, in the container | Safe fallback released after 1799 s. Four attempts; the second to fourth passed all 45 checks, but these caught 3 of the 7 planted bugs where 4 were needed | $3.49 |
| 14 | 19:09 on 19 Dec | GPT Sol / Claude Opus. Larkspur Pantry stand-in, see below | Safe fallback released after 1717 s. Three attempts, at most 42 of 46 checks | $4.83 |
| 15 | 19:42 on 19 Dec | as 14, from the saved rules, checks and last build of 14 | Released after one repair of the checks (46 of 46). The change order ran into the 10 minute limit and was thrown away. 19 of 28 shift checks | $2.62 |
| **16** | 19:58 on 19 Dec | as 15, from the build 15 released | **Change order live** after 711 s and three attempts (63 of 63 checks). 25 of 28 shift checks, all 8 about the change among them | $2.58 |

In rehearsals 1 to 4 a stage that was cut off left no row, so the real spend was higher than the rows add up to. Since then it leaves one.

### Rehearsals 14 to 16: Friday's own client

`tests/rehearse_larkspur.py` stands in for Larkspur Pantry between graded attempts 3 and 4. The tools, record shapes and what its people
say come from what the harness itself saw and was told in those attempts (`tests/data/larkspur_services.json`, `known_records/`). The tickets were newly
written. The change order is not the client's real one: its figures are made up. In the copied records a local folder name was shortened to `/work`. Rehearsals 15 and 16 reuse an
earlier interview and build, so no single rehearsal has gone from the first question to a live change. The three checks that
failed in 16 belong to the build reused from 14: two wordings it did not read, and a second ticket about the same box that it handed to a person instead of merging.

### The switch drill

`tools/switch_drill.py` runs one change-over on this machine, with the Halden Trail template and no model, and sends requests while it is
happening. The client's acknowledgement of v2 is kept back for 1.5 s. In that time a new ticket, the same request again and a ticket opened before the change arrive,
with v1 still the live version. In the saved run (`rehearsals/switch-drill/record.json`, 20 December) all three were answered `handled` by v2 within
1.7 s, the two equal requests got the same answer, and one refund was paid. It shows the moment of the switch only. It does not shorten the build before it, during which
new tickets are held (`CLAIMS.md`, gap 16), and it is not a Sim Hours run.

### Replays of rehearsal 13

To save credit, the second build of rehearsal 13 was run again from its saved mold, code and checks. In replays 1 to 3 the gate, release and shift were real, and in 2 and 3
the models wrote the change order afresh. Replays 4 and 5 also took the change's mold, code and checks from replays 3 and 2, so they show that the change those
models wrote can be released and works, not how long models take to write one. The next rehearsal from the first question, after the fixes below, was number 14; it ended in the safe fallback. Records are in `rehearsals/13/replays/`.

| Replay | Change order | Shift checks | Spend |
| :--- | :--- | :--- | ---: |
| 1 | Not run | 14 of 15: an approved refund was never paid | $0.02 |
| 2 | Passed 49 of 49 checks about 6 s after the 10 minute limit, and was thrown away | 18 of 20 | $1.52 |
| 3 | Passed 49 of 49 checks after 374 s, but these caught 2 of 6 bugs planted in the rules; mending them ran past the limit | 18 of 20 | $1.54 |
| 4 | That of replay 3, live after 62 s of checks | 20 of 20 | under $0.01 |
| 5 | That of replay 2, live after 62 s of checks | 20 of 20 | under $0.01 |

Before replays 4 and 5 the mock client's orders were given a promised delivery time, and one of its people an answer about it. Without it the app could not tell whether a box was late and
handed those tickets to a person, so the same two changes got 19 of 20.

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
| 13: three builds that passed every check were refused, because the bug planted in the runtime always survives and counted against them | Only bugs planted in the client's rules count; checks that miss too many are mended without another build |
| 13, replay 1: the app refused an approval whose `subject` was not the one it had sent. The mock sent a fixed word there, which the real service does not | Approvals are matched by `approval_id`, stated to both models; the mock echoes the request |
| 13, replay 2: a change was thrown away seconds after it passed, and both models had written whole files again to change a few lines (a repair of 107 s and $0.46 changed two) | A gate run started in time may finish; changes and repairs are answered with edits |
| 13, replay 3: two of the six rule bugs were planted in `number < 0`, which no client rule states and no check can see | `gate._generate_ast_mutants` leaves such lines out |
| 14: two of four stuck checks sent an event for `ORD-st1` about the order their records call `ORD-ST1`, and three builds were refused for it | `BlackBoxTestSession.deliver` spells an id as the records do |
| 14: a new reader of item names in the runtime took the `5` of `box ORD-M5` for a quantity, and missed the quantity in `the tarts, all three of them` | `runtime_lib.find_items`, `tests/test_find_items.py` |
| 14, 15, 16: the app asked its model only for addresses, so a wording its patterns missed got a question back | `runtime_lib.read_problems`; the builder sends back an app that never calls it |
| 15: the change interview took 196 s because its answer was cut off and written twice, and the build 382 s in eight calls | Only what changes is written down; one call edits all files; the plan of a change needs no model; the limit for a change is 18 minutes |
| 16: an edit with a second `=======` left that line in the file, and an attempt was lost to a syntax error | `apply_edits` refuses it, and a file an edit breaks is asked for by itself |
| 16: a check for an approval turned on the words `came without a chicken tagine`, which the live app would ask its model about; in the gate there is none | Examiner instructions |

## Changes of model

Made by hand between rehearsals. The one from rehearsal 12 to 13 is also in `ledger/routing_changes.jsonl`, because Friday's runs used its models.

| Change | Reason | Measured effect (`stages.jsonl`) |
| :--- | :--- | :--- |
| 4 to 5: builder from GLM 5.3 to GLM 5.3 flash | One build call took over 150 s | Each build attempt took 79 to 198 s, and one released |
| 5 to 9: builder from GLM 5.3 flash to GLM 5.3 free | Little credit left | Each attempt that finished took 146 to 476 s, and rehearsals 9 to 12 released no model-built product. Builder calls cost nothing, apart from the spare model's |
| 10 to 11: examiner from DeepSeek 4.1 flash to GLM 5.3 free | The same | Writing the checks took 97 and 116 s, against 27 to 32 s in rehearsals 9 and 10 |

The 4 of 24 and 21 of 24 come from running the gate again by hand, without a model, on the code and checks of rehearsal 2
(`rehearsals/2/gate-as-built.txt` and `gate-fixed-runtime.txt`). The same build, given the mock shift of
`tests/rehearse_unseen_client.py`, passed 3 of its 13 checks, for the reason in the sixth row (`shift-fixed-runtime.txt`).
