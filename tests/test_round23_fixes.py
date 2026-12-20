"""Fixes after round 23: the holiday window is checked, one unmapped rule does not cost the build, the records leave the
container during the shift, and a release names the planted bugs its checks missed."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.builder import TEMPLATE_SERVICES_PATH, BuilderStage
from delivery_harness.config import HarnessConfig
from delivery_harness.examiner import HOLDOUT_HARNESS_PY, MOCK_DIALECT_PATH, ExaminerStage, services_listing
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import LLMResponse, MeteredLLMClient
from delivery_harness.models import DeliveryLogEntry, DeliverRequest, DeliverResponse, MoldRule, MutationResult, ProductMold
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from delivery_harness.relay import RelayRunner
from tests.test_round15_fixes import NOW, _build
from tests.test_round19_fixes import _mold, _order, _rule

HOLIDAY = "Holiday returns: orders delivered from November 15 to December 31 get 45 days for a full refund."


def _stage(tmp_path, kind):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    return kind(cfg, MeteredLLMClient(cfg), LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), RepoManager(cfg))


@pytest.mark.parametrize("days,right", [(45, True), (30, False), (44, False), (46, False)])
def test_the_halden_checks_see_a_wrong_holiday_window(tmp_path, days, right):
    mold = ProductMold(product_id="halden-x", version="v2", client_name="Halden Trail", order_id="o", run_id="r", summary="Returns", change_notes=[HOLIDAY],
                       approval_limit_usd=150.0, rules=[MoldRule(id="CHG-v2", title="Holiday policy", description=HOLIDAY, moves_money=True)])
    code, coverage, _ = _stage(tmp_path, ExaminerStage)._generate_deterministic_holdouts(mold)
    assert "test_holiday_return_window" in coverage["CHG-v2"]
    app, checks = tmp_path / "app", tmp_path / "chk"
    app.mkdir()
    checks.mkdir()
    for name, text in _stage(tmp_path, BuilderStage)._generate_deterministic_product(mold).items():
        (app / name).write_text(text)
    (app / "runtime_lib.py").write_text(open(runtime_lib.__file__).read())
    (app / "services.py").write_text(TEMPLATE_SERVICES_PATH.read_text())
    rules = (app / "rules.py").read_text()
    assert rules.count('"holiday_return_days": 45') == 1
    (app / "rules.py").write_text(rules.replace('"holiday_return_days": 45', f'"holiday_return_days": {days}'))
    (checks / "test_holdout.py").write_text(code)
    (checks / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY)
    (checks / "mock_dialect.py").write_text(MOCK_DIALECT_PATH.read_text())
    (checks / "services.json").write_text(services_listing(mold))
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_holdout.py", "-k", "holiday"], cwd=checks, capture_output=True, text=True,
                          env={"PATH": os.environ["PATH"], "PYTHONPATH": str(checks), "PRODUCT_APP_DIR": str(app)}, timeout=60)
    assert ("1 passed" in done.stdout) is right and ("1 failed" in done.stdout) is not right, done.stdout[-1500:]


def test_a_change_without_the_longer_window_is_not_checked_for_it(tmp_path):
    mold = ProductMold(product_id="halden-x", version="v2", client_name="Halden Trail", order_id="o", run_id="r", summary="Returns", approval_limit_usd=150.0,
                       rules=[MoldRule(id="R10", title="Approval", description="Refunds over $150 need approval", moves_money=True)])
    code, coverage, _ = _stage(tmp_path, ExaminerStage)._generate_deterministic_holdouts(mold)
    assert "test_holiday_return_window" not in code and "test_holiday_return_window" not in coverage["R10"]


async def test_checks_that_leave_out_one_rule_still_reach_the_gate(tmp_path, monkeypatch):
    stage = _stage(tmp_path, ExaminerStage)

    async def complete(**kw):
        text = json.dumps({"coverage_map": {"R1": ["test_a"]}, "money_tests": ["test_a"]}) if kw.get("json_mode") else "```python\ndef test_a():\n    assert True\n```"
        return LLMResponse(text=text, provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    monkeypatch.setattr(stage.llm, "complete", complete)
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s",
                       rules=[MoldRule(id=i, title=i, description="d", moves_money=True) for i in ("R1", "R2")])
    checks = tmp_path / "checks-p"
    checks.mkdir()
    _, coverage, _, _ = await stage._generate_with_llm(route=stage.config.routes["examine"], mold=mold, checks_dir=checks)
    assert coverage == {"R1": ["test_a"]}  # the gate refuses R2 as uncovered


async def test_records_leave_the_container_during_the_shift_but_not_at_every_delivery(tmp_path, monkeypatch):
    orch = orchestrator_module.HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    pushes = []

    async def deliver(req, budget_s=None):
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="ok"), False, {}

    monkeypatch.setattr(orch.deployer, "deliver", deliver)
    monkeypatch.setattr(orch.repos, "push_evidence", lambda: pushes.append(1) or "")

    async def send(rid: str) -> None:
        await orch.deliver(DeliverRequest(request_id=rid, product_id="p", kind="ticket.created", virtual_now=NOW, payload={}))
        await asyncio.sleep(0.05)

    for n in range(3):
        await send(f"a{n}")
    assert len(pushes) == 1
    monkeypatch.setattr(orchestrator_module, "EVIDENCE_EVERY_S", 0.0, raising=False)
    await send("b")
    assert len(pushes) == 2
    await orch.shutdown()


async def test_a_release_names_the_planted_bugs_its_checks_missed(tmp_path, monkeypatch):
    real = orchestrator_module.ReleaseGate.evaluate

    def evaluate(self, **kw):
        report = real(self, **kw)
        report.mutations.append(MutationResult(mutant_id="MUT-X", description="d", target_rule="R1", status="survived", caught=False))
        return report

    monkeypatch.setattr(orchestrator_module.ReleaseGate, "evaluate", evaluate)
    _, tracker, _ = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live", tracker.note
    assert "checks did not catch: " in tracker.release.notes and "MUT-X" in tracker.release.notes


@pytest.mark.parametrize("ticket,asked,paying,other", [
    ("", {"text": "Refund order 101, $180"}, {"order_id": "102"}, True),
    ("", {"order_id": "101", "text": "Refund $180"}, {"order_id": 102}, True),
    ("", {"text": "Refund order #101, $180"}, {"order_id": "101"}, False),
    ("", {"text": "Refund $180 for a spoiled box"}, {"order_id": "102"}, False),  # names no order, so the guard cannot tell
    ("LP-12", {"subject": "LP-12"}, {"order_id": "LP-101"}, False),  # a ticket number that looks like an order's
    ("LP-12", {"text": "Refund LP-101"}, {"order_id": "LP-101", "ticket_id": "LP-12"}, False),
    ("LP-12", {"text": "LP-12: refund LP-102"}, {"order_id": "LP-101"}, True),
    ("LP-12", {"subject": "LP-12"}, {"ticket_id": "LP-13"}, True),
])
async def test_an_approval_pays_only_what_it_was_asked_for(tmp_path, monkeypatch, ticket, asked, paying, other):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)
    world._tool_amount_in_cents = {"payments_refund": False, "teamchat_request_approval": False}
    world._initialized, world._tool_fields = True, {"payments_refund": {"amount"}}

    async def rpc(_method, params):
        return {"structuredContent": {"approval_id": "a1", "status": "pending"} if "approval" in params["name"] else {"ok": True}}

    async def ready():
        return None

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)
    world.begin_request(runtime_lib.DeliverPayload(request_id="r1", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": ticket} if ticket else {}))
    await world.call_tool("teamchat_request_approval", {"channel": "refunds", "amount": 180, **asked}, idempotency_key="ask")
    store.note_approval({"approval_id": "a1", "decision": "approved", "amount": 180})
    pay = world.call_tool("payments_refund", {"amount": 180.0, **paying}, idempotency_key="pay", approved_override=True)
    if other:
        with pytest.raises(runtime_lib.ApprovalGuardError):
            await pay
    else:
        await pay


@pytest.mark.parametrize("sent,data,kind", [
    ("teamchat.decided", {"approval_id": "a1", "decision": "approved"}, "approval.decided"),
    ("payments.settled", {"refund_id": "f1", "status": "settled"}, "refund.settled"),
    ("payments.settled", {"payment_id": "p1"}, "payments.settled"),  # no refund: something else was settled
    ("ticket.updated", {"ticket_id": "T1"}, "ticket.updated"),
])
async def test_an_event_under_the_services_name_reaches_the_app_by_the_contracts(tmp_path, monkeypatch, sent, data, kind):
    orch = orchestrator_module.HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    got = []

    async def deliver(req, budget_s=None):
        got.append(req.kind)
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="ok"), False, {}

    monkeypatch.setattr(orch.deployer, "deliver", deliver)
    await orch._deliver_event("p", sent, {"type": sent, "timestamp": NOW, "data": data})
    await orch.shutdown()
    assert got == [kind]
    assert orchestrator_module.event_key(sent, {"data": data}) == orchestrator_module.event_key(kind, {"data": data})


@pytest.mark.parametrize("source,text,default", [
    ("request_text", "A late box gets $10.", True), ("request_text", "A missing item gets $6.", False),
    ("policy:care", "A late box gets $10.", True), ("policy:care", "A spoiled box over $60 waits for approval.", False),
])
async def test_a_figure_nobody_stated_is_a_default_whatever_source_it_cites(tmp_path, monkeypatch, source, text, default):
    real = orchestrator_module.DiscoveryStage._synthesize_mold_llm

    async def with_pages(self, **kw):
        return await real(self, **{**kw, "resources_text": {"policy:care": "Boxes over $60 need approval."}})

    monkeypatch.setattr(orchestrator_module.DiscoveryStage, "_synthesize_mold_llm", with_pages)
    mold = await _mold(tmp_path, _order("new_product", "Answer tickets. A missing item gets $6."), {"rules": [_rule(text, source)]}, turns=["Ask Nadia."])
    assert mold.rules[0].is_default is default, mold.rules[0]


def test_a_delivery_is_counted_once_however_often_it_was_tried(tmp_path):
    ledger = LedgerStore(tmp_path / "ledger", tmp_path / "deliveries", tmp_path)
    for rid, kind, status, at, cost, replay in [
        ("a", "ticket.created", "error", "00:00", 0.01, False), ("a", "ticket.created", "handled", "00:10", 0.02, False),
        ("a", "ticket.created", "handled", "00:20", 0.0, True), ("event:e", "refund.settled", "handled", "00:30", 0.0, False),
    ]:
        ledger.record_delivery(DeliveryLogEntry(timestamp=f"2026-12-18T10:{at}+00:00", run_id="r", product_id="p", request_id=rid, kind=kind, virtual_now=NOW,
                                                served_by_version="v1", status=status, latency_ms=1000.0, cost_usd=cost, cached_replay=replay))
    text = ledger.write_results_md().read_text()
    assert "| `r` | `p` | 2 | 2 | 0 | 0 | 0 | 6000.0 | 1 | $0.0300000 | $0.0150000 |" in text  # 11 s and 1 s
    assert "1 repeats answered from memory are left out, and 1 are events" in text


async def test_an_acknowledgement_that_fails_once_is_sent_again(monkeypatch):
    sent = []

    class Client:
        async def call_tool(self, name, _args, **_kw):
            sent.append(name)
            if len(sent) == 1:
                raise TimeoutError

    runner = RelayRunner.__new__(RelayRunner)
    runner.client = Client()
    await runner._ack("m1")
    assert sent == ["endpoint_inbox_ack"] * 2


async def test_a_gateway_that_bills_more_still_gets_a_shorter_question_near_the_cap(tmp_path, monkeypatch):
    llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path), budget_usd=0.5, budget_db_path=tmp_path / "b.sqlite")
    assert llm._budget_ledger.try_acquire_lease("l", 0.01)[0] == "ok"
    llm._budget_ledger.settle_lease("l", 0.02, raw_est_usd=0.01)  # twice the list price
    asked = []

    async def call(**kw):
        asked.append(kw["max_tokens"])
        return {"text": "hi", "input_tokens": 1, "output_tokens": 1, "cost_usd": 0.001, "finish_reason": "stop"}

    monkeypatch.setattr(llm, "_call_openai", call)
    await llm._complete_impl(provider="openai", model="gpt-4o", requested_model="gpt-4o", base_url="http://g/v1", api_key="k", system="s", user="u",
                             temperature=0.0, max_tokens=60000, json_mode=False)
    assert 1000 < asked[0] < 60000


@pytest.mark.parametrize("mapped", [True, False])
def test_the_gate_refuses_a_rule_without_a_check(tmp_path, mapped):
    """Also one that moves no money, such as handing a safety matter to a person."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos = RepoManager(cfg)
    gate = ReleaseGate(cfg, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), repos)
    product, checks = repos.ensure_product_repo("p", "C"), repos.ensure_checks_repo("p", "C")
    (product / "rules.py").write_text("LIMIT = 10\n\n\ndef needs_approval(amount):\n    return amount > LIMIT\n")
    sha = repos.commit_all(product, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="p", version="v1")
    (checks / "test_holdout.py").write_text(
        "import os\nimport sys\n\nsys.path.insert(0, os.environ['PRODUCT_APP_DIR'])\nimport rules\n\n\n"
        "def test_limit():\n    assert [rules.needs_approval(n) for n in (9, 10, 11)] == [False, False, True] and rules.LIMIT == 10\n")
    coverage = {"R1": ["test_limit"], **({"SAFE1": ["test_limit"]} if mapped else {})}
    (checks / "coverage_map.json").write_text(json.dumps({"rule_coverage": coverage, "money_tests": ["test_limit"]}))
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", rules=[
        MoldRule(id="R1", title="Limit", description="d", moves_money=True), MoldRule(id="SAFE1", title="Safety", description="d", moves_money=False)])
    report = gate.evaluate(order=_order("new_product", "x"), mold=mold, product_dir=product, checks_dir=checks, commit_sha=sha)
    assert report.passed is mapped, report.failure_summary
    assert report.uncovered_rules == ([] if mapped else ["SAFE1"])
