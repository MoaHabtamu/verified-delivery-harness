"""Fixes after round 21: a limit stated only in a rule still guards payments, and the practice check sees a second payment
of another amount and keeps what it found when the practice copy cannot be reset. A sandbox that does not let root switch
accounts still gets a working app. Calls that find their session ended open one new one, and build feedback, approvals and the
client's own delivery kinds are not lost."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from delivery_harness import builder
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import _with_contract_kinds
from delivery_harness.gate import isolation_mode
from delivery_harness.llm import MeteredLLMClient, estimate_cost
from delivery_harness.models import ProductMold, SubmitOrderRequest
from delivery_harness.practice_check import PAID_TWICE, paid_again, run_practice_check
from delivery_harness.product_template import runtime_lib
from delivery_harness.world_client import WorldMCPClient
from tests.test_round15_fixes import NOW, _build
from tests.test_round19_fixes import _mold, _rule

ORDER = SubmitOrderRequest.model_validate(
    {"order_id": "o", "run_id": "r", "kind": "new_product", "client_name": "C", "request_text": "Answer tickets.", "virtual_now": NOW,
     "world": {"mcp_url": "http://127.0.0.1:1", "factory_token": "f", "app_token": "a"}})


@pytest.mark.parametrize("said,limit", [
    (["Any refund above $150 needs approval."], 150.0),
    (["Refunds over 1,200 dollars wait for sign-off in the refunds channel. The late fee is $5."], 1200.0),
    (["A credit of $80 or more must be approved."], 80.0),
    (["Refunds above $150 need approval.", "Credits above $60 need approval."], 60.0),  # nothing is paid unasked
    (["Returns after more than 30 days need approval."], None),  # days, not money
    (["Refunds above $150 are paid by bank transfer."], None),
    (["An approved refund comes with a $5 voucher."], None),
])
async def test_a_limit_only_the_rules_state_still_guards_payments(tmp_path, said, limit):
    mold = await _mold(tmp_path, ORDER, {"approval_limit_usd": None, "rules": [_rule(s, f"rosa v1:Q{i}") for i, s in enumerate(said, 1)]}, turns=said)
    assert mold.approval_limit_usd == limit
    assert any(d.topic == "approval_limit_usd" for d in mold.decisions) is (limit is not None)


def _paid(amount: int, key: str, order: str = "A", refused: str = "") -> str:
    out = {"ok": False, "error": refused} if refused else {"ok": True, "data": {}}
    return json.dumps({"tool": "payments_refund", "args": {"order_id": order, "amount": amount, "idempotency_key": key},
                       "result": json.dumps({"content": [{"type": "text", "text": json.dumps(out)}], "isError": bool(refused)})})


@pytest.mark.parametrize("first,repeat,twice", [
    (_paid(100, "a"), _paid(40, "b"), True),  # another amount is still a second payment
    (_paid(100, "a"), _paid(100, "a"), False),
    (_paid(100, "a"), _paid(40, "b", order="B"), False),
    (_paid(100, "a", refused="amount_exceeds_remaining"), _paid(40, "b"), False),  # the first was never paid
])
async def test_findings_survive_a_failed_reset_and_a_new_amount(first, repeat, twice):
    class World:
        async def list_tools(self):
            return []

        async def practice_reset(self):
            raise RuntimeError("closed")

    class Deployer:
        async def practice_run(self, _deliveries, **_kw):
            return ["handled"], [first], [], [repeat]

    assert any(p.startswith(PAID_TWICE) for p in paid_again([first], [repeat])) is twice
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", delivery_kinds=["schedule.weekly"])
    done, problems = await run_practice_check(Deployer(), World(), mold, NOW)
    assert bool(problems) is twice and "could not be reset: RuntimeError" in done


@pytest.mark.parametrize("refusal,mode", [(PermissionError(1, "Operation not permitted"), "same account"), (None, "separate accounts"), (OSError(5, "I/O error"), "separate accounts")])
def test_root_without_the_right_to_switch_accounts_uses_the_one_it_has(monkeypatch, refusal, mode):
    """Only a plain refusal counts: any other fault must not quietly give up the separate accounts."""
    def run(*_a, **_k):
        if refusal:
            raise refusal

    monkeypatch.setattr(builder.os, "geteuid", lambda: 0)
    monkeypatch.setattr(builder.os, "chown", lambda *_a: None)
    monkeypatch.setattr(builder.subprocess, "run", run)
    builder.can_switch_accounts.cache_clear()
    try:
        assert isolation_mode() == mode
    finally:
        builder.can_switch_accounts.cache_clear()


@pytest.mark.parametrize("client", ["harness", "app"])
async def test_calls_that_find_the_session_ended_open_one_new_session(tmp_path, monkeypatch, client):
    """Even a call that is never retried, and even when several find it at once."""
    live, opened, ran = {"s0"}, [], []

    async def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "initialize":
            opened.append(f"s{len(opened)}")
            live.add(opened[-1])
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {}}, headers={"mcp-session-id": opened[-1]})
        sid = request.headers.get("mcp-session-id")
        await asyncio.sleep(0.02 * (1 + body.get("params", {}).get("arguments", {}).get("n", 0)))
        if sid not in live:
            return httpx.Response(404, text="no such session")
        if "id" not in body:
            return httpx.Response(202)
        if body["method"] == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": []}})
        ran.append(body["params"]["arguments"]["n"])
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": {"ok": True}}})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    if client == "harness":
        world = WorldMCPClient("http://w/mcp", "t")

        def call(n):
            return world.call_tool("endpoint_inbox_ack", {"n": n}, retries=0)
    else:
        world = runtime_lib.ProductWorldClient("http://w/mcp", "t", runtime_lib.StateStore(tmp_path / "s.sqlite"))

        def call(n):
            return world.call_tool("orders_get", {"n": n})
    await call(0)
    live.clear()
    await asyncio.gather(*(call(n) for n in (1, 2, 3)))
    assert sorted(ran) == [0, 1, 2, 3] and opened == ["s0", "s1"]


async def test_a_failed_attempt_does_not_lose_what_the_checks_found(tmp_path, monkeypatch):
    real, seen = orchestrator_module.BuilderStage.implement, []

    async def implement(self, **kw):
        seen.append(kw.get("sanitized_gate_feedback"))
        if len(seen) in (2, 3):
            raise RuntimeError("HTTP 503")
        return await real(self, **kw)

    async def check(*_a, **_k):
        return "1 refused", [] if len(seen) > 3 else ["helpdesk_reply was refused"]

    monkeypatch.setattr(orchestrator_module, "run_practice_check", check)
    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    await _build(tmp_path, monkeypatch, max_build_retries=4)
    assert seen[1] == ["helpdesk_reply was refused"]
    assert seen[2] == ["helpdesk_reply was refused", "Build error on attempt 2: HTTP 503"]
    assert seen[3] == ["helpdesk_reply was refused", "Build error on attempt 3: HTTP 503"]


async def test_a_polled_approval_keeps_what_was_asked_and_waits_for_the_app(tmp_path):
    orch = orchestrator_module.HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps({"tool": "teamchat_request_approval", "args": {"amount": 20000, "text": "Refund A-1"}, "result": json.dumps({"approval_id": "a"})}) + "\n")
    events, answers = [], [202, 503, 200]

    class World:
        async def call_tool(self, *_a, **_k):
            return {"status": "approved"}

    async def receive(*, event, **_k):
        events.append(event["data"])
        return answers[len(events) - 1], {}

    orch.receive_event = receive
    task = asyncio.create_task(orch._poll_approvals("p", World(), trace, every_s=0.01))
    await asyncio.sleep(0.3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await orch.shutdown()
    assert len(events) == 3  # until the app has handled it, and not after
    assert events[0] == {"amount": 20000, "subject": "Refund A-1", "status": "approved", "approval_id": "a", "decision": "approved"}


@pytest.mark.parametrize("named,want", [
    (["ticket.created", "ticket.updated"], ["ticket.created", "ticket.updated"]),  # a second kind of the client's own
    (["ticket.message_received"], ["ticket.created"]),  # a name made up for the contract's
])
def test_a_second_ticket_kind_is_kept(named, want):
    assert _with_contract_kinds({"delivery_kinds": named}, {"helpdesk_reply"})["delivery_kinds"] == want


@pytest.mark.parametrize("estimate", [estimate_cost, runtime_lib._estimate_cost])
def test_a_dated_model_name_has_its_price(estimate):
    assert estimate("claude-3-5-sonnet-20241022", 10**6, 0) == 3.0 and estimate("claude-3-5-haiku-20241022", 10**6, 0) == 0.8


async def test_a_gateway_error_sent_as_a_success_is_tried_again(tmp_path, monkeypatch):
    asked = []

    def answer(_request: httpx.Request) -> httpx.Response:
        asked.append(1)
        if len(asked) == 1:
            return httpx.Response(200, json={"error": {"message": "upstream"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"order_id": "A"}'}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    budget = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path)).budget_db_path  # the app spends nothing without it
    for name, value in {"APP_BUDGET_DB": str(budget), "APP_LLM_PROVIDER": "openai", "APP_LLM_MODEL": "gpt-4o-mini", "APP_OPENAI_API_KEY": "k", "APP_OPENAI_BASE_URL": "http://m/v1", "APP_BUDGET_USD": "1"}.items():
        monkeypatch.setenv(name, value)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    found = await runtime_lib.BoundedExtractor().extract_json("s", untrusted_text="order A")
    assert found == {"order_id": "A"} and len(asked) == 2
