"""Fixes after round 29: the kill switch stops payments, figures from answers not cited are named, budget left for the shift, corrections to past
records, ids that share a prefix, gateways without a JSON mode, the clock and old tickets during a change, and an approval called `id`."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig, StageRoute
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MeteredLLMClient, SharedBudgetLedger
from delivery_harness.product_template import runtime_lib
from tests.test_round15_fixes import _build
from tests.test_round19_fixes import _mold, _order, _rule
from tests.test_round18_fixes import _build_then_change
from tests.test_round27_fixes import REQ, _change, _harness, _Live, _world


async def test_a_stopped_run_pays_nobody_but_still_answers(tmp_path, monkeypatch):
    budget, sent = SharedBudgetLedger(tmp_path / "budget.sqlite", 10.0), []
    monkeypatch.setenv("APP_BUDGET_DB", str(tmp_path / "budget.sqlite"))
    world = _world(tmp_path, monkeypatch, sent)
    paid = await world.call_tool("payments_refund", {"amount": 10.0}, idempotency_key="before")
    budget.trigger_kill_switch()
    for tool in ("payments_refund", "payments_issue_credit"):
        with pytest.raises(RuntimeError, match="kill switch") as stopped:
            await world.call_tool(tool, {"amount": 10.0}, idempotency_key=tool)
        assert not world._is_transient_message(str(stopped.value))  # handed to a person, not tried again
    await world.call_tool("helpdesk_reply", {}, idempotency_key="reply")
    await world.call_tool("teamchat_post_message", {}, idempotency_key="handoff")
    assert await world.call_tool("payments_refund", {"amount": 10.0}, idempotency_key="before") == paid
    assert [t for t, _ in sent] == ["payments_refund", "helpdesk_reply", "teamchat_post_message"]


@pytest.mark.parametrize("db", ["", "missing.sqlite", "broken.sqlite"])
def test_a_budget_file_that_cannot_be_read_is_not_a_kill_switch(tmp_path, monkeypatch, db):
    (tmp_path / "broken.sqlite").write_text("not a database, and long enough to be read as one" * 40)
    monkeypatch.setenv("APP_BUDGET_DB", str(tmp_path / db) if db else "")
    assert runtime_lib.run_is_stopped() is False


async def test_a_figure_from_an_answer_not_cited_is_named_with_its_answer(tmp_path):
    turns = ["A late box gets a $10 credit.", "The courier charges us a $6 fee."]
    rules = [_rule("a late box gets $10, and a missing item gets $10 less a $6 fee", "rosa v1:Q1"), _rule("a late box gets $10", "rosa v1:Q1")]
    mold = await _mold(tmp_path, _order("new_product", "Answer tickets."), {"rules": rules}, turns=turns)
    assert "$6 is not in rosa v1:Q1; it was said in v1:Q2" in mold.rules[0].reason
    assert mold.rules[1].reason == "asked"


def test_results_carry_the_corrections_to_past_records(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    (cfg.ledger_dir / "results_note.md").write_text("`TK-1` took 5 s, not 2 s.\n")
    assert "`TK-1` took 5 s, not 2 s." in ledger.write_results_md().read_text()


@pytest.mark.parametrize("spent,attempts", [(19.0, 3), (20.0, 1)])
async def test_failing_builds_leave_the_shift_some_budget(tmp_path, monkeypatch, spent, attempts):
    tried = []

    async def implement(self, **kw):
        tried.append(kw["attempt"])
        raise RuntimeError("no code in the answer")

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    monkeypatch.setattr(MeteredLLMClient, "run_spend_usd", lambda self: spent)
    cfg, tracker, _world = await _build(tmp_path, monkeypatch, max_build_retries=3, budget_usd=25.0)
    assert len(tried) == attempts and tracker.state == "live", tracker.note
    assert ("$20.00 of $25.00 is spent" in (cfg.ledger_dir / "releases.jsonl").read_text()) is (attempts == 1)


@pytest.mark.parametrize("text,paying,other", [
    ("Refund for order LP-101", {"order_id": "LP-101", "line_id": "LP-204", "customer_id": "LP-55"}, False),
    ("Refund for order LP-101", {"order_id": "LP-102", "line_id": "LP-204"}, True),
    ("Refund for line LP-101-L1", {"order_id": "LP-101", "line_id": "LP-101-L2"}, True),
    ("Refund BB-1", {"order_id": "BB-1", "payment_id": "pay-BB-3"}, True),  # a payment of another order
])
def test_ids_that_share_a_prefix_do_not_block_an_approved_payment(text, paying, other):
    assert runtime_lib.names_another(text, paying) is other


def _gateway(monkeypatch, sent):
    """A model gateway that refuses `response_format`."""
    def answer(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        body = json.loads(request.content)
        sent.append("response_format" in body)
        if sent[-1]:
            return httpx.Response(400, json={"error": {"message": "response_format is not supported by this model"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '```json\n{"broken": true}\n```'}}], "usage": {"prompt_tokens": 5, "completion_tokens": 5}})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(answer)}))


async def test_a_gateway_without_a_json_mode_still_answers_the_build_and_the_app(tmp_path, monkeypatch):
    sent = []
    _gateway(monkeypatch, sent)
    for name in ("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", "http://gateway/v1")
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "k")
    llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path), budget_usd=5.0, budget_db_path=tmp_path / "budget.sqlite")
    route = StageRoute("h", "openai", "gpt-4o")
    assert "broken" in (await llm.complete(route=route, system="s", user="u", json_mode=True)).text
    for name, value in {"APP_LLM_PROVIDER": "openai", "APP_LLM_MODEL": "gpt-4o-mini", "APP_OPENAI_BASE_URL": "http://gateway/v1",
                        "APP_OPENAI_API_KEY": "k", "APP_BUDGET_DB": str(tmp_path / "budget.sqlite")}.items():
        monkeypatch.setenv(name, value)
    assert await runtime_lib.BoundedExtractor().extract_json("extract", "It arrived broken") == {"broken": True}
    assert sent == [True, False, True, False]


async def test_held_work_does_not_turn_the_clock_back(tmp_path):
    orch, _ = _harness(tmp_path, 0.0)
    later = REQ.model_copy(update={"request_id": "T-10", "virtual_now": "2026-12-14T12:00:00Z"})
    for req in (later, REQ):
        await orch._deliver_now(req)
    assert orch._virtual_now["p1"] == later.virtual_now
    orch.deployer._active.clear()
    await orch.shutdown()


async def test_a_ticket_from_before_the_change_is_not_held_when_it_comes_again(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.1)
    orch, reached = _harness(tmp_path, 0.0)
    ticket = REQ.model_copy(update={"payload": {"ticket_id": "TK-1"}})
    await orch.deliver(ticket)
    change = asyncio.Event()
    _change(orch, change)
    assert (await orch.deliver(ticket.model_copy(update={"request_id": "again"}))).served_by_version == "v1"
    new = await orch.deliver(ticket.model_copy(update={"request_id": "new", "payload": {"ticket_id": "TK-2"}}))
    assert new.status == "deferred" and reached == [("v1", "T-9"), ("v1", "again")]
    orch.deployer._active["p1"] = _Live("v2")
    change.set()
    await asyncio.sleep(0.4)
    orch.deployer._active.clear()
    await orch.shutdown()


async def test_a_change_without_checks_does_not_wait_for_the_build(tmp_path, monkeypatch):
    real_build, real_checks, ended = orchestrator_module.BuilderStage.implement, orchestrator_module.ExaminerStage.run, []

    async def implement(self, **kw):
        if kw["order"].kind != "change":
            return await real_build(self, **kw)
        try:
            await asyncio.sleep(60)
        finally:
            ended.append("stopped")

    async def run(self, *a, **kw):
        order = kw.get("order") or a[0]
        if order.kind == "change":
            raise RuntimeError("no checks")
        return await real_checks(self, *a, **kw)

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    monkeypatch.setattr(orchestrator_module.ExaminerStage, "run", run)
    await asyncio.wait_for(_build_then_change(tmp_path, monkeypatch), 45)
    assert ended == ["stopped"]


@pytest.mark.parametrize("response,found", [
    ({"id": "ap_1"}, "ap_1"),
    ({"message": {"id": "m1"}, "approval_id": "ap_1"}, "ap_1"),
])
def test_an_approval_the_service_calls_just_id_is_polled(tmp_path, response, found):
    trace, pending = tmp_path / "trace.jsonl", {}
    result = {"structuredContent": {"ok": True, "data": {"status": "ok", "response": response}}}
    trace.write_text(json.dumps({"tool": "teamchat_request_approval", "args": {"amount": 200}, "result": result}) + "\n")
    orchestrator_module._requested_approvals(trace, 0, pending)
    assert list(pending) == [found]
