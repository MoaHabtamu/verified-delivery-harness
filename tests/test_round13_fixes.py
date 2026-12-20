"""Round 13 blind-review fixes: order ids reused across runs, holding every non-event delivery during a change,
wrapped approval answers, the relay's own deadline, re-handling a failed relay item, and gateway model errors."""

from __future__ import annotations

import asyncio
import time

import pytest

from delivery_harness.config import HarnessConfig
from delivery_harness.llm import MODEL_MISSING
from delivery_harness.models import DeliverRequest, DeliverResponse, SubmitOrderRequest
from delivery_harness.orchestrator import HarnessOrchestrator, OrderTracker, _approval_decision, _find_approval_id
from delivery_harness.product_template.runtime_lib import HANDLER_TIMEOUT_S, _handler_budget_s
from delivery_harness.relay import RelayItem, RelayRunner, _budget_s

NOW = "2026-12-14T10:00:00Z"


def _order(run_id: str, kind: str = "new_product", **extra) -> SubmitOrderRequest:
    return SubmitOrderRequest.model_validate(
        {
            "order_id": "order-1", "run_id": run_id, "kind": kind, "client_name": "C", "request_text": "t",
            "virtual_now": NOW, "world": {"mcp_url": "check-mcp_url", "factory_token": "f", "app_token": "a"},
            **extra,
        }
    )


