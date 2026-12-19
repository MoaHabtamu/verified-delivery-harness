"""Fixes after round 18: keep budget for the change and the shift, and pick a replacement model whose price is known."""

from __future__ import annotations

import importlib
import json
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import DiscoveryStage, _texts
from delivery_harness.examiner import HOLDOUT_HARNESS_PY
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MeteredLLMClient
from delivery_harness.models import DeliveryLogEntry, SubmitOrderRequest
from delivery_harness.orchestrator import event_key
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from tests.test_llm_pipeline import InvoiceWorldServer, StubOpenAIServer
from tests.test_round15_fixes import NOW, _build
from tests.test_round16_fixes import UNIT_ERROR


async def _build_then_change(tmp_path, monkeypatch) -> None:
    llm, world = StubOpenAIServer().start(), InvoiceWorldServer().start()
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", llm.base_url)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "stub")
    for name in ("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    orch = orchestrator_module.HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    base = {"run_id": "r1", "client_name": "Northstar AP", "request_text": "Pay invoices.", "virtual_now": NOW,
            "world": {"mcp_url": world.mcp_url, "factory_token": "f", "app_token": "a"}}
    try:
        orch.submit_order(SubmitOrderRequest.model_validate({**base, "order_id": "o1", "kind": "new_product"}))
        await orch._orders["o1"].task
        orch.submit_order(SubmitOrderRequest.model_validate({**base, "order_id": "o2", "kind": "change", "product_id": orch._orders["o1"].product_id}))
        await orch._orders["o2"].task
    finally:
        await orch.shutdown()
        llm.stop()
        world.stop()


@pytest.mark.parametrize("spent,attempts", [(0.0, 3), (13.0, 1)])
async def test_a_build_that_passed_is_not_improved_past_half_the_budget(tmp_path, monkeypatch, spent, attempts):
    real, shas = orchestrator_module.BuilderStage.implement, []

    async def implement(self, **kw):
        shas.append(await real(self, **kw))
        self.last_verify_errors = [UNIT_ERROR]
        return shas[-1]

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    monkeypatch.setattr(MeteredLLMClient, "run_spend_usd", lambda self: spent)
    _cfg, tracker, _world = await _build(tmp_path, monkeypatch, max_build_retries=3, budget_usd=25.0)
    assert tracker.state == "live" and len(shas) == attempts, tracker.note


@pytest.mark.parametrize("provider,listed,want", [
    ("openai", ["mystery-9000", "openai/gpt-4o-mini", "openai/gpt-4o"], "openai/gpt-4o"),
    ("anthropic", ["claude-mystery", "claude-haiku-4-5", "claude-opus-4-5"], "claude-opus-4-5"),
    ("openai", ["mystery-9000", "odd-1"], "mystery-9000"),
])
async def test_a_replacement_model_is_one_whose_price_is_known(tmp_path, provider, listed, want):
    class Models(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"data": [{"id": m} for m in listed]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Models)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path), budget_usd=1.0, budget_db_path=tmp_path / "b.sqlite")
        url = f"http://127.0.0.1:{server.server_port}/v1"
        assert await getattr(llm, f"_discover_{provider}_model")(url, "k") == want
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("asked,paying,other", [
    ({"text": "Refund BB-3, $200"}, {"payment_id": "pay-BB-3"}, False),
    ({"text": "Refund BB-3, $200"}, {"payment_id": "pay-BB-1"}, True),
    ({"text": "Refund BB-3 (BB-1 was refunded before)"}, {"order_id": "BB-3"}, False),
    ({"text": "Refund for cus-3 on BB-3"}, {"order_id": "BB-1", "customer_id": "cus-3"}, True),
    ({"text": "Ticket TKT-9: spoiled box"}, {"payment_id": "pay-BB-1"}, False),  # names no order, so the guard cannot tell
    ({"text": "Refund the whole box"}, {"order_id": "BB-1"}, False),
    ({"text": "Refund ORD-101"}, {"order_id": "ORD-101", "line_id": "ORD-101-L1", "payment_id": "ORD-101-PAY"}, False),
    ({"text": "Refund ord-101"}, {"order_id": "ORD-101"}, False),
    ({"text": "Refund ORD-101"}, {"order_id": "ORD-1012"}, True),
])
async def test_an_approval_for_one_order_does_not_pay_another(tmp_path, monkeypatch, asked, paying, other):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)
    world._tool_amount_in_cents = {"payments_refund": True, "teamchat_request_approval": True}
    world._initialized, world._tool_fields = True, {"payments_refund": {"amount"}}
    paid = []

    async def rpc(method, params):
        paid.append(params["name"])
        return {"structuredContent": {"approval_id": "a1", "status": "pending"} if "approval" in params["name"] else {"ok": True}}

    async def ready():
        return None

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)
    await world.call_tool("teamchat_request_approval", {"channel": "refunds", "amount": 20000, **asked}, idempotency_key="ask")
    store.note_approval({"approval_id": "a1", "decision": "approved", "amount": 20000, "subject": "Approval a1"})
    pay = world.call_tool("payments_refund", {"amount": 17500, **paying}, idempotency_key="pay", approved_override=True)
    if other:
        with pytest.raises(runtime_lib.ApprovalGuardError):
            await pay
    else:
        await pay
    assert ("payments_refund" in paid) is not other


