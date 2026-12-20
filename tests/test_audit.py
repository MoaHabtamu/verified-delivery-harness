"""The records in this repository agree with each other, and the generated pages are the ones the tools would write."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def tool(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_records_add_up_and_the_audit_page_is_current():
    text, problems = tool("audit_records").audit()
    assert problems == []
    assert (ROOT / "AUDIT.md").read_text(encoding="utf-8") == text


def test_the_routing_figures_are_the_sums_of_the_stage_rows():
    logged = [json.loads(line) for line in (ROOT / "ledger" / "routing_changes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["stage"], r["previous"], r["new"], r["reason"], r["measured_effect"]) for r in logged] == tool("routing_effects").changes()
    results = (ROOT / "RESULTS.md").read_text(encoding="utf-8")
    assert (ROOT / "ledger" / "routing_note.md").read_text(encoding="utf-8").strip() in results
    assert all(r["measured_effect"] in results and r["reason"] in results for r in logged)


def test_the_scores_we_claim_are_the_ones_sim_hours_gave():
    grades = {r["run"]: r for r in json.loads((ROOT / "ledger" / "sim_hours_grades.json").read_text(encoding="utf-8"))["runs"]}
    claims = (ROOT / "CLAIMS.md").read_text(encoding="utf-8").splitlines()
    for n in (1, 2, 3, 4):
        run = grades[f"attempt {n}"]
        line = next(c for c in claims if c.strip().startswith(f"- **Attempt {n}**"))
        assert run["run_id"] in line and f"scored {run['composite']}" in line
    best, third = (next(c for c in claims if c.strip().startswith(f"- **Attempt {n}**")) for n in (4, 3))
    detail = {n: {a["axis"]: a["detail"] for a in grades[f"attempt {n}"]["axes"]} for n in (3, 4)}
    assert detail[4]["outcome_correctness"].startswith("37 of 42 ") and "37 of 42 outcomes right" in best
    assert detail[4]["availability"].startswith("312 of 312 ") and "312 of 312 deliveries" in best
    assert detail[3]["outcome_correctness"].startswith("25 of 42 ") and "25 of 42 outcomes right" in third
    assert detail[3]["availability"].startswith("304 of 312 ") and "304 of 312 deliveries" in third
    assert {m["case"] for m in grades["attempt 4"]["misses"]} == {"LK-2", "LK-5", "LK-6", "LK-19", "LK-21"}
