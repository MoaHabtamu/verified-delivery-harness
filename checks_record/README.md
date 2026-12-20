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
