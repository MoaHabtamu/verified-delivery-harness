# Checks of the submitted runs

Copies of the checks each release of the two submitted products had to pass, taken after the runs from the commits named as
`examiner_commit_sha` in `gate_reports/`. `coverage_map.json` says which check covers which rule. During a run the checks live in a separate
repository outside the builder's folder (`DESIGN.md`, section 4), published afterwards as
[larkspur-pantry-063a36-checks](https://github.com/w2-Harness-bot/larkspur-pantry-063a36-checks) and
[halden-trail-766ba5-checks](https://github.com/w2-Harness-bot/halden-trail-766ba5-checks). They need the files of that repository to run.

The `revised-*.diff` files show what the examiner changed in its own checks after a build had failed them (`git diff` of the two commits in the
checks repository). The one in `larkspur-pantry-063a36-v2` let a mistake through: see `CLAIMS.md`, gap 3.

`reruns/` holds the output of runs made by hand after attempt 4: the released versions against their own checks with one thing changed, which the
first line of each file names. `CLAIMS.md` (gaps 1 and 3) quotes them. The three `planted-*.txt`
files are lists made by `tools/plant_every_bug.py`: every small bug put into a release's `rules.py` that its checks did not notice.
`extra_checks.py` holds four checks written after attempt 4 for cases the releases' own checks leave out; the two `*-with-extra-checks.txt` files are
its output for the released v1 and v2. To run it, copy it as `test_extra.py` into the checks repository.

`second_review.json` is a test made after the runs. The harness has since gained a step in which the builder's model (GPT Sol) judges each check the
examiner changed. We ran that step on the three real revisions, seven calls in all, for about $0.08. Each entry names the changed checks, what the step
wrote to the ledger, and its cost. It put back the loosened check of v2 in three runs out of three, and most of the changed checks of v1 as well.

`reading_trial.json` is a trial made after the runs to choose the model that reads tickets. `tools/reading_trial.py` gave the released v2's own reading
code 19 messages, three times each, with GPT Sol and with GLM 5.3 flash. Three messages are real tickets of Friday; the other 16, and all the right readings,
are ours. Each entry has the message, the right reading, the model's, whether the gateway answered, the time and the cost. Earlier tries are left out: in those
the gateway refused many GPT Sol calls, because our account may send it only 20 a minute.

`reruns/rule_gap_checks.py` holds 14 checks written after attempt 4 for whole cases that v2's released checks leave out, with the expected results
taken from its mold. `rule_gap_plant.py` removes or breaks one rule at a time; `v2-rule-gaps-planted.txt` is its output, and
`v2-rule-gaps-live-limit.txt` is the 14 checks with the 20.00 limit v2 went live with. None of this took part in a gate or a release.

`untested_cases.json` is a trial of the step the harness has since gained to find cases without a check, made on the released v2's rules and checks: what it named
in three tries, the checks written for them, and the cost. `reruns/v2-checks-the-new-step-added.py` holds the checks of the one writing we evaluated, and the `.txt`
beside it how they did against v2 and six broken copies of it. None of this took part in a gate or a release.