def test_a_held_delivery_counts_once_even_without_its_second_row(tmp_path):
    ledger = LedgerStore(tmp_path / "ledger", tmp_path / "deliveries", tmp_path)

    def row(rid, version, status, ms, at):
        ledger.record_delivery(DeliveryLogEntry(timestamp=f"2026-12-18T10:{at}+00:00", run_id="r", product_id="p", request_id=rid, kind="ticket.created", virtual_now="2026-12-14T10:00:00Z",
                                                served_by_version=version, status=status, latency_ms=ms, summary=""))

    row("a", "harness-hold", "deferred", 15000.0, "00:15")
    row("a:after-change", "v2", "handled", 1000.0, "05:00")  # 285 s later
    row("b", "harness-hold", "deferred", 14000.0, "00:20")  # the harness stopped before it could be handled
    text = ledger.write_results_md().read_text()
    assert "served:** 2 (2 of them held first" in text
    assert "| `r` | `p` | 2 | 1 | 1 | 0 | 0 | 157000.0 |" in text


@pytest.mark.parametrize("status,remembered", [(401, True), (404, True), (500, False)])
async def test_a_provider_that_will_not_answer_is_replaced_by_the_other(tmp_path, monkeypatch, status, remembered):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.sandbox_model_mode, cfg.model_api_key = True, "k"
    cfg.anthropic_base_url, cfg.openai_base_url = "http://anthropic.invalid", "http://openai.invalid"
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if request.url.host.startswith("anthropic") or request.method == "GET":
            return httpx.Response(status, json={"error": {"type": "not_found_error", "message": "no"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    real = httpx.AsyncClient
    monkeypatch.setattr("delivery_harness.llm.httpx.AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    llm = MeteredLLMClient(cfg, budget_usd=5.0, budget_db_path=tmp_path / "b.sqlite")
    llm.max_retries = 0
    route = replace(cfg.routes["discover"], provider="anthropic", model="claude-sonnet-4-6")
    for _ in range(2):
        done = await llm.complete(route=route, system="s", user="u", max_tokens=50)
        assert (done.text, done.provider) == ("hi", "openai")
    # A refused key or model is remembered, for the live app too; a passing fault is not.
    assert llm.is_available("anthropic") is not remembered
    assert (llm.runtime_env_vars(route)["APP_LLM_PROVIDER"] == "openai") is remembered


async def test_a_change_keeps_the_real_answers_read_before_the_shift(tmp_path, monkeypatch):
    record, seen, real = {"erp_get_invoice": {"invoice_id": "INV-1", "total": 40}}, [], DiscoveryStage.run

    async def run(self, **kw):
        async def probe(*_a, **_k):
            return {}, record if kw["order"].kind == "new_product" else {}  # the practice copy is closed during the shift

        monkeypatch.setattr(DiscoveryStage, "_probe_practice_context", probe)
        out = await real(self, **kw)
        seen.append(out[0].sample_tool_outputs)
        return out

    monkeypatch.setattr(DiscoveryStage, "run", run)
    await _build_then_change(tmp_path, monkeypatch)
    assert seen == [record, record]


def test_one_text_is_not_split_into_letters():
    assert _texts("ticket.created") == ["ticket.created"] and _texts(["a", " ", "b "]) == ["a", "b"] and _texts(None) == [] == _texts(" ")


@pytest.mark.parametrize("field,cents", [("amount_cents", True), ("amount_usd", False), ("refund_amount_cents", True), ("note", None)])
def test_the_unit_in_a_fields_name_counts(field, cents):
    assert runtime_lib._amounts_are_cents({}, {field: {"type": "number"}}) is cents


def test_a_decision_is_one_event_under_either_name():
    event = {"timestamp": "t", "data": {"approval_id": "a1", "decision": "approved"}}
    assert event_key("teamchat.decided", event) == event_key("approval.decided", event)


def test_the_examiner_sees_why_its_own_set_up_failed(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    gate = ReleaseGate(cfg, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), RepoManager(cfg))
    checks = tmp_path / "c"
    checks.mkdir()
    (checks / "test_holdout.py").write_text("import pytest\n\n@pytest.fixture\ndef app():\n    return {}['order_77']\n\ndef test_x(app):\n    pass\n")
    told_builder = gate._run_pytest(checks_dir=checks, candidate_dir=checks)[5]
    assert "order_77" in str(gate._failed_detail) and "order_77" not in str(told_builder)


def test_an_app_that_logs_a_lot_does_not_block_the_checks(tmp_path, monkeypatch):
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY)
    monkeypatch.syspath_prepend(str(tmp_path))
    BlackBoxTestSession = importlib.import_module("holdout_harness").BlackBoxTestSession
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text(
        "import sys\nfrom fastapi import FastAPI\napp = FastAPI()\n\n@app.get('/health')\ndef health():\n    return {'ok': True}\n\n"
        "@app.get('/noise')\ndef noise():\n    print('x' * 300000)\n    print('x' * 300000, file=sys.stderr, flush=True)\n    return {'ok': True}\n"
    )
    with BlackBoxTestSession(product_dir=app, state_db=tmp_path / "s.sqlite", tool_handler=lambda _n, _a: {}) as session:
        assert session.client.get("/noise", timeout=5.0).status_code == 200
    (app / "app.py").write_text("raise SystemExit('broken on purpose')\n")
    with pytest.raises(RuntimeError, match="broken on purpose"):
        BlackBoxTestSession(product_dir=app, state_db=tmp_path / "t.sqlite", tool_handler=lambda _n, _a: {}).__enter__()


def test_an_event_spells_an_id_like_the_records(tmp_path, monkeypatch):
    """A check sent refund.settled for `ORD-a1` about the order its own records call `ORD-A1`; three builds failed on it."""
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "holdout_harness", raising=False)
    BlackBoxTestSession = importlib.import_module("holdout_harness").BlackBoxTestSession
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text(
        "import os\nimport httpx\nfrom fastapi import FastAPI, Request\napp = FastAPI()\nURL = next(v for k, v in os.environ.items() if 'MCP_URL' in k)\n\n"
        "@app.get('/health')\ndef health():\n    return {'ok': True}\n\n"
        "@app.post('/deliver')\nasync def deliver(r: Request):\n    p = (await r.json())['payload']\n"
        "    if p.pop('look', None):\n"
        "        async with httpx.AsyncClient() as c:\n"
        "            await c.post(URL, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'orders_get', 'arguments': {}}})\n"
        "    return p\n"
    )
    record = {"order": {"id": "ORD-A1", "lines": [{"item_id": "b2"}, {"item_id": "B2"}]}}
    with BlackBoxTestSession(product_dir=app, state_db=tmp_path / "s.sqlite", tool_handler=lambda _n, _a: record) as s:
        s.deliver("1", "ticket.created", "2026-03-09T09:00:00Z", {"look": True})
        sent = {"order_id": "ORD-a1", "refund_id": "rf-9", "item_id": "b2", "note": "ord-a1"}
        assert s.deliver("2", "refund.settled", "2026-03-09T09:00:00Z", sent).json() == {**sent, "order_id": "ORD-A1"}


def test_a_check_cannot_hide_that_an_app_compares_who_decided(tmp_path, monkeypatch):
    """Attempt 4: every real approval said `by: aoife`, the app wanted `Aoife` or `Tomás`, and 48 of 48 checks sent it those."""
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "holdout_harness", raising=False)
    BlackBoxTestSession = importlib.import_module("holdout_harness").BlackBoxTestSession
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text(
        "from fastapi import FastAPI, Request\napp = FastAPI()\n\n@app.get('/health')\ndef health():\n    return {'ok': True}\n\n"
        "@app.post('/deliver')\nasync def deliver(r: Request):\n    return (await r.json())['payload']\n"
    )
    with BlackBoxTestSession(product_dir=app, state_db=tmp_path / "s.sqlite", tool_handler=lambda _n, _a: {}) as s:
        sent = {"approval_id": "ap_1", "amount": 1900, "decision": "approved", "approved": True, "by": "Aoife"}
        assert s.deliver("1", "approval.decided", "2026-03-09T09:00:00Z", sent).json() == {**sent, "by": "approver-id"}
        assert s.deliver("2", "ticket.created", "2026-03-09T09:00:00Z", {"by": "Aoife"}).json() == {"by": "Aoife"}
