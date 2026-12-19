"""Full End-to-End test of the LIVE LLM pipeline on a NON-HALDEN domain (Invoice + Scheduled Job).

Exercises:
- Real HTTP OpenAI-compatible stub LLM server (including 404 -> `/v1/models` auto-failover!)
- `DiscoveryStage._synthesize_mold_llm` (including `schedule.daily_sweep` delivery kind)
- `BuilderStage.analyse` + `BuilderStage._generate_files_with_llm` (per-file fenced Python!)
- `ExaminerStage._generate_with_llm` (with `pytest --collect-only` validation!)
- `ReleaseGate.evaluate` (process-isolated `BlackBoxTestSession`, verified coverage, `pass^3`, AST mutations!)
- `BlueGreenDeployer` + live `deliver` for `invoice.submitted`, `approval.decided`, and `schedule.daily_sweep`!
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from delivery_harness.config import HarnessConfig
from delivery_harness.security import sign_request
from delivery_harness.server import create_front_door_app


INVOICE_RULES_PY = '''"""Deterministic rules for Northstar Invoices."""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP

APPROVAL_LIMIT = Decimal("500.00")

def evaluate_invoice(amount: float, already_paid: bool = False) -> dict:
    amt = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if already_paid:
        return {"action": "reject", "amount": Decimal("0.00"), "needs_approval": False}
    if amt <= Decimal("0.00"):
        return {"action": "reject", "amount": Decimal("0.00"), "needs_approval": False}
    needs_approval = amt > APPROVAL_LIMIT
    return {"action": "pay", "amount": amt, "needs_approval": needs_approval}
'''

INVOICE_EXTRACTOR_PY = '''"""Bounded extractor for Northstar Invoices."""
from __future__ import annotations
from typing import Any
from runtime_lib import BoundedExtractor

async def extract_invoice(payload: dict[str, Any], extractor: BoundedExtractor) -> dict[str, Any]:
    return {
        "invoice_id": str(payload.get("invoice_id") or "INV-0"),
        "amount": float(payload.get("amount", 0.0)),
        "already_paid": bool(payload.get("already_paid", False)),
    }
'''

INVOICE_APP_PY = '''"""FastAPI product app for Northstar Invoices (handles invoice.submitted, approval.decided, schedule.daily_sweep)."""
from __future__ import annotations
from extractor import extract_invoice
from rules import evaluate_invoice
from runtime_lib import (
    BoundedExtractor,
    DeliverPayload,
    ProductWorldClient,
    StateStore,
    create_product_app,
    stable_idempotency_key,
)

async def handle_delivery(
    req: DeliverPayload,
    world: ProductWorldClient,
    store: StateStore,
    extractor: BoundedExtractor,
) -> tuple[str, str]:
    payload = req.payload or {}

    if req.kind == "schedule.daily_sweep":
        pending = store.list_pending("approval:")
        await world.call_tool(
            "ops_post_summary",
            {"date": req.virtual_now, "pending_count": len(pending)},
            idempotency_key=stable_idempotency_key("sweep", req.virtual_now),
        )
        return "handled", f"Daily sweep reported {len(pending)} pending approvals"

    if req.kind == "approval.decided":
        event_id = str(payload.get("event_id") or req.request_id)
        if store.is_event_done(event_id):
            return "handled", f"Duplicate approval {event_id} ignored"
        aid = str(payload.get("approval_id") or "")
        pend = store.get_pending(f"approval:{aid}")
        if not pend:
            return "deferred", f"Pending approval {aid} not found"
        if payload.get("approved"):
            await world.call_tool(
                "ledger_pay_invoice",
                {"invoice_id": pend["invoice_id"], "amount": pend["amount"]},
                idempotency_key=stable_idempotency_key("pay", pend["invoice_id"]),
                approved_override=True,
            )
        store.delete_pending(f"approval:{aid}")
        store.mark_event_done(event_id)
        return "handled", f"Processed approval {aid}"

    if req.kind == "invoice.submitted":
        info = await extract_invoice(payload, extractor)
        dec = evaluate_invoice(info["amount"], info["already_paid"])
        if dec["action"] == "reject":
            return "rejected", f"Rejected invoice {info['invoice_id']}"
        if dec["needs_approval"]:
            res = await world.call_tool(
                "teamchat_request_approval",
                {"invoice_id": info["invoice_id"], "amount": float(dec["amount"])},
                idempotency_key=stable_idempotency_key("app", info["invoice_id"]),
            )
            aid = str(res.get("approval_id") if isinstance(res, dict) else res)
            store.put_pending(f"approval:{aid}", {"invoice_id": info["invoice_id"], "amount": float(dec["amount"])})
            return "deferred", f"Requested approval {aid}"
        await world.call_tool(
            "ledger_pay_invoice",
            {"invoice_id": info["invoice_id"], "amount": float(dec["amount"])},
            idempotency_key=stable_idempotency_key("pay", info["invoice_id"]),
        )
        return "handled", f"Paid invoice {info['invoice_id']}"

    return "handled", f"Ignored {req.kind}"

app = create_product_app(version="v1", handler=handle_delivery)
'''

INVOICE_UNIT_TEST_PY = '''from decimal import Decimal
from rules import evaluate_invoice

def test_invoice_threshold():
    assert evaluate_invoice(200)["needs_approval"] is False
    assert evaluate_invoice(600)["needs_approval"] is True
    assert evaluate_invoice(100, already_paid=True)["action"] == "reject"
'''

INVOICE_HOLDOUT_PY = '''"""Black-box holdout tests for Northstar Invoices."""
from __future__ import annotations
import os
from pathlib import Path
from typing import Any
import pytest
from holdout_harness import BlackBoxTestSession

class InvoiceMockWorld:
    def __init__(self) -> None:
        self.paid: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.sweeps: list[dict[str, Any]] = []

    def handle_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "ledger_pay_invoice":
            self.paid.append(args)
            return {"ok": True}
        if name == "teamchat_request_approval":
            aid = f"INV-APP-{len(self.approvals) + 1}"
            self.approvals.append({**args, "approval_id": aid})
            return {"approval_id": aid}
        if name == "ops_post_summary":
            self.sweeps.append(args)
            return {"ok": True}
        return {"ok": True}

@pytest.fixture(scope="module")
def sess_env(tmp_path_factory):
    w = InvoiceMockWorld()
    db = tmp_path_factory.mktemp("inv_db") / "state.sqlite"
    with BlackBoxTestSession(
        product_dir=Path(os.environ["PRODUCT_APP_DIR"]),
        state_db=db,
        tool_handler=w.handle_tool,
        approval_limit_usd=500.0,
    ) as sess:
        yield sess, w

def test_inv_auto_pay_and_idempotency(sess_env):
    sess, w = sess_env
    r1 = sess.deliver("r-pay-1", "invoice.submitted", "2026-12-14T10:00:00Z", {"invoice_id": "INV-1", "amount": 200.0})
    assert r1.status_code == 200 and r1.json()["status"] == "handled"
    r2 = sess.deliver("r-pay-1", "invoice.submitted", "2026-12-14T10:00:00Z", {"invoice_id": "INV-1", "amount": 200.0})
    assert r2.json() == r1.json()
    assert len([p for p in w.paid if p["invoice_id"] == "INV-1"]) == 1

def test_inv_approval_and_sweep(sess_env):
    sess, w = sess_env
    r = sess.deliver("r-app-1", "invoice.submitted", "2026-12-14T10:00:00Z", {"invoice_id": "INV-2", "amount": 800.0})
    assert r.json()["status"] == "deferred"
    assert not [p for p in w.paid if p["invoice_id"] == "INV-2"]
    sw = sess.deliver("r-sweep-1", "schedule.daily_sweep", "2026-12-14T18:00:00Z", {})
    assert sw.status_code == 200
    assert w.sweeps[-1]["pending_count"] >= 1
    aid = w.approvals[-1]["approval_id"]
    ra = sess.deliver("r-app-dec", "approval.decided", "2026-12-14T18:05:00Z", {"event_id": "ev-1", "approval_id": aid, "approved": True})
    assert ra.json()["status"] == "handled"
    assert len([p for p in w.paid if p["invoice_id"] == "INV-2"]) == 1

def test_inv_reject_paid_or_zero(sess_env):
    sess, _ = sess_env
    r = sess.deliver("r-rej-1", "invoice.submitted", "2026-12-14T10:00:00Z", {"invoice_id": "INV-3", "amount": 100.0, "already_paid": True})
    assert r.json()["status"] == "rejected"
    r0 = sess.deliver("r-rej-2", "invoice.submitted", "2026-12-14T10:00:00Z", {"invoice_id": "INV-4", "amount": 0.0})
    assert r0.json()["status"] == "rejected"
'''


class StubOpenAIServer:
    """In-process OpenAI-compatible server that exercises 404 -> /v1/models failover and full LLM stages."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.served_model = "sandbox-llm-v1"
        self._srv: HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self) -> "StubOpenAIServer":
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                if self.path.endswith("/models"):
                    raw = json.dumps({"data": [{"id": stub.served_model}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                stub.calls.append(body)

                # Force 404 if client requests an unknown model name -> tests /v1/models failover!
                if body.get("model") != stub.served_model:
                    raw = json.dumps({"error": {"message": "model not found"}}).encode("utf-8")
                    self.send_response(404)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                sys_msg = body["messages"][0]["content"]
                usr_msg = body["messages"][1]["content"]
                reply_text = stub._respond(sys_msg, usr_msg)
                out = {
                    "choices": [{"message": {"content": reply_text}}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 80, "cost_usd": 0.002},
                }
                raw = json.dumps(out).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._srv = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._srv.server_address[1]
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()

    def _respond(self, sys_msg: str, usr_msg: str) -> str:
        if "conducting discovery" in sys_msg:
            return json.dumps({"done": True, "questions": []})
        if "Synthesize a complete, unambiguous ProductMold" in sys_msg:
            return json.dumps({
                "summary": "Pay vendor invoices <= $500 automatically, require approval > $500, reject already-paid/zero invoices, and report pending approvals on schedule.daily_sweep.",
                "success_criteria": ["Zero unauthorized payments"],
                "delivery_kinds": ["invoice.submitted", "approval.decided", "schedule.daily_sweep"],
                "payload_schemas": {
                    "invoice.submitted": {"invoice_id": "str", "amount": "float", "already_paid": "bool"},
                    "approval.decided": {"event_id": "str", "approval_id": "str", "approved": "bool"},
                    "schedule.daily_sweep": {},
                },
                "rules": [
                    {"id": "INV1", "title": "Auto-pay up to $500", "description": "Pay invoices <= $500", "category": "calculation", "moves_money": True, "source": "persona:cfo (Q1)", "reason": "CFO policy", "is_default": False},
                    {"id": "INV2", "title": "Approval above $500", "description": "Invoices > $500 require approval; daily sweep reports pending", "category": "approval", "moves_money": True, "source": "persona:cfo (Q1)", "reason": "CFO policy", "is_default": False},
                    {"id": "INV3", "title": "Reject paid or <=0", "description": "Reject already-paid or non-positive invoices", "category": "eligibility", "moves_money": False, "source": "persona:cfo (Q1)", "reason": "CFO policy", "is_default": False},
                ],
                "decisions": [],
                "approval_limit_usd": 500.0,
                "approval_channel": "#ap-approvals",
                "reply_signature": "Northstar AP",
                "change_notes": [],
            })
        if "Write a concise Markdown implementation plan" in sys_msg:
            return "# Plan\nImplement deterministic rules, extractor, app, and unit tests."
        if "Write ONLY `rules.py`" in sys_msg:
            return f"```python\n{INVOICE_RULES_PY}\n```"
        if "Write ONLY `extractor.py`" in sys_msg:
            return f"```python\n{INVOICE_EXTRACTOR_PY}\n```"
        if "Write ONLY `app.py`" in sys_msg:
            return f"```python\n{INVOICE_APP_PY}\n```"
        if "Write ONLY `test_unit.py`" in sys_msg:
            return f"```python\n{INVOICE_UNIT_TEST_PY}\n```"
        if "writing BLACK-BOX holdout tests" in sys_msg:
            return f"```python\n{INVOICE_HOLDOUT_PY}\n```"
        if "map each rule ID ONLY to the exact" in sys_msg:
            return json.dumps({
                "coverage_map": {
                    "INV1": ["test_inv_auto_pay_and_idempotency"],
                    "INV2": ["test_inv_approval_and_sweep"],
                    "INV3": ["test_inv_reject_paid_or_zero"],
                },
                "money_tests": ["test_inv_auto_pay_and_idempotency", "test_inv_approval_and_sweep"],
            })
        return "{}"


class InvoiceWorldServer:
    """Non-Halden World MCP Server for Northstar Invoices."""

    def __init__(self) -> None:
        self.paid: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.sweeps: list[dict[str, Any]] = []
        self.build_complete: list[dict[str, Any]] = []
        self._srv: HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def mcp_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def start(self) -> "InvoiceWorldServer":
        w = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                method = body.get("method")
                rid = body.get("id")
                if method == "initialize":
                    res = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}
                elif method == "notifications/initialized":
                    self.send_response(200)
                    self.end_headers()
                    return
                elif method == "tools/list":
                    res = {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
                        {"name": "view", "description": "view", "inputSchema": {"type": "object"}},
                        {"name": "ask_person", "description": "ask", "inputSchema": {"type": "object"}},
                        {"name": "mark_build_complete", "description": "done", "inputSchema": {"type": "object"}},
                        {"name": "ledger_pay_invoice", "description": "pay", "inputSchema": {"type": "object"}},
                        {"name": "teamchat_request_approval", "description": "approve", "inputSchema": {"type": "object"}},
                        {"name": "ops_post_summary", "description": "sweep summary", "inputSchema": {"type": "object"}},
                    ]}}
                elif method == "tools/call":
                    name = body["params"]["name"]
                    args = body["params"].get("arguments", {})
                    if name == "view":
                        out = {"people": [{"id": "cfo", "name": "Dana", "role": "CFO"}]}
                    elif name == "ask_person":
                        out = {"answer": "Auto-pay invoices <= $500. Above $500 needs approval in #ap-approvals. Daily sweep schedule.daily_sweep posts pending count."}
                    elif name == "mark_build_complete":
                        w.build_complete.append(args)
                        out = {"ok": True}
                    elif name == "ledger_pay_invoice":
                        w.paid.append(args)
                        out = {"ok": True}
                    elif name == "teamchat_request_approval":
                        aid = f"AP-{len(w.approvals) + 1}"
                        w.approvals.append({**args, "approval_id": aid})
                        out = {"approval_id": aid}
                    elif name == "ops_post_summary":
                        w.sweeps.append(args)
                        out = {"ok": True}
                    else:
                        out = {"ok": True}
                    res = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(out)}]}}
                else:
                    res = {"jsonrpc": "2.0", "id": rid, "result": {}}
                raw = json.dumps(res).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._srv = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._srv.server_address[1]
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()


