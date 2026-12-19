"""Fixes after round 26: retry results, the checks a change starts from, unit tests that start the app, and periods in words."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.builder import TEMPLATE_RUNTIME_PATH, TEMPLATE_SERVICES_PATH, BuilderStage
from delivery_harness.config import HarnessConfig
from delivery_harness.examiner import ExaminerStage
from delivery_harness.llm import LLMResponse
from delivery_harness.models import DeliverRequest, MoldRule, ProductMold
from tests.mock_pantry import PantryWorld
from tests.test_round13_fixes import _order
from tests.test_round15_fixes import NOW
from tests.test_round18_fixes import _build_then_change
from tests.test_round22_fixes import OUTAGE, _start
from tests.test_round23_fixes import _mold, _rule, _stage


@pytest.mark.parametrize("lost", [1, 2])  # the report itself, or the answer to its confirmation
async def test_a_retry_whose_report_is_lost_on_the_way_is_recorded_once(tmp_path, monkeypatch, lost):
    monkeypatch.setattr(orchestrator_module, "RETRY_POLL_S", 0.4)
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = orchestrator_module.HarnessOrchestrator(cfg)
    repos, args = await _start(tmp_path, cfg, world, OUTAGE)
    orch._product_runs["bb"] = "run1"
    real, with_reports = orch.deployer._http.post, []

    async def post(url, **kw):
        res = await real(url, **kw)
        if url.endswith("/_retry_reports") and (res.json()["reports"] or (kw.get("json") or {}).get("recorded")):
            with_reports.append(url)
            if len(with_reports) == lost:
                raise httpx.ReadError("the answer was lost")
        return res

    monkeypatch.setattr(orch.deployer._http, "post", post)
    req = DeliverRequest(request_id="a", product_id="bb", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": "T-1"})
    try:
        await orch.deployer.activate_candidate(await orch.deployer.start_candidate(**args))
        assert (await orch.deliver(req)).status == "deferred"
        for _ in range(60):
            if len(orch.ledger.load_deliveries("run1")) > 1:
                break
            await asyncio.sleep(0.25)
        await orch._record_retries("bb")
        await asyncio.sleep(1.0)
        rows = [(r.request_id, r.status) for r in orch.ledger.load_deliveries("run1")]
        assert rows == [("a", "deferred"), ("a:retry", "handled")] and len(with_reports) >= lost
        assert await orch.deployer.retry_reports("bb") == ([], 0)  # confirmed, so the app has let go of it
    finally:
        await orch.shutdown()
        world.stop()


V1_CHECKS, V2_CHECKS = ("def test_a():\n    assert 'v1'\n", "def test_a():\n    assert 'rejected v2'\n")


@pytest.mark.parametrize("last_change_failed", [False, True])
async def test_a_change_starts_from_the_checks_the_live_version_passed(tmp_path, monkeypatch, last_change_failed):
    stage = _stage(tmp_path, ExaminerStage)
    answers, asked = [V1_CHECKS], []

    async def complete(**kw):
        if kw.get("json_mode"):
            text = json.dumps({"coverage_map": {"R1": ["test_a"]}, "money_tests": ["test_a"]})
        else:
            asked.append(kw["user"])
            text = f"```python\n{answers.pop(0)}```"
        return LLMResponse(text=text, provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    monkeypatch.setattr(stage.llm, "is_available", lambda: True)
    monkeypatch.setattr(stage.llm, "complete", complete)

    async def run(version, **kw):
        mold = ProductMold(product_id="p", version=version, client_name="C", order_id="o", run_id="r", summary="s", rules=[MoldRule(id="R1", title="A", description="d", moves_money=True)])
        return (await stage.run(order=_order("r", kind="change", product_id="p"), mold=mold, **kw))[1]

    passed = await run("v1")
    if last_change_failed:
        answers.append(V2_CHECKS)
        await run("v2", passed_checks=passed)
    kw = {"passed_checks": passed} if last_change_failed else {}
    answers += ["import no_such_module\ndef test_a():\n    pass\n"] * 2 + [V2_CHECKS]
    with pytest.raises(RuntimeError, match="failed collection"):
        await run("v3", **kw)
    await run("v3", **kw)  # the second try
    assert "'v1'" in asked[-1] and "no_such_module" not in asked[-1] and "rejected" not in asked[-1]


@pytest.mark.parametrize("fell_back", [False, True])
async def test_the_order_names_those_checks_and_none_after_a_safe_fallback(tmp_path, monkeypatch, fell_back):
    real, gate, calls, seen = orchestrator_module.ExaminerStage.run, orchestrator_module.ReleaseGate.evaluate, [], []

    async def run(self, **kw):
        calls.append(kw.get("passed_checks"))
        return await real(self, **kw)

    def evaluate(self, **kw):
        report = gate(self, **{**kw, "max_mutants": 0})  # only the commit handed on is looked at here
        report.passed = not fell_back
        seen.append(report.examiner_commit_sha)
        return report

    monkeypatch.setenv("HARNESS_MAX_BUILD_RETRIES", "1")
    monkeypatch.setattr(orchestrator_module.ExaminerStage, "run", run)
    monkeypatch.setattr(orchestrator_module.ReleaseGate, "evaluate", evaluate)
    await _build_then_change(tmp_path, monkeypatch)
    assert calls[0] == "HEAD" and calls[-1] == ("" if fell_back else seen[0])


APP = """from runtime_lib import create_product_app
async def handle(payload, world, store, extractor):
    return "handled", "ANSWER"
app = create_product_app(version="v1", handler=handle)
"""
UNIT = """from fastapi.testclient import TestClient
import app
def test_it():
    with TestClient(app.app) as c:
        body = {"request_id": "a", "product_id": "p", "kind": "ticket.created", "virtual_now": "2026-12-19T10:00:00Z", "payload": {}}
        assert c.post("/deliver", json=body).json()["summary"] == "ANSWER"
"""


def test_a_unit_test_that_starts_the_app_gets_a_new_database_every_time(tmp_path):
    stage = _stage(tmp_path, BuilderStage)  # as root in the container, this runs as the account that cannot write beside the code
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "runtime_lib.py").write_text(TEMPLATE_RUNTIME_PATH.read_text())
    (repo / "services.py").write_text(TEMPLATE_SERVICES_PATH.read_text())
    for answer in ("first", "second"):
        (repo / "app.py").write_text(APP.replace("ANSWER", answer))
        (repo / "test_unit.py").write_text(UNIT.replace("ANSWER", answer))
        assert stage._verify_product_code_sync(repo, ["app.py", "test_unit.py"]) == []
    assert not list(repo.glob("*.sqlite*"))


@pytest.mark.parametrize("said,rule,default", [
    ("You have two weeks to send it back.", "Returns are accepted for 14 days.", False),
    ("Within 48 hours.", "Report damage within 2 days.", False),
    ("It is a twenty-one day window.", "Returns are accepted for 21 days.", False),
    ("We hold it for a week.", "Orders are held 7 days.", False),
    ("Two weeks.", "Returns are accepted for 30 days.", True),
    ("Within 36 hours.", "Report damage within 2 days.", True),
])
async def test_a_period_the_client_gave_in_words_or_hours_is_the_clients(tmp_path, said, rule, default):
    mold = await _mold(tmp_path, _order("r", request_text="Answer tickets."), {"rules": [_rule(rule, "v1:Q1")]}, turns=[said])
    assert mold.rules[0].is_default is default, mold.rules[0]
