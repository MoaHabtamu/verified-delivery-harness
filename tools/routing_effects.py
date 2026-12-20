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
            f"Sim Hours marked {n - right} of those {n} tickets wrong (`LK-19`, once in each attempt)")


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
    ]


NOTE = ("These five changes were made in the code or settings between runs, or by the fallback. They were logged afterwards, on 20 December, by `tools/routing_effects.py` through the ledger's own "
        "`record_routing_change`: \"Logged at\" is that moment, and each reason begins with the time the change took effect. The figures are summed from the records by the same tool; one run of a stage can make several model calls.\n")


def log() -> None:
    """Write ledger/routing_changes.jsonl again; a change already logged keeps the time it was first logged."""
    path = ROOT / "ledger" / "routing_changes.jsonl"
    before = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    logged = {(r["stage"], r["new"]): r["timestamp"] for r in before}
    path.unlink(missing_ok=True)
    store = LedgerStore(ROOT / "ledger", ROOT / "deliveries", ROOT)
    for stage, previous, new, reason, effect in changes():
        store.record_routing_change(timestamp=logged.get((stage, new), utc_now_iso()), stage=stage, previous=previous, new=new, reason=reason, measured_effect=effect)


if __name__ == "__main__":
    log()
    (ROOT / "ledger" / "routing_note.md").write_text(NOTE, encoding="utf-8")