@pytest.mark.asyncio
async def test_live_llm_pipeline_non_halden_domain(tmp_path: Path, monkeypatch):
    llm_srv = StubOpenAIServer().start()
    world_srv = InvoiceWorldServer().start()
    bare_remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True, capture_output=True)

    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", llm_srv.base_url)
    monkeypatch.delenv("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "stub-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.registration_secret = "llm-e2e-secret"
    cfg.git_remote = str(bare_remote)
    app, orch = create_front_door_app(cfg)

    async def call_fd(client: httpx.AsyncClient, tool: str, args: dict) -> dict:
        raw = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        ).encode("utf-8")
        r = await client.post(
            "/mcp",
            content=raw,
            headers={**sign_request(cfg.registration_secret, raw), "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        )
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert not res.get("isError"), res
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])

    try:
        async with app.app.router.lifespan_context(app.app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=60.0) as client:
                sub = await call_fd(client, "submit_order", {
                    "order_id": "ord-inv-1",
                    "run_id": "run-inv-1",
                    "kind": "new_product",
                    "client_name": "Northstar AP",
                    "request_text": "Automate vendor invoice payments and daily pending approval sweeps.",
                    "world": {"mcp_url": world_srv.mcp_url, "factory_token": "ft", "app_token": "at"},
                    "virtual_now": "2026-12-14T08:00:00Z",
                })
                pid = sub["product_id"]

                st = None
                for _ in range(360):
                    st = await call_fd(client, "order_status", {"order_id": "ord-inv-1"})
                    if st["state"] in ("live", "failed"):
                        break
                    await asyncio.sleep(0.25)

                assert st is not None and st["state"] == "live", st
                assert st["release"] == "v1"
                assert "DEGRADED" not in json.dumps(world_srv.build_complete), world_srv.build_complete
                assert len(world_srv.build_complete) == 1
                assert "DEGRADED" not in world_srv.build_complete[0]["release"]["notes"], world_srv.build_complete
                # Verify real LLM calls happened, auto-failed-over from gpt-4o -> sandbox-llm-v1,
                # AND ledger/stages.jsonl logged the ACTUAL executed model (`sandbox-llm-v1`), not `gpt-4o`!
                assert any(c["model"] == "sandbox-llm-v1" for c in llm_srv.calls)
                llm_stages = [s for s in orch.ledger.load_stages() if s.stage in ("discover", "analyse", "examine", "implement")]
                assert all(s.model == "sandbox-llm-v1" for s in llm_stages), [(s.stage, s.model) for s in llm_stages]

                # Live deliveries on the LLM-generated non-Halden app:
                d1 = await call_fd(client, "deliver", {
                    "product_id": pid, "request_id": "i-1", "kind": "invoice.submitted",
                    "virtual_now": "2026-12-14T09:00:00Z", "payload": {"invoice_id": "INV-10", "amount": 250.0},
                })
                assert d1["status"] == "handled"
                assert len(world_srv.paid) == 1

                d2 = await call_fd(client, "deliver", {
                    "product_id": pid, "request_id": "i-2", "kind": "invoice.submitted",
                    "virtual_now": "2026-12-14T09:05:00Z", "payload": {"invoice_id": "INV-20", "amount": 900.0},
                })
                assert d2["status"] == "deferred"

                # Scheduled job delivery!
                d_sw = await call_fd(client, "deliver", {
                    "product_id": pid, "request_id": "i-sw", "kind": "schedule.daily_sweep",
                    "virtual_now": "2026-12-14T18:00:00Z", "payload": {},
                })
                assert d_sw["status"] == "handled"
                assert world_srv.sweeps[-1]["pending_count"] == 1
    finally:
        await orch.shutdown()
        llm_srv.stop()
        world_srv.stop()
