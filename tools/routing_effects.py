#!/usr/bin/env python3
"""Logs each change of route in ledger/routing_changes.jsonl, with its effect summed from the records. `delivery-harness report` puts them in RESULTS.md."""
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from delivery_harness.ledger import LedgerStore  # noqa: E402
from delivery_harness.models import utc_now_iso  # noqa: E402

REPLAYS = "rehearsals/13/replays"


def spent(where: list[tuple[str, str]], stage: str, model: str = "") -> tuple[int, float, float]:
    """Rows, dollars and seconds of one stage. `where` names files with the product or order each row must have."""
    found = [r for path, only in where for r in map(json.loads, (ROOT / path).read_text(encoding="utf-8").splitlines())
             if r["stage"] == stage and only in (r["product_id"] + " " + r["order_id"]) and model in r["model"]]
    return len(found), sum(r["cost_usd"] for r in found), sum(r["duration_s"] for r in found)


def each(where: list[tuple[str, str]], stage: str, model: str = "") -> str:
    n, cost, secs = spent(where, stage, model)
    return f"{n} run{'s' * (n > 1)} of the stage, {secs / n:.1f} s and ${cost / n:.3f} each"


def read_by_model() -> str:
    """What the model's reading of tickets cost and gave in the two attempts that ran to their end, from deliveries/ and Sim Hours' list of wrong outcomes."""
    grades = {r["run_id"]: r for r in json.loads((ROOT / "ledger/sim_hours_grades.json").read_text(encoding="utf-8"))["runs"]}
    cost, secs, held, right, n, total, rest = 0.0, 0.0, 0.0, 0, 0, 0, []
    for run in ("01a28f52-e0b8-739c-9445-0b059db702cb", "01a28ffb-6b06-74ba-b4b8-21ab8afa3bc4"):
        wrong = {m["case"] for m in grades[run]["misses"] if m["axis"] == "outcome_correctness"}
        log = list(map(json.loads, (ROOT / "deliveries" / f"{run}.jsonl").read_text(encoding="utf-8").splitlines()))
        hold = {d["request_id"]: d for d in log if d["served_by_version"] == "harness-hold"}
        for d in log:
            total += 1
            if d["cost_usd"]:
                n, cost, secs = n + 1, cost + d["cost_usd"], secs + d["latency_ms"] / 1000
                if h := hold.get(d["request_id"].removesuffix(":after-change")):
                    held += h["latency_ms"] / 1000 + (datetime.fromisoformat(d["timestamp"]) - datetime.fromisoformat(h["timestamp"])).total_seconds() - d["latency_ms"] / 1000
                right += d["request_id"].removesuffix(":after-change") not in wrong
            elif d["kind"] == "ticket.created" and d["status"] == "handled" and not d["cached_replay"]:
                rest.append(d["latency_ms"] / 1000)
    return (f"{n} of {total} delivery rows used it, ${cost / n:.4f} and {secs / n:.1f} s each, against {sum(rest) / len(rest):.1f} s for a ticket handled without it. These are the app's own times; one of the {n}, `LK-25`, had also been held {held:.0f} s for the change. Of the ${cost:.4f} they cost together, $0.0105 is an estimate for one call of attempt 3's `LK-19` that timed out; without it they cost ${(cost - 0.01046) / n:.4f} each. "
            f"Sim Hours marked {n - right} of those {n} tickets wrong (`LK-19`, once in each attempt). Attempt 2, which we ended early, used it once more (`LR-1`, $0.0005)")


