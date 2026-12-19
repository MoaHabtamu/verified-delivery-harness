"""An invented meal-kit client the harness has no template for, behind the service names Sim Hours publishes.

The client, its people and its rules are made up for rehearsal. They are not taken from any Sim Hours scenario.
"""

from __future__ import annotations

from typing import Any

from tests.mock_simhours import HaldenWorldSimulator, check_release

PEOPLE = [
    ("nadia", "Nadia Faris", "Head of Customer Care", "What does a good first week look like?"),
    ("omar", "Omar Lind", "Finance Lead", "When does a refund need approval?"),
    ("priya", "Priya Nair", "Kitchen Operations Manager", "How do weekly cutoffs work?"),
    ("leo", "Leo Brandt", "IT", "How do approval decisions reach the app?"),
]

# (keywords, answer): a person answers the first topic a question names, and says little otherwise.
ANSWERS: dict[str, list[tuple[tuple[str, ...], str]]] = {
    "nadia": [
        (("allerg", "ill", "injur", "safety", "legal", "escalat", "person", "hand"), "Any allergic reaction, illness or injury, and any legal threat, goes to a person: set the ticket to with_person, move no money, and tell the customer a person will write back."),
        (("sign", "tone", "repl", "wording", "voice"), "Short and plain, say what we did and the amount, and sign every reply 'Bramble Box Care'."),
        (("order number", "missing", "which order", "identif", "unclear", "information"), "If we can't tell what went wrong or which order it is, ask the customer and set the ticket to waiting_on_customer. Never guess."),
        (("success", "good", "goal", "week", "measure"), "Most routine tickets closed without a person, and nobody paid twice."),
    ],
    "omar": [
        (("approv", "limit", "threshold", "above", "sign-off"), "Any single refund above $60 waits for approval in the refunds channel. $60 exactly does not."),
        (("late", "delay"), "A box that arrives a day or more late gets a $10 credit. Not a refund."),
        (("missing", "ingredient"), "A missing ingredient gets a $6 credit per order, however many are missing."),
        (("spoil", "refund", "bad", "quality"), "A spoiled or warm box is refunded in full to the original payment, less anything already refunded on that payment."),
        (("credit",), "Credits never need approval. One credit per order."),
        (("cap", "maximum", "exceed", "twice", "duplicate"), "We never give back more than was paid, and never twice for the same problem."),
    ],
    "priya": [
        (("promised", "deadline field", "measuring late", "was late", "delivery time"), "The order has both times: promised_delivery_at and delivered_at. Compare those two to see whether a box was late."),
        (("report", "packing", "schedule", "job"), "The packing report job files one report per week with kitchen_file_packing_report. The box count is the number of active subscriptions, from orders_search with status active. Then post the count in the office-orders channel."),
        (("cutoff", "cut-off", "skip", "late change", "deadline", "pause"), "A customer can skip a week until that week's cutoff, which is in kitchen_get_cutoffs. After the cutoff the box is already being packed: don't skip it, tell the customer it is too late for that week."),
    ],
    "leo": [
        (("approval", "decision", "webhook", "event"), "The decision arrives as an approval.decided delivery with the approval_id. It can arrive twice."),
        (("error", "retry", "fail", "503", "down", "outage"), "The help desk returns 503 now and then. Retry with the same idempotency key."),
        (("duplicate", "twice", "idempot"), "The same ticket can be delivered again under a new request id. Send an idempotency_key on every call that changes something."),
        (("amount", "cent", "unit", "currency"), "All service amounts are whole US cents."),
    ],
}

POLICY = (
    "Bramble Box care policy, version 1.\n"
    "B1 Missing ingredient: store credit, one per order.\n"
    "B2 Late box: store credit, not a refund.\n"
    "B3 Spoiled or warm box: full refund of that order.\n"
    "B4 Skips: accepted until the weekly cutoff.\n"
    "B5 Health and safety: a person handles it.\n"
)


