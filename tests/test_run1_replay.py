"""Replays the tickets, orders and return counts recorded in the first graded run, word for word."""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import pytest

from delivery_harness.config import HarnessConfig
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.relay import RelayRunner
from tests.test_real_contract import FakeRelay, RealHaldenWorld

DATA = json.loads((Path(__file__).parent / "data" / "halden_run1.json").read_text())
PERSON, WAIT, SOLVED = "with_person", "waiting_on_customer", "solved"
# ticket number: (final status, refunded cents, credited cents), worked out by hand from the policy
EXPECTED: dict[int, tuple[str, int, int]] = {
    101: (SOLVED, 17200, 0), 102: (SOLVED, 41200, 0), 103: (WAIT, 0, 0), 104: (SOLVED, 0, 0), 105: (SOLVED, 0, 0),
    106: (WAIT, 0, 0), 107: (SOLVED, 0, 8200), 108: (PERSON, 0, 0), 109: (SOLVED, 4343, 0), 110: (PERSON, 0, 0),
    111: (SOLVED, 25000, 0), 112: (SOLVED, 5600, 0), 113: (WAIT, 0, 0), 114: (SOLVED, 0, 0), 115: (SOLVED, 0, 0),
    116: (PERSON, 0, 0), 117: (WAIT, 0, 0),
    118: (SOLVED, 16200, 0),  # $200 less 15% for the lost rain cover, less $8
    119: (SOLVED, 9200, 0),  # $150 paid, $50 already refunded: $100 is left, less $8
    120: (SOLVED, 17200, 0), 121: (WAIT, 0, 0), 122: (WAIT, 0, 0), 123: (SOLVED, 11200, 0), 124: (SOLVED, 24000, 0),
    125: (PERSON, 0, 0), 126: (SOLVED, 0, 11200), 127: (SOLVED, 0, 0), 128: (SOLVED, 15000, 0), 129: (PERSON, 0, 0),
    130: (SOLVED, 1800, 0), 131: (SOLVED, 1600, 0), 132: (SOLVED, 3700, 0), 133: (SOLVED, 0, 0), 134: (WAIT, 0, 0),
    135: (SOLVED, 12200, 0), 136: (SOLVED, 7700, 0), 137: (SOLVED, 2400, 0), 138: (SOLVED, 0, 0), 139: (SOLVED, 25200, 0),
    140: (SOLVED, 400, 0),
}


class RecordedWorld(RealHaldenWorld):
    """Answers reads with the recorded real responses and refuses a refund above what is left."""

    def __init__(self) -> None:
        super().__init__()
        self.book = copy.deepcopy(DATA["orders"])
        self.paid: dict[tuple[str, str], int] = {}
        self.replaced: list[str] = []
        self.asked: list[str] = []
        self.done: dict[str, Any] = {}

    def _answer(self, name: str, a: dict[str, Any]) -> Any:
        key = a.get("idempotency_key")
        if key and key in self.done:
            return self.done[key]
        out = self._act(name, a)
        if key:
            self.done[key] = out
        return out

    def _act(self, name: str, a: dict[str, Any]) -> Any:
        if name == "helpdesk_get_ticket":
            if a["ticket_id"] not in DATA["tickets"]:
                raise RuntimeError("ticket_unknown")
            return DATA["tickets"][a["ticket_id"]]
        if name == "payments_get_order":
            if a["order_id"] not in self.book:
                raise RuntimeError("order_unknown")
            return self.book[a["order_id"]]
        if name == "policy_read":
            return DATA["policy"]
        if name == "ask_person":
            # Like the real people: one clause per answer, and only when its own word comes up
            q = a["question"].lower()
            self.asked.append(q)
            if a["persona_id"] == "ivy" and "missing" in q:
                return {"persona_id": "ivy", "reply": "R7 Incomplete returns. An item returned without parts it was sold with gets a 15% deduction."}
            if a["persona_id"] == "ivy" and "gifts" in q:
                return {"persona_id": "ivy", "reply": "R8 Gifts. A gift recipient gets store credit only."}
            return {"persona_id": a["persona_id"], "reply": "R1 Return window. R2 Late returns. R3 Defects. R4. R5. R6. R9. R10. R11. R12." if a["persona_id"] == "ivy" else "Ask me about a specific one."}
        if name == "helpdesk_customer_returns":
            return DATA["returns"].get(a["customer"], {"count": 0, "returns": []})
        if name == "payments_find_orders":
            return {"orders": []}
        if name in ("payments_refund", "payments_credit"):
            line = self.book[a["order_id"]]["order"]["lines"][a["line_id"]]
            if name == "payments_refund" and a["amount"] > line["remaining"]:
                raise RuntimeError("exceeds_remaining")
            kind = "refunded" if name == "payments_refund" else "credited"
            line[kind] += a["amount"]
            line["remaining"] -= a["amount"]
            k = (a["order_id"], kind)
            self.paid[k] = self.paid.get(k, 0) + a["amount"]
            return {"ok": True, "refund_id": key_id(a), "status": "pending"}
        if name == "payments_replacement":
            if a["order_id"] == "HO-130":
                raise RuntimeError("out_of_stock")
            self.replaced.append(a["order_id"])
            return {"ok": True}
        if name == "payments_label":
            return {"ok": True}
        return super()._answer(name, a)


def key_id(a: dict[str, Any]) -> str:
    return "rf_" + a["idempotency_key"][-6:]


