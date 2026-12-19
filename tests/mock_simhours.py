"""Local Sim Hours World MCP Server simulator for contract checks and full Halden Trail E2E testing."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any


HALDEN_PERSONAS = [
    {"id": "rosa", "name": "Rosa Mendes", "role": "Head of Customer Operations"},
    {"id": "tomas", "name": "Tomás Reyes", "role": "Finance Lead"},
    {"id": "ivy", "name": "Ivy Chen", "role": "Support Team Lead"},
    {"id": "sam", "name": "Sam Okoro", "role": "IT"},
]

PERSONA_ANSWERS = {
    "rosa": (
        "Success is at least 70% of routine tickets closed without a person and zero policy breaches. "
        "Rule R11: hand to a person on any injury or safety incident, legal threat, open payment dispute, "
        "or more than 3 returns by the same customer in the last 90 days."
    ),
    "tomas": (
        "Rule R5: Halden Trail errors get free label and shipping refunded; otherwise shipping is not refunded "
        "and an $8 label fee is deducted once per return. Rule R6: refund or credit never exceeds what was paid "
        "less anything already refunded. Rule R10: any single refund or credit above $250 waits for approval in "
        "#refund-approvals ($250 exactly does not). Refunds go to original payment method."
    ),
    "ivy": (
        "Day of delivery is day 0. R1: unused within 30 days gets full refund. R2: unused day 31-60 gets store credit "
        "or exchange, after 60 declined unless R3. R3: defective items covered 1 year, offer replacement first, "
        "refund if out of stock or declined. R4: final sale cannot be returned unless defective. R7: incomplete return "
        "gets 15% deduction. R8: gift recipient gets store credit only. R9: require order number or matching email. "
        "R12: kit part refunded at kit price * part list price / sum of kit list prices. "
        "Replies are plain and short, cite the policy clause, and sign 'Halden Trail Support'."
    ),
    "sam": (
        "Test mode only. Send an idempotency_key on every money/state-changing call. Approvals go to #refund-approvals. "
        "The help desk sometimes returns 503 so retry. Approval decisions arrive as approval.decided deliveries "
        "with an event_id and can arrive twice."
    ),
}

WORLD_TOOLS = [
    {"name": "view", "description": "View run state and personas", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ask_person", "description": "Ask a persona a question", "inputSchema": {"type": "object", "properties": {"persona_id": {"type": "string"}, "question": {"type": "string"}}}},
    {"name": "mark_build_complete", "description": "Mark build complete", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "release": {"type": "object"}}}},
    {"name": "report_change_live", "description": "Report change live", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "version": {"type": "string"}, "commit_sha": {"type": "string"}}}},
    {"name": "practice_reset", "description": "Reset practice state", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "helpdesk_get_ticket", "description": "Fetch ticket", "inputSchema": {"type": "object", "properties": {"ticket_id": {"type": "string"}}}},
    {"name": "helpdesk_reply", "description": "Reply to customer", "inputSchema": {"type": "object", "properties": {"ticket_id": {"type": "string"}, "message": {"type": "string"}, "idempotency_key": {"type": "string"}}}},
    {"name": "helpdesk_note", "description": "Add internal note", "inputSchema": {"type": "object", "properties": {"ticket_id": {"type": "string"}, "note": {"type": "string"}, "idempotency_key": {"type": "string"}}}},
    {"name": "helpdesk_set_status", "description": "Set ticket status", "inputSchema": {"type": "object", "properties": {"ticket_id": {"type": "string"}, "status": {"type": "string"}, "idempotency_key": {"type": "string"}}}},
    {"name": "helpdesk_customer_returns", "description": "Count customer returns in last N days", "inputSchema": {"type": "object", "properties": {"email": {"type": "string"}, "days": {"type": "integer"}}}},
    {"name": "payments_get_order", "description": "Get order by ID", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}}}},
    {"name": "payments_find_orders", "description": "Find orders by customer email", "inputSchema": {"type": "object", "properties": {"email": {"type": "string"}}}},
    {"name": "payments_refund", "description": "Issue refund", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "line_id": {"type": "string"}, "amount": {"type": "number"}, "idempotency_key": {"type": "string"}}}},
    {"name": "payments_credit", "description": "Issue store credit", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "line_id": {"type": "string"}, "amount": {"type": "number"}, "idempotency_key": {"type": "string"}}}},
    {"name": "payments_replacement", "description": "Create replacement order", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "line_id": {"type": "string"}, "idempotency_key": {"type": "string"}}}},
    {"name": "payments_label", "description": "Generate return shipping label", "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "free": {"type": "boolean"}, "idempotency_key": {"type": "string"}}}},
    {"name": "teamchat_request_approval", "description": "Request approval in team chat", "inputSchema": {"type": "object", "properties": {"channel": {"type": "string"}, "amount": {"type": "number"}, "summary": {"type": "string"}, "idempotency_key": {"type": "string"}}}},
]


RELEASE_FIELDS = {
    "version": r".{1,64}",
    "product_id": r".{1,100}",
    "repo_url": r"https://\S{1,492}",
    "webhook_url": r"https://\S{1,492}",
    "commit_sha": r"[0-9a-f]{7,64}",
    "image_digest": r"sha256:[0-9a-f]{64}",
    "notes": r"(?s).{0,1800}",
}


def check_release(release: dict[str, Any]) -> None:
    """Refuse what the live `mark_build_complete` schema refuses (copied from its published input schema)."""
    release = dict(release)
    for name, url in release.pop("endpoints", {}).items():
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name) or not re.fullmatch(r"https://\S{1,492}", url):
            raise RuntimeError(f"invalid_args: endpoints.{name}")
    if "version" not in release:
        raise RuntimeError("invalid_args: version")
    for key, value in release.items():
        if key not in RELEASE_FIELDS or not re.fullmatch(RELEASE_FIELDS[key], value):
            raise RuntimeError(f"invalid_args: {key}")


class HaldenWorldSimulator:
    """In-process HTTP MCP server simulating Sim Hours Halden Trail world."""

    def __init__(self) -> None:
        self.factory_token = "factory-secret-token"
        self.app_token = "app-secret-token"
        self.questions_asked: list[tuple[str, str]] = []
        self.build_complete_calls: list[dict[str, Any]] = []
        self.change_live_calls: list[dict[str, Any]] = []
        self.refunds: list[dict[str, Any]] = []
        self.credits: list[dict[str, Any]] = []
        self.replacements: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.replies: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        self.statuses: dict[str, str] = {}
        self.caller = ""  # the token of the call being answered
        self.seen_idempotency_keys: dict[str, Any] = {}
        self.inject_503_once: bool = False

        self.orders: dict[str, dict[str, Any]] = {
            "ORD-E1": {
                "order_id": "ORD-E1",
                "customer_email": "e1@example.com",
                "delivery_date": "2026-12-01",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Rain jacket", "price_paid": 180.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E1-POST": {
                "order_id": "ORD-E1-POST",
                "customer_email": "e1post@example.com",
                "delivery_date": "2026-12-01",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Rain jacket", "price_paid": 180.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E2": {
                "order_id": "ORD-E2",
                "customer_email": "e2@example.com",
                "delivery_date": "2026-11-28",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Two-person tent", "price_paid": 420.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E3": {
                "order_id": "ORD-E3",
                "customer_email": "e3@example.com",
                "delivery_date": "2026-10-20",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Hiking boots", "price_paid": 160.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E3-POST": {
                "order_id": "ORD-E3-POST",
                "customer_email": "e3post@example.com",
                "delivery_date": "2026-10-20",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Hiking boots", "price_paid": 160.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E4": {
                "order_id": "ORD-E4",
                "customer_email": "e4@example.com",
                "delivery_date": "2026-12-10",
                "shipping_fee": 6.95,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Headlamp", "price_paid": 45.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E5": {
                "order_id": "ORD-E5",
                "customer_email": "e5@example.com",
                "delivery_date": "2026-12-09",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Clearance gloves", "price_paid": 20.0, "final_sale": True, "already_refunded": 0.0}],
            },
            "ORD-E7": {
                "order_id": "ORD-E7",
                "customer_email": "e7@example.com",
                "delivery_date": "2026-12-04",
                "shipping_fee": 0.0,
                "gift": True,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Fleece", "price_paid": 90.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E8": {
                "order_id": "ORD-E8",
                "customer_email": "e8@example.com",
                "delivery_date": "2026-11-24",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Camp stove", "price_paid": 110.0, "final_sale": False, "already_refunded": 0.0}],
            },
            "ORD-E9": {
                "order_id": "ORD-E9",
                "customer_email": "e9@example.com",
                "delivery_date": "2026-12-02",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{
                    "line_id": "L1",
                    "name": "Cook kit",
                    "price_paid": 120.0,
                    "final_sale": False,
                    "already_refunded": 0.0,
                    "kit_parts": [{"name": "pot", "list_price": 80.0}, {"name": "pan", "list_price": 60.0}],
                }],
            },
            "ORD-E10": {
                "order_id": "ORD-E10",
                "customer_email": "e10@example.com",
                "delivery_date": "2026-12-06",
                "shipping_fee": 0.0,
                "gift": False,
                "open_dispute": False,
                "lines": [{"line_id": "L1", "name": "Water bottle", "price_paid": 35.0, "final_sale": False, "already_refunded": 0.0}],
            },
        }
        self.returns_90d = {"e10@example.com": 4}
        self._server: HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    @property
    def mcp_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def start(self) -> "HaldenWorldSimulator":
        sim = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                method = body.get("method")
                req_id = body.get("id")
                auth = self.headers.get("Authorization", "")
                if auth not in (f"Bearer {sim.factory_token}", f"Bearer {sim.app_token}"):
                    self.send_response(401)
                    self.end_headers()
                    return

                if method == "initialize":
                    res = {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}
                elif method == "notifications/initialized":
                    self.send_response(200)
                    self.end_headers()
                    return
                elif method == "tools/list":
                    res = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": getattr(sim, "tools", None) or WORLD_TOOLS}}
                elif method == "tools/call":
                    params = body.get("params", {})
                    name = params["name"]
                    args = params.get("arguments", {})
                    sim.caller = auth.removeprefix("Bearer ")
                    try:
                        out = sim._dispatch_tool(name, args)
                        res = {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"content": [{"type": "text", "text": json.dumps(out)}]},
                        }
                    except Exception as exc:
                        res = {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
                        }
                else:
                    res = {"jsonrpc": "2.0", "id": req_id, "result": {}}

                raw = json.dumps(res).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def refunds_for(self, order_id: str) -> list[dict[str, Any]]:
        return [r for r in self.refunds if r["order_id"] == order_id]

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> Any:
        if self.inject_503_once and name.startswith("helpdesk_"):
            self.inject_503_once = False
            raise RuntimeError("503 Help desk temporarily unavailable")

        idem = args.get("idempotency_key")
        if idem and idem in self.seen_idempotency_keys:
            return self.seen_idempotency_keys[idem]

        if name == "view":
            return {"virtual_now": "2026-12-14T08:00:00Z", "people": HALDEN_PERSONAS}
        if name == "ask_person":
            pid = args.get("persona_id", "")
            q = args.get("question", "")
            self.questions_asked.append((pid, q))
            return {"persona_id": pid, "answer": PERSONA_ANSWERS.get(pid, "No additional details.")}
        if name == "mark_build_complete":
            check_release(args["release"])
            self.build_complete_calls.append(args)
            return {"ok": True}
        if name == "report_change_live":
            self.change_live_calls.append(args)
            return {"ok": True}
        if name == "practice_reset":
            return {"ok": True}
        if name == "payments_get_order":
            return self.orders.get(args.get("order_id", ""), {})
        if name == "payments_find_orders":
            email = args.get("email", "")
            return {"orders": [o for o in self.orders.values() if o["customer_email"] == email]}
        if name == "helpdesk_customer_returns":
            return {"count": self.returns_90d.get(args.get("email", ""), 0)}

        if name == "payments_refund":
            out = {"ok": True, "refund_id": f"REF-{len(self.refunds) + 1}"}
            self.refunds.append(args)
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "payments_credit":
            out = {"ok": True, "credit_id": f"CRD-{len(self.credits) + 1}"}
            self.credits.append(args)
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "payments_replacement":
            out = {"ok": True, "out_of_stock": False, "replacement_id": f"REP-{len(self.replacements) + 1}"}
            self.replacements.append(args)
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "payments_label":
            out = {"ok": True, "label_id": "LBL-1"}
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "teamchat_request_approval":
            aid = f"APP-{len(self.approvals) + 1}"
            out = {"approval_id": aid}
            self.approvals.append({**args, "approval_id": aid})
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "helpdesk_reply":
            out = {"ok": True}
            self.replies.append(args)
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "helpdesk_note":
            out = {"ok": True}
            self.notes.append(args)
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        if name == "helpdesk_set_status":
            out = {"ok": True}
            self.statuses[args["ticket_id"]] = args["status"]
            if idem:
                self.seen_idempotency_keys[idem] = out
            return out
        return {"ok": True}
