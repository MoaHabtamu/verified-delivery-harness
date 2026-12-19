"""Fixes after round 20: an answer that ran out of time says so, a build that pays twice in practice is not released, an
approval keeps the amount it was asked for, and a held delivery counts once however often it is tried. Discovery spends its
questions on new ones."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MeteredLLMClient
from delivery_harness.models import DeliveryLogEntry, SubmitOrderRequest
from delivery_harness.practice_check import paid_again, search_practice
from delivery_harness.product_template import runtime_lib
from delivery_harness.world_client import WorldMCPClient
from tests.mock_pantry import PantryWorld
from tests.test_round15_fixes import NOW, _build


@pytest.mark.parametrize("error,says,not_said", [
    (None, "not finished after", "outage"),
    (RuntimeError("503 service_unavailable"), "upstream outage: 503 service_unavailable", "not finished"),
])
async def test_a_deferral_names_its_real_cause(tmp_path, monkeypatch, error, says, not_said):
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "http://w")
    monkeypatch.setenv("WORLD_APP_TOKEN", "t")

    async def ready(self):
        return None

    monkeypatch.setattr(runtime_lib.ProductWorldClient, "ensure_initialized", ready)

    async def handler(*_a):
        if error:
            raise error
        await asyncio.sleep(30)

    app = runtime_lib.create_product_app(version="v1", handler=handler)
    body = {"request_id": "r1", "kind": "ticket.created", "virtual_now": NOW, "payload": {"ticket_id": "T1"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as client:
        answer = (await client.post("/deliver", json=body, headers={"X-Deliver-Budget-S": "4"})).json()
    assert answer["status"] == "deferred" and says in answer["summary"] and not_said not in answer["summary"], answer


def _call(tool: str, key: str) -> str:
    return json.dumps({"tool": tool, "args": {"amount": 100, "idempotency_key": key}, "result": "{}"})


@pytest.mark.parametrize("tool,first_only,released", [
    ("payments_refund", False, False),  # every attempt pays twice: the safe fallback goes live instead
    ("payments_refund", True, True),  # the builder mends it
    ("teamchat_request_approval", False, True),  # asking a person twice moves no money
])
async def test_a_build_that_pays_twice_in_practice_is_not_released(tmp_path, monkeypatch, tool, first_only, released):
    problems, feedback, repairs = paid_again([_call(tool, "a")], [_call(tool, "b")]), [], []
    assert len(problems) == 1
    real, examine = orchestrator_module.BuilderStage.implement, orchestrator_module.ExaminerStage.run

    async def implement(self, **kw):
        feedback.append(kw.get("sanitized_gate_feedback"))
        return await real(self, **kw)

    async def watched(self, *a, **kw):
        repairs.append(bool(kw.get("repair_feedback")))
        return await examine(self, *a, **kw)

    async def check(*_a, **_k):
        return "1 handled", [] if first_only and len(feedback) > 1 else problems

    monkeypatch.setattr(orchestrator_module, "run_practice_check", check)
    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    monkeypatch.setattr(orchestrator_module.ExaminerStage, "run", watched)
    _, tracker, world = await _build(tmp_path, monkeypatch, max_build_retries=2)
    assert tracker.state == "live", tracker.note
    assert ("DEGRADED" not in str(world.build_complete)) is released
    assert feedback[1] == problems  # the builder is told what to mend
    assert repairs == [False]  # the checks were not at fault, so the examiner is not asked to change them


@pytest.mark.parametrize("decision,asked,covers", [
    ({"amount": 20000}, {"amount": 30000}, 20000),  # the decision's own figure wins
    ({}, {"amount": 20000}, 20000),
    ({}, {"amount_cents": 20000}, 20000),
    ({}, {"text": "Refund?"}, None),
])
def test_an_approval_without_an_amount_is_for_what_was_asked(tmp_path, decision, asked, covers):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    store.note_approval_subject("a1", asked)
    approved = {"approval_id": "a1", "decision": "approved"}
    store.note_approval({**approved, **decision})
    assert store.approvals_left("k") == [("a1", covers, 0)]
    store.note_approval(approved)  # a later status read that names no amount takes nothing away
    assert store.approvals_left("k") == [("a1", covers, 0)]


def test_a_held_delivery_tried_twice_counts_once(tmp_path):
    ledger = LedgerStore(tmp_path / "ledger", tmp_path / "deliveries", tmp_path)

    def row(rid, version, status, ms, at, cost=0.0):
        ledger.record_delivery(DeliveryLogEntry(timestamp=f"2026-12-18T10:{at}+00:00", run_id="r", product_id="p", request_id=rid, kind="ticket.created", virtual_now=NOW,
                                                served_by_version=version, status=status, latency_ms=ms, cost_usd=cost))

    row("a", "harness-hold", "deferred", 15000.0, "00:15")
    row("a:after-change", "v2", "error", 1000.0, "04:00", 0.01)
    row("a:after-change", "v2", "handled", 1000.0, "05:00", 0.02)  # 285 s after the hold
    text = ledger.write_results_md().read_text()
    assert "served:** 1 (1 of them held first" in text
    assert "| `r` | `p` | 1 | 1 | 0 | 0 | 0 | 300000.0 |" in text
    assert "0.0300" in text  # both tries were paid for


@pytest.mark.parametrize("model", [True, False])
async def test_a_dodged_question_is_repeated_only_without_a_model(tmp_path, monkeypatch, model):
    """With a model, its own rounds ask others in new words; the same person dodges the same question again."""
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    llm = MeteredLLMClient(cfg, budget_usd=5.0)

    async def complete(**_kw):
        raise RuntimeError("no plan")

    monkeypatch.setattr(llm, "is_available", lambda *_a: model)
    monkeypatch.setattr(llm, "complete", complete)
    order = SubmitOrderRequest.model_validate(
        {"order_id": "o", "run_id": "r", "kind": "new_product", "client_name": "Bramble Box", "request_text": "Run our help desk.", "virtual_now": NOW,
         "world": {"mcp_url": world.mcp_url, "factory_token": world.factory_token, "app_token": world.app_token}})
    try:
        stage = DiscoveryStage(cfg, llm, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, tmp_path))
        try:
            await stage.run(order=order, product_id="bb", version="v1", world=WorldMCPClient(world.mcp_url, world.factory_token))
        except RuntimeError:
            assert model  # the rules cannot be written without the plan; only the questions matter here
    finally:
        world.stop()
    repeated = [q for _, q in world.questions_asked if q.startswith("Please be concrete")]
    assert len(world.questions_asked) > 8 and bool(repeated) is not model


async def test_a_search_word_that_is_optional_is_tried_too():
    asked = []

    class World:
        async def call_tool(self, _name, args):
            asked.append(args)
            return {"tickets": [{"ticket_id": "T1"}] if args.get("query") == "box" else []}

    found = await search_practice(World(), "helpdesk_search", {"properties": {"query": {}, "status": {}}})
    assert found["tickets"] and asked == [{}, {"query": "order"}, {"query": "box"}]