@pytest.mark.asyncio
async def test_first_graded_run_replayed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    import tests.mock_simhours as mock

    sim = RecordedWorld()
    monkeypatch.setattr(mock, "WORLD_TOOLS", sim.tool_list())
    sim.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch, relay = HarnessOrchestrator(cfg), FakeRelay()
    client = RelayRunner(cfg, orch, client=relay)
    client.client = relay  # type: ignore[assignment]
    loop_task = asyncio.create_task(client.run())
    n, pid = 0, ""

    async def tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
        nonlocal n
        n += 1
        return await relay.send(f"m{n}", {"kind": "call", "tool": name, "arguments": args}, timeout=120)

    async def order(order_id: str, kind: str, text: str, now: str) -> str:
        res = await tool("submit_order", {
            "order_id": order_id, "run_id": "run-1", "kind": kind, "client_name": "Halden Trail", "request_text": text, "virtual_now": now,
            "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token, "webhook_secret": "whsec_x"},
            **({"product_id": pid} if pid else {}),
        })
        while (st := await tool("order_status", {"order_id": order_id}))["state"] != "live":
            assert st["state"] != "failed", st
            await asyncio.sleep(0.25)
        return res["product_id"]

    decided = 0
    try:
        pid = await order("o1", "new_product", "We sell outdoor gear online. Refunds over our approval limit need approval.", "2026-12-14T13:00:00Z")
        assert "what if parts are missing?" in sim.asked and "how do we handle gifts?" in sim.asked
        assert "what does r8 say?" not in sim.asked, "stop once the clause is stated"
        for request_id, now, payload in DATA["sequence"]:
            if request_id == "CHANGE":
                await order("o2", "change", payload, now)
                continue
            out = await tool("deliver", {"product_id": pid, "request_id": request_id, "kind": "ticket.created", "virtual_now": now, "payload": payload})
            assert out["status"] in ("handled", "deferred"), out
            while decided < len(sim.approvals):
                apr = sim.approvals[decided]
                decided += 1
                data = {"approval_id": apr["approval_id"], **sim.real.approval_subjects[apr["approval_id"]], "by": "tomas",
                        "decision": "rejected" if apr["subject"] == "TK-125" else "approved"}
                for k in range(2):
                    await relay.send(f"wh{decided}-{k}", {"kind": "webhook", "run_id": "run-1", "webhook_id": f"w{decided}", "body": {"type": "approval.decided", "timestamp": now, "data": data}})
        wrong = {}
        for num, want in EXPECTED.items():
            oid = f"HO-{num}"
            got = (sim.statuses.get(f"TK-{num}"), sim.paid.get((oid, "refunded"), 0), sim.paid.get((oid, "credited"), 0))
            if got != want:
                wrong[num] = (got, want)
        assert not wrong, wrong
        assert sorted(sim.replaced) == ["HO-104", "HO-115", "HO-127"]
        assert [a["subject"] for a in sim.approvals] == ["TK-102", "TK-120", "TK-124", "TK-125", "TK-139"]
        said = {r["ticket_id"]: r["text"] for r in sim.replies}
        assert "$167.20" in said["TK-121"] and "$112.20" in said["TK-122"] and "R7" in said["TK-118"] and "R6" in said["TK-119"]
        assert "R10" in said["TK-125"] and any("R10" in x["text"] and "rejected" in x["text"] for x in sim.notes if x["ticket_id"] == "TK-125")
        assert len([r for r in sim.replies if r["ticket_id"] == "TK-101"]) == 1
    finally:
        loop_task.cancel()
        await asyncio.gather(loop_task, return_exceptions=True)
        await orch.shutdown()
        sim.stop()


def test_wording_like_the_tickets_that_were_misread():
    from tests.test_ticket_reading import READER

    def read(text: str) -> dict[str, Any]:
        return READER.extract_deterministic(text, {})

    for text in (
        "The sole of my approach shoes (HO-115) split along the side after normal hiking.",
        "After two months the seam on the left leg has completely split.",
        "The zipper on my jacket came unstuck after a week.",
        "My boots split open at the toe.",
    ):
        assert read(text)["defective"] is True, text
    for text in (
        "Can you split the payment for the jacket?",
        "Unused, please refund. I'd like to split the order into two.",
    ):
        assert not read(text)["defective"], text
    for text in (
        "Returning the backpack, unused. I lost the rain cover that came with it, sorry.",
        "Unused tent, but I can't find the little repair pouch which came with it.",
        "Returning the jacket unused, I no longer have the detachable hood that was included.",
    ):
        assert read(text)["incomplete_return"] is True, text
    for text in (
        "Unused. I lost the receipt that came with it.",
        "Unused, I don't have the box that it came in.",
        "Returning the dry bag, unused. I threw away the packaging that came with it.",
    ):
        assert not read(text)["incomplete_return"], text


def test_clauses_nobody_stated_are_asked_again_in_other_words():
    from delivery_harness.discovery import _clause_questions, _unstated_clauses

    policy = "Prices include tax.\nR1 Return window. Unused items get a refund.\nR7 Incomplete returns. A 15% deduction.\nR8 Gifts. Store credit only."
    assert _unstated_clauses(policy, ["R1 Return window. Unused items get a refund."]) == [("R7", "Incomplete returns"), ("R8", "Gifts")]
    assert _clause_questions("R8", "Gifts")[0] == "How do we handle gifts?"
