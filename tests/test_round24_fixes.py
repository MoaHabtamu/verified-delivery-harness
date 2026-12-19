"""Fixes after round 24: the Halden template's checks see every branch that pays money, a ticket keeps the approval
limit it came in under, an almost spent deadline still gets an answer, and a refusal before the release is a first answer."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import httpx
import pytest

from delivery_harness.builder import TEMPLATE_SERVICES_PATH, BuilderStage
from delivery_harness.examiner import HOLDOUT_HARNESS_PY, MOCK_DIALECT_PATH, ExaminerStage, services_listing
from delivery_harness.config import HarnessConfig
from delivery_harness.mock_dialect import REAL_TOOL_FIELDS
from delivery_harness.models import DeliverRequest, DeliverResponse, MoldRule, ProductMold, ServiceToolSpec
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.product_template import runtime_lib
from tests.test_round13_fixes import _order
from tests.test_round23_fixes import HOLIDAY, _stage

DEFECT, CREDITS = "test_r3_defect_refund_when_replacement_declined", "test_r10_credits_above_the_limit_wait"
IN_FULL = "item_refund = cap_amount(working_defect, price_paid, already_refunded)"
GIFT = 'rules.extend(["R8", "R5"])\n            needs_app = capped_item > cfg["approval_limit"]'
LATE = 'needs_app = credit_amt > cfg["approval_limit"]'
PLANTED = {
    "nothing": (None, None, None),
    "defect-refund-halved": (IN_FULL, IN_FULL.replace("working_defect,", 'money(working_defect / 2),'), DEFECT),
    "shipping-refund-dropped": ("shipping_refund=shipping_fee,", 'shipping_refund=Decimal("0.00"),', DEFECT),
    "shipping-left-out-of-the-limit": ('needs_app = total_outflow > cfg["approval_limit"]', 'needs_app = item_refund > cfg["approval_limit"]', DEFECT),
    "gift-credit-never-approved": (GIFT, GIFT.replace('capped_item > cfg["approval_limit"]', "False"), CREDITS),
    "late-credit-never-approved": (LATE, "needs_app = False", CREDITS),
    "late-credit-compared-before-its-bonus": (LATE, LATE.replace("credit_amt", "capped_item"), CREDITS),
}


def _mold(version, real):
    changed = version == "v2"
    rules = [MoldRule(id="R10", title="Approval", description="Any single refund or credit above the limit waits for approval.", moves_money=True)]
    services = [ServiceToolSpec(name=n, input_schema={"type": "object", "properties": {a: {} for a in args}}) for n, args in REAL_TOOL_FIELDS.items()] if real else []
    return ProductMold(product_id="halden-x", services=services, version=version, client_name="Halden Trail", order_id="o", run_id="r", summary="Returns", rules=rules,
                       change_notes=[HOLIDAY] if changed else [], approval_limit_usd=150.0 if changed else 250.0)


@pytest.mark.parametrize("version,real", [("v1", False), ("v2", False), ("v2", True)])
@pytest.mark.parametrize("planted", PLANTED)
def test_the_halden_checks_see_a_wrong_payment_in_every_branch(tmp_path, version, real, planted):
    right, wrong, catches = PLANTED[planted]
    if version == "v1" and "bonus" in planted:
        pytest.skip("v1 has no bonus")
    mold = _mold(version, real)
    code, coverage, money = _stage(tmp_path, ExaminerStage)._generate_deterministic_holdouts(mold)
    assert {DEFECT, CREDITS} <= set(coverage["R10"]) and {DEFECT, CREDITS} <= set(money)
    app, checks = tmp_path / "app", tmp_path / "chk"
    app.mkdir()
    checks.mkdir()
    for name, text in _stage(tmp_path, BuilderStage)._generate_deterministic_product(mold).items():
        (app / name).write_text(text)
    (app / "runtime_lib.py").write_text(open(runtime_lib.__file__).read())
    (app / "services.py").write_text(TEMPLATE_SERVICES_PATH.read_text())
    if right:
        rules = (app / "rules.py").read_text()
        assert rules.count(right) == 1
        (app / "rules.py").write_text(rules.replace(right, wrong))
    (checks / "test_holdout.py").write_text(code)
    (checks / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY)
    (checks / "mock_dialect.py").write_text(MOCK_DIALECT_PATH.read_text())
    (checks / "services.json").write_text(services_listing(mold))
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_holdout.py"], cwd=checks, capture_output=True, text=True,
                          env={"PATH": os.environ["PATH"], "PYTHONPATH": str(checks), "PRODUCT_APP_DIR": str(app)}, timeout=90)
    failed = {line.split("::")[1].split(" ")[0] for line in done.stdout.splitlines() if line.startswith("FAILED")}
    assert "passed" in done.stdout and failed == ({catches} if catches else set()), done.stdout[-2500:]


NOW = "2026-12-14T10:00:00Z"


@pytest.mark.parametrize("first,now,amount,free", [(150.0, 250.0, 180, False), (150.0, 250.0, 150, True), (250.0, 150.0, 180, True), (250.0, 250.0, 250, True)])
def test_a_ticket_keeps_the_approval_limit_it_came_in_under(tmp_path, first, now, amount, free):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    ticket = runtime_lib.DeliverPayload(request_id="r1", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": "T-1"})
    runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=first).begin_request(ticket)
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=now)

    def pays_freely() -> bool:
        try:
            return world._check_approval_guard("payments_refund", {"amount": amount}, approved_override=False) is None
        except runtime_lib.ApprovalGuardError:
            return False

    world.begin_request(ticket.model_copy(update={"request_id": "r2"}))
    assert pays_freely() is free
    world.begin_request(ticket.model_copy(update={"request_id": "r3", "payload": {"ticket_id": "T-2"}}))
    assert pays_freely() is (amount <= now)  # a new ticket has the new limit


async def test_the_app_answers_before_an_almost_spent_deadline(tmp_path, monkeypatch):
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "http://w")
    monkeypatch.setenv("WORLD_APP_TOKEN", "t")

    async def ready(self):
        return None

    async def handler(*_a):
        await asyncio.sleep(30)

    monkeypatch.setattr(runtime_lib.ProductWorldClient, "ensure_initialized", ready)
    app = runtime_lib.create_product_app(version="v1", handler=handler)
    body = {"request_id": "r1", "kind": "ticket.created", "virtual_now": NOW, "payload": {"ticket_id": "T1"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as client:
        answer = await asyncio.wait_for(client.post("/deliver", json=body, headers={"X-Deliver-Budget-S": "1.0"}), timeout=1.0)
    assert answer.json()["status"] == "deferred"


@pytest.mark.parametrize("built", [True, False])
async def test_a_refusal_before_the_release_is_the_first_answer(tmp_path, monkeypatch, built):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.require_https_world = True  # a synthetic world, as in the contract check: accepted, never built
    orch = HarnessOrchestrator(cfg)
    product_id = orch.submit_order(_order("run-1")).product_id
    if built:
        orch._orders["order-1"].task = asyncio.create_task(asyncio.sleep(0))
    req = DeliverRequest(product_id=product_id, request_id="r1", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": "T1"})
    first = await orch.deliver(req)
    assert first.status == "rejected"

    async def live(req, budget_s=None):
        seen = orch.deployer.first_answer(req.product_id, req.request_id)
        return seen or DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="ok"), seen is not None, {}

    monkeypatch.setattr(orch.deployer, "deliver", live)
    assert await orch.deliver(req) == first
    assert (await orch.deliver(req.model_copy(update={"request_id": "r2"}))).status == "handled"
    rows = [json.loads(line) for path in cfg.deliveries_dir.glob("*.jsonl") for line in path.read_text().splitlines()]
    assert [r["status"] for r in rows if r["request_id"] == "r1" and not r["cached_replay"]] == (["rejected"] if built else [])
    await orch.shutdown()