def changes() -> list[tuple[str, str, str, str, str]]:
    """Stage, route before, route after, reason, measured effect."""
    live = "ledger/stages.jsonl"
    plan_before = [(f"{REPLAYS}/2-change/ledger/stages.jsonl", "ord-2"), (f"{REPLAYS}/3-change-with-edits/ledger/stages.jsonl", "ord-2"), ("rehearsals/15/stages.jsonl", "change")]
    plan_after = [("rehearsals/16/stages.jsonl", "change"), (live, "larkspur-pantry-063a36 larkspur-change-1")]
    n, cost, secs = spent([(live, "0f1e14")], "implement", "gpt-6.2-sol")
    _, fcost, _ = spent([(live, "0f1e14")], "implement", "safe-degraded-fallback")
    free = [("rehearsals/12/stages.jsonl", "")]
    paid = [("rehearsals/13/stages.jsonl", "")]
    rows = list(map(json.loads, (ROOT / live).read_text(encoding="utf-8").splitlines()))
    k = next(i for i, r in enumerate(rows) if r["model"] == "safe-degraded-fallback")
    when = [datetime.fromisoformat(r["timestamp"]) for r in rows[k - 1:k + 1]]
    fallback = f"${fcost:.2f}, built {(when[1] - when[0]).total_seconds():.2f} s after the last failed gate, then {rows[k + 2]['duration_s']:.1f} s to check it and go live ({rows[k + 1]['duration_s']:.1f} s of that for the check)"
    return [
        ("analyse, change orders", "GPT Sol", "no model: the change's plan is written from its rules (change-notes)",
         "In force from rehearsal 16 (19 December, 20:00 UTC). In rehearsal 15 the change ran out of time, and a plan that only repeats the new rules needs no model",
         f"Before: {each(plan_before, 'analyse')} (replays 2 and 3 of rehearsal 13, rehearsal 15). After: {each(plan_after, 'analyse')} (rehearsal 16, attempt 4). Both changes planned this way passed the gate and went live"),
        ("implement, attempt 1", "GPT Sol", "safe-degraded-fallback, chosen by the harness itself",
         "In force from 19 December, 14:59 UTC, for that release only. Every one of its five builds had failed the checks",
         f"Before: {n} builds, {secs:.0f} s and ${cost:.2f}, at most 17 checks passed (of 34, later 35), nothing to release. After: {fallback}, released. It moves no money, 1 of 42 outcomes was right and the run scored 42 (`ledger/sim_hours_grades.json`)"),
        ("implement and examine", "GLM 5.3 free for both (two repairs by GLM 5.3 flash)", "GPT Sol builds, Claude Opus writes the checks",
         "In force from rehearsal 13 (19 December, 03:41 UTC). The free model's builds kept failing, and it was rate limited through its repairs",
         f"Rehearsal 12 against 13. Before: building ${spent(free, 'implement')[1]:.3f}, checks {each(free, 'examine')}, best build 5 of 24 checks; three of the four builds were cut off by the rate limit (HTTP 429), so this says more about the limit than about the model. After: building ${spent(paid, 'implement')[1]:.2f}, checks {each(paid, 'examine')}, three builds passed all 45 checks. The checks ran once before and three times after. Neither rehearsal released a model's build. The harness also changed in between, so not all of this is the models' doing"),
        ("discover, analyse, examine, implement", "the Halden Trail template, no model", "GPT Sol, with Claude Opus for examine",
         "In a graded run from attempt 1 (19 December, 14:30 UTC). The template knows only Halden Trail; without a model a new client gets the safe fallback",
         "Interim runs against Friday. Before: $0.00 and 264 to 370 s for each first version. After: $3.08 to $4.17 and 1,498 to 1,949 s for each first version a model built (table above). On Larkspur Pantry the fallback scored 42 (attempt 1, stopped early) and the models' apps 61, 84 and 96. The harness was improved between attempts too"),
        ("runtime_extract", "no model: the template reads tickets with fixed patterns", "GPT Sol, asked only when the app cannot read a ticket by itself",
         "In a graded run from attempt 1 (19 December, 14:30 UTC). The patterns were written for Halden Trail, and the wording of a new client's tickets is not known beforehand",
         f"Interim runs against Friday. Before: $0.00, no ticket read by a model in either interim run. After, in attempts 3 and 4: {read_by_model()}"),
        reviewer(),
        reader(),
        marker(),
        gap_finder(),
    ]


def reviewer() -> tuple[str, str, str, str, str]:
    """The one change with a trial made for it: the new step was run on the real revisions of attempt 4."""
    tried = json.loads((ROOT / "checks_record" / "second_review.json").read_text(encoding="utf-8"))
    v2, v1 = ([t for t in tried if t["version"] == v] for v in ("v2", "v1"))
    loose = "test_missing_combined_over_20_needs_aoife"
    found = sum(f"put back {loose}" in t["result"] for t in v2)
    first = next(t for t in v1 if len(t["changed"]) > 1)
    undone = sum(name in first["result"].split("put back")[1] for name in first["changed"])
    n = len(tried)
    return ("examine, review of changed checks", "nobody: the examiner's change to its own check was used as it was", "GPT Sol judges each check Claude Opus changed",
            "Added after attempt 4, where a changed check let a real mistake into v2. No graded run has used it",
            f"Trial on the three real revisions of attempt 4, {n} calls (`checks_record/second_review.json`). Before: the loosened check of v2 was used and the mistake released. "
            f"After: it was found and put back in {found} of {len(v2)} tries, for ${sum(t['cost_usd'] for t in tried) / n:.4f} and {sum(t['seconds'] for t in tried) / n:.1f} s a call. "
            f"It also put back {undone} of the {len(first['changed'])} checks changed in v1's first revision, so builds may need more attempts; that cost was not measured")