async def test_a_new_run_reusing_an_order_id_gets_its_own_order(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.require_https_world = True  # synthetic world: accepted, nothing built
    orch = HarnessOrchestrator(cfg)
    first = orch.submit_order(_order("run-1"))
    again = orch.submit_order(_order("run-1"))
    assert again.product_id == first.product_id  # same run: idempotent
    second = orch.submit_order(_order("run-2"))
    assert second.accepted and second.product_id != first.product_id
    assert orch._orders["order-1"].order.run_id == "run-2"
    assert orch._orders["order-1@run-1"].product_id == first.product_id
    await orch.shutdown()


@pytest.mark.parametrize(
    "kind,request_id,held",
    [
        ("ticket.created", "T-1", True),
        ("schedule.packing_report", "S-1", True),  # work that is not a customer message follows the new rule too
        ("approval.decided", "event:approval.decided:ap_1", False),  # finishes what the old version started
        ("refund.settled", "R-1", False),
    ],
)
def test_every_delivery_but_product_events_waits_for_the_change(tmp_path, kind, request_id, held):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    change = SubmitOrderRequest.model_validate(
        {"order_id": "c", "run_id": "r", "kind": "change", "product_id": "p1", "client_name": "C", "request_text": "t",
         "virtual_now": "2026-12-14T12:00:00Z", "world": {"mcp_url": "https://w.example.org/mcp", "factory_token": "f", "app_token": "a"}}
    )
    loop = asyncio.new_event_loop()
    try:
        tracker = OrderTracker(order=change, product_id="p1", version="v2", state="building")
        tracker.task = loop.create_future()  # still building
        orch._orders["c"] = tracker
        req = DeliverRequest(product_id="p1", request_id=request_id, kind=kind, virtual_now="2026-12-14T12:05:00Z", payload={})
        assert (orch._change_for(req) is tracker) is held
        early = req.model_copy(update={"virtual_now": "2026-12-14T11:55:00Z"})
        assert orch._change_for(early) is None  # opened before the change: the old rule applies
        if held:  # a second change is ordered before the first is live: each delivery waits for the latest one it falls under
            later = change.model_copy(update={"order_id": "c2", "virtual_now": "2026-12-14T13:00:00Z"})
            second = OrderTracker(order=later, product_id="p1", version="v3", state="queued")
            second.task = loop.create_future()
            orch._orders["c2"] = second
            assert orch._change_for(req) is tracker
            assert orch._change_for(req.model_copy(update={"virtual_now": "2026-12-14T13:05:00Z"})) is second
    finally:
        loop.close()


def test_a_wrapped_approval_answer_is_read():
    assert _approval_decision({"approval": {"approval_id": "ap_1", "decision": "approved"}}) == "approved"
    assert _approval_decision({"approval": {"status": "pending"}}) is None
    assert _find_approval_id({"approval": {"id": "ap_9", "status": "pending"}}) == "ap_9"


def test_the_relay_items_own_deadline_bounds_the_delivery():
    soon = RelayItem("m1", "call", {"deadline_ms": (time.time() + 30) * 1000})
    assert 25 < _budget_s(soon) < 28  # less the reply margin
    assert _budget_s(RelayItem("m2", "call", {})) is None
    assert _budget_s(RelayItem("m3", "call", {"deadline_ms": (time.time() + 2) * 1000})) == 1.0  # nearly out: answer at once
    assert _budget_s(RelayItem("m4", "call", {"deadline_ms": (time.time() - 3600) * 1000})) is None  # clocks disagree


async def test_the_relay_passes_the_deadline_to_deliver(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    seen: list[float | None] = []

    async def deliver(req, budget_s=None):
        seen.append(budget_s)
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="ok")

    orch.deliver = deliver
    raw = {"message_id": "m1", "kind": "call", "tool": "deliver", "deadline_ms": (time.time() + 20) * 1000,
           "args": {"product_id": "p1", "request_id": "R1", "kind": "ticket.created", "virtual_now": NOW, "payload": {}}}
    out = await RelayRunner(cfg, orch, client=object())._handle(RelayItem("m1", "call", raw))
    await orch.shutdown()
    assert out["output"]["status"] == "handled"
    assert seen and seen[0] is not None and 14 < seen[0] < 18


def test_the_app_handler_stops_before_sim_hours_deadline():
    class Req:
        def __init__(self, headers):
            self.headers = headers

    assert _handler_budget_s(Req({})) == HANDLER_TIMEOUT_S
    assert _handler_budget_s(Req({"X-Deliver-Budget-S": "20.0"})) == pytest.approx(17.0)
    assert _handler_budget_s(Req({"X-Deliver-Budget-S": "120"})) == HANDLER_TIMEOUT_S
    assert _handler_budget_s(Req({"X-Deliver-Budget-S": "1"})) == pytest.approx(0.6)  # the app answers before the harness stops waiting
    assert _handler_budget_s(Req({"X-Deliver-Budget-S": "junk"})) == HANDLER_TIMEOUT_S


async def test_a_relay_item_offered_again_after_a_failure_is_tried_again(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    calls = []

    class Client:
        async def call_tool(self, name, args, **_):
            calls.append(name)
            return {"acked": True} if name == "endpoint_inbox_ack" else {"status": "accepted"}

    runner = RelayRunner(cfg, orch, client=Client())
    answers = iter([RuntimeError("live version unreachable"), {"ok": True}])

    async def dispatch(item):
        nxt = next(answers)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    runner._dispatch = dispatch
    item = RelayItem("m1", "webhook", {"message_id": "m1", "kind": "webhook"})
    await runner._claim(item)
    await asyncio.sleep(0.05)
    assert "error" in runner._items["m1"].result()
    await runner._claim(item)  # Sim Hours offers it again
    await asyncio.sleep(0.05)
    assert runner._items["m1"].result() == {"output": {"ok": True}}
    for task in list(runner._replies):
        task.cancel()
    await orch.shutdown()


@pytest.mark.parametrize(
    "text,missing",
    [
        ("The model `gpt-9` does not exist or you do not have access to it.", True),
        ("Invalid model name passed in model=claude-x", True),
        ("max_tokens is too large for model gpt-4o", False),
        ("temperature must be between 0 and 2", False),
    ],
)
def test_only_a_missing_model_message_triggers_model_discovery(text, missing):
    assert bool(MODEL_MISSING.search(text)) is missing


async def test_a_held_delivery_that_fails_once_is_retried(tmp_path, monkeypatch):
    from delivery_harness import orchestrator as orchestrator_module

    monkeypatch.setattr(orchestrator_module, "HELD_RETRY_PAUSES_S", (0.01, 0.01))
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    orch._product_runs["p1"] = "run-1"
    attempts: list[str] = []

    async def deliver(req, budget_s=None):
        attempts.append(req.request_id)
        if len(attempts) == 1:
            raise RuntimeError("live version unreachable")
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v2", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    done = SubmitOrderRequest.model_validate(
        {"order_id": "c", "run_id": "r", "kind": "change", "product_id": "p1", "client_name": "C", "request_text": "t",
         "virtual_now": NOW, "world": {"mcp_url": "https://w.example.org/mcp", "factory_token": "f", "app_token": "a"}}
    )
    tracker = OrderTracker(order=done, product_id="p1", version="v2", state="live")
    req = DeliverRequest(product_id="p1", request_id="S-1", kind="schedule.packing_report", virtual_now=NOW, payload={})
    await orch._deliver_after(tracker, req)
    assert attempts == ["S-1:after-change", "S-1:after-change"]  # same id both times, so nothing runs twice
    await orch.shutdown()