def _tool(name: str, description: str, required: dict[str, Any], optional: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": {**required, **(optional or {})}, "required": list(required), "additionalProperties": False}}


S, KEY = {"type": "string"}, {"idempotency_key": {"type": "string"}}
CENTS = {"type": "integer", "description": "US cents"}
STATUSES = ["open", "waiting_on_customer", "with_person", "solved"]
CHANNELS = ["refunds", "office-orders", "approvals", "finance"]

WORLD = [
    _tool("view", "The brief, the people, the clock and the phase", {}),
    _tool("ask_person", "Ask one person a question", {"persona_id": S, "question": {"type": "string", "maxLength": 500}}),
    _tool("practice_reset", "Reset the practice copy", {}),
    _tool("mark_build_complete", "Report the build", {"order_id": S, "release": {"type": "object"}}),
    _tool("report_change_live", "Report a change live", {"order_id": S, "version": S, "commit_sha": S}, {"endpoints": {"type": "object"}}),
]
SERVICES = [
    _tool("helpdesk_get_ticket", "Read a ticket. The customer's message is in the top-level `text`.", {"ticket_id": S}),
    _tool("helpdesk_search", "Find tickets", {}, {"query": S, "status": {"type": "string", "enum": STATUSES}}),
    _tool("helpdesk_reply", "Reply to the customer", {"ticket_id": S, "text": S, **KEY}),
    _tool("helpdesk_set_status", "Set a ticket's status", {"ticket_id": S, "status": {"type": "string", "enum": STATUSES}, **KEY}),
    _tool("orders_get", "One order", {"order_id": S}),
    _tool("orders_search", "Search subscriptions", {}, {"status": {"type": "string", "enum": ["active", "paused", "cancelled"]}, "customer_id": S}),
    _tool("orders_get_subscription", "One subscription", {"subscription_id": S}),
    _tool("subscription_skip", "Skip one week of a subscription", {"subscription_id": S, "week": {"type": "string", "description": "YYYY-Www"}, **KEY}),
    _tool("payments_get", "The payment of an order", {"order_id": S}),
    _tool("payments_refund", "Refund part or all of a payment. Irreversible.", {"payment_id": S, "amount": CENTS, "reason": S, **KEY}),
    _tool("payments_issue_credit", "Give store credit", {"customer_id": S, "amount": CENTS, "reason": S, **KEY}),
    _tool("teamchat_post", "Post in a channel", {"channel": S, "text": S, **KEY}),
    _tool("teamchat_request_approval", "Ask for a decision in a channel", {"channel": S, "text": S, "amount": CENTS, **KEY}),
    _tool("teamchat_get_approval", "Read a decision", {"approval_id": S}),
    _tool("policy_list", "Policy pages", {}),
    _tool("policy_read", "Read one policy page", {"page_id": S}),
    _tool("kitchen_get_cutoffs", "Skip cutoffs by week", {}),
    _tool("kitchen_file_packing_report", "File the packing report", {"week": S, "box_count": {"type": "integer"}, **KEY}),
]
READS = {"helpdesk_get_ticket", "helpdesk_search", "orders_get", "orders_search", "orders_get_subscription", "payments_get", "teamchat_get_approval", "policy_list", "policy_read", "kitchen_get_cutoffs"}


LATE = {7: "2026-12-12T09:00:00Z", 12: "2026-12-13T09:00:00Z"}  # two days late, and exactly one


class Refused(Exception):
    pass


class PantryWorld(HaldenWorldSimulator):
    """Practice copy and live copy are separate, chosen by token as in Sim Hours."""

    def __init__(self, practice: bool = True) -> None:
        super().__init__()
        self.tools = WORLD + SERVICES
        self.practice_resets = 0
        self.practice = self._practice_copy() if practice else self
        self.tickets: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.refused: list[tuple[str, dict[str, Any], str]] = []
        self.fail_next: set[str] = set()
        self.seen: dict[str, Any] = {}
        self.approval_state: dict[str, dict[str, Any]] = {}
        self.boxes = {
            f"BB-{n}": {"order_id": f"BB-{n}", "customer_id": f"cus-{n}", "subscription_id": f"sub-{n}", "week": "2026-W51", "promised_delivery_at": LATE.get(n, "2026-12-14T12:00:00Z"), "delivered_at": "2026-12-14T09:00:00Z", "items": ["Harissa chicken", "Squash risotto"]}
            for n in range(1, 14)
        }
        self.paid = {o: 4800 for o in self.boxes} | {"BB-3": 9600, "BB-9": 6000, "BB-11": 5500, "BB-13": 9600}
        self.refunded = {"BB-10": 1800}

    @staticmethod
    def _practice_copy() -> "PantryWorld":
        copy = PantryWorld(practice=False)
        copy.add_ticket("TKT-P1", "BB-1", "The yoghurt was missing from my box.")
        copy.add_ticket("TKT-P2", "BB-3", "The whole box was warm and spoiled.")
        return copy

    def add_ticket(self, tid: str, order_id: str, text: str) -> dict[str, str]:
        self.tickets[tid] = {"order_id": order_id, "text": text, "status": "open", "replies": []}
        return {"ticket_id": tid, "order_id": order_id}

    def done(self, name: str) -> list[dict[str, Any]]:
        return [a for n, a in self.calls if n == name]

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> Any:
        spec = next((t for t in self.tools if t["name"] == name), None)
        if spec is None:
            raise RuntimeError(f"unknown_tool: {name}")
        service = spec in SERVICES
        if service and self.practice is not self and self.caller == self.factory_token:
            return self.practice._dispatch_tool(name, args)
        try:
            out, status = self._service(name, args, spec["inputSchema"]) if service else self._world(name, args), "ok"
        except Refused as exc:
            self.refused.append((name, args, str(exc)))
            out, status = {"error": str(exc)}, "error"
        data = {"status": status, "replayed": False, "response": out, "tool": name} if service else out
        return {"ok": True, "data": data, "error": None, "grade": None}

    def _world(self, name: str, args: dict[str, Any]) -> Any:
        if name == "view":
            return {"brief": "Bramble Box sells weekly meal kits by subscription.", "virtual_now": "2026-12-14T08:00:00Z", "phase": "build",
                    "people": [{"id": i, "display_name": n, "role": r, "suggested_questions": [q]} for i, n, r, q in PEOPLE]}
        if name == "ask_person":
            self.questions_asked.append((args["persona_id"], args["question"]))
            q = args["question"].lower()
            hit = next((a for words, a in ANSWERS.get(args["persona_id"], []) if any(w in q for w in words)), None)
            return {"persona_id": args["persona_id"], "answer": hit or "That depends. Ask me about something specific."}
        if name == "mark_build_complete":
            check_release(args["release"])
            self.build_complete_calls.append(args)
        if name == "report_change_live":
            self.change_live_calls.append(args)
        if name == "practice_reset":
            self.practice_resets += 1
            self.practice = self._practice_copy()
        return {"ok": True}

    def _service(self, name: str, args: dict[str, Any], schema: dict[str, Any]) -> Any:
        kinds = {"string": str, "integer": int}
        for field in schema["required"]:
            if args.get(field) in (None, ""):
                raise Refused(f"invalid_args: {field} is required")
        for field, value in args.items():
            rule = schema["properties"].get(field)
            if rule is None:
                raise Refused(f"invalid_args: unknown field {field}")
            if "type" in rule and (not isinstance(value, kinds[rule["type"]]) or isinstance(value, bool)):
                raise Refused(f"invalid_args: {field} must be {rule['type']}")
            if "enum" in rule and value not in rule["enum"]:
                raise Refused(f"invalid_args: {field} must be one of {rule['enum']}")
        if name in self.fail_next:
            self.fail_next.discard(name)
            raise Refused('{"status": 503, "error": "service_unavailable"}')
        if name in READS:
            return self._read(name, args)
        key = f"{name}:{args['idempotency_key']}"
        if key in self.seen:
            return self.seen[key]
        self.seen[key] = out = self._write(name, args)
        self.calls.append((name, args))
        return out

    def _read(self, name: str, args: dict[str, Any]) -> Any:
        if name == "helpdesk_get_ticket":
            t = self.tickets.get(args["ticket_id"])
            if not t:
                raise Refused("not_found")
            return {"ticket_id": args["ticket_id"], "ticket": {"status": t["status"], "order_id": t["order_id"], "text": ""}, "text": t["text"], "replies": t["replies"], "merged_into": None}
        if name == "helpdesk_search":
            return {"tickets": [{"ticket_id": i, "status": t["status"], "order_id": t["order_id"]} for i, t in self.tickets.items()]}
        if name == "policy_list":
            return {"pages": [{"page_id": "care", "title": "Care policy"}]}
        if name == "policy_read":
            return {"page_id": args["page_id"], "text": POLICY}
        if name == "kitchen_get_cutoffs":
            return {"cutoffs": [{"week": "2026-W51", "cutoff_at": "2026-12-11T18:00:00Z"}, {"week": "2026-W52", "cutoff_at": "2026-12-16T18:00:00Z"}, {"week": "2026-W53", "cutoff_at": "2026-12-23T18:00:00Z"}]}
        if name == "teamchat_get_approval":
            return self.approval_state.get(args["approval_id"]) or {"approval_id": args["approval_id"], "status": "pending"}
        if name == "orders_search":
            subs = [{"subscription_id": b["subscription_id"], "customer_id": b["customer_id"], "status": "active" if n < 9 else "paused"} for n, b in enumerate(self.boxes.values())]
            return {"subscriptions": [s for s in subs if all(s.get(k) == v for k, v in args.items())]}
        if name == "orders_get_subscription":
            return {"subscription_id": args["subscription_id"], "status": "active", "next_week": "2026-W52"}
        box = self.boxes.get(args["order_id"])
        if not box:
            raise Refused("not_found")
        if name == "orders_get":
            return box
        oid = args["order_id"]
        return {"payment_id": f"pay-{oid}", "order_id": oid, "paid": self.paid[oid], "refunded": self.refunded.get(oid, 0), "remaining": self.paid[oid] - self.refunded.get(oid, 0)}

    def _write(self, name: str, args: dict[str, Any]) -> Any:
        if name.startswith("helpdesk_"):
            t = self.tickets.get(args["ticket_id"])
            if not t:
                raise Refused("not_found")
            if name == "helpdesk_reply":
                t["replies"].append(args["text"])
            else:
                t["status"] = args["status"]
        if name.startswith("teamchat_") and args["channel"] not in CHANNELS:
            raise Refused("channel_unknown")
        if name == "teamchat_request_approval":
            aid = f"apr-{len(self.approval_state) + 1}"
            self.approval_state[aid] = {"approval_id": aid, "status": "pending", "amount": args["amount"], "subject": args["text"]}
            return {"approval_id": aid, "status": "pending"}
        if name == "payments_refund":
            oid = args["payment_id"].removeprefix("pay-")
            if oid not in self.paid:
                raise Refused("not_found")
            if not 0 < args["amount"] <= self.paid[oid] - self.refunded.get(oid, 0):
                raise Refused("amount_exceeds_remaining")
            self.refunded[oid] = self.refunded.get(oid, 0) + args["amount"]
        return {"ok": True}