def reader() -> tuple[str, str, str, str, str]:
    """The one change decided by a trial of two models on the same messages (tools/reading_trial.py)."""
    tried = json.loads((ROOT / "checks_record" / "reading_trial.json").read_text(encoding="utf-8"))

    def said(model: str) -> str:
        mine = [t for t in tried if t["model"] == model]
        answered = [t for t in mine if t["answered"]]
        right = sum(t["read_as"] == t["right"] for t in answered)
        n = len(mine)
        return f"{right} of {n} read right, {n - len(answered)} without an answer, ${sum(t['cost_usd'] for t in mine) / n:.5f} and {sum(t['seconds'] for t in mine) / n:.1f} s a message (slowest {max(t['seconds'] for t in mine):.1f} s)"

    return ("runtime_extract, recommended setting", "GPT Sol", "GLM 5.3 flash, set in the README",
            "Decided on 20 December by a trial, after the last graded run; no graded run has used it. The app asks for one kind from a list and a quote, which needs no strong model, and GPT Sol had been chosen without a comparison",
            f"Trial with the reading code of the released v2, {len({t['message'] for t in tried})} messages three times each (`checks_record/reading_trial.json`), three of them real tickets. "
            f"Before, GPT Sol: {said('openai/gpt-6.2-sol')}. After, GLM 5.3 flash: {said('z-ai/glm-5.3-flash')}. The other messages are our own wording, so this shows a lower cost on these messages, not a better score")


def marker() -> tuple[str, str, str, str, str]:
    """The new step that reads a mold against its interview, tried on the submitted one (tools/mark_molds.py)."""
    tries = [json.loads((ROOT / "molds" / "marked-afterwards" / f"v1-try-{n}.json").read_text(encoding="utf-8")) for n in (1, 2, 3)]
    found = " and ".join([", ".join(str(len(t["marked"])) for t in tries[:2]), str(len(tries[2]["marked"]))])
    return ("discover, second reading of the mold", "nobody: the model that wrote the mold marked its own guesses", "Claude Opus reads what GPT Sol wrote",
            "Decided on 20 December by a trial, after the last graded run; no graded run has used it. GPT Sol left guesses unmarked inside rules that cite a real answer",
            f"Trial on the submitted v1 mold and its interview, {len(tries)} tries (`molds/marked-afterwards/`). Before: no guess marked inside its 15 rules that cite a source. "
            f"After: {found} marked, for ${sum(t['row']['cost_usd'] for t in tries) / 3:.2f} and {sum(t['row']['duration_s'] for t in tries) / 3:.0f} s a try; 14 or 15 of the 20 on our hand-made list each time (`molds/README.md`)")


def gap_finder() -> tuple[str, str, str, str, str]:
    """The new step that looks for cases without a check, tried on the released v2's checks."""
    trial = json.loads((ROOT / "checks_record" / "untested_cases.json").read_text(encoding="utf-8"))
    named, wrote = trial["naming"], trial["writing"][-1]
    return ("examine, cases without a check", "nobody: the examiner judged its own coverage", "GPT Sol names them, Claude Opus writes checks for them",
            "Decided on 20 December by a trial, after the last graded run; no graded run has used it. Whole cases of v2 had no check, and it was released",
            f"Trial on the released v2's 54 checks, with six rules broken one at a time. Before: one of the six was noticed. After: five, with {len(wrote['checks'])} added checks, for "
            f"${sum(t['cost_usd'] for t in named) / len(named) + wrote['cost_usd']:.2f} and {sum(t['seconds'] for t in named) / len(named) + wrote['seconds']:.0f} s. Two of the added checks fail on a good app too, "
            "which would cost a repair of the checks (`checks_record/reruns/v2-checks-the-new-step-added.txt`)")


NOTE = ("These nine changes were made in the code or settings between runs, or by the fallback. The last four were decided on 20 December, after the runs, and logged then. The others were logged afterwards, on the same day, by `tools/routing_effects.py` through the ledger's own "
        "`record_routing_change`: \"Logged at\" is that moment, and each reason says when the change took effect. The figures are summed from the records by the same tool; one run of a stage can make several model calls.\n")


def log() -> None:
    """Write ledger/routing_changes.jsonl again; a change already logged keeps the time it was first logged."""
    path = ROOT / "ledger" / "routing_changes.jsonl"
    before = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    logged = {(r["stage"], r["new"]): r["timestamp"] for r in before}
    ours = {(stage, new) for stage, _, new, _, _ in changes()}
    path.write_text("".join(json.dumps(r) + "\n" for r in before if (r["stage"], r["new"]) not in ours), encoding="utf-8")  # rows the harness wrote itself stay
    store = LedgerStore(ROOT / "ledger", ROOT / "deliveries", ROOT)
    for stage, previous, new, reason, effect in changes():
        store.record_routing_change(timestamp=logged.get((stage, new), utc_now_iso()), stage=stage, previous=previous, new=new, reason=reason, measured_effect=effect)


if __name__ == "__main__":
    log()
    (ROOT / "ledger" / "routing_note.md").write_text(NOTE, encoding="utf-8")
