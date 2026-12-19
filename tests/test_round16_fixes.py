"""Fixes after round 16: keep a build that passed the gate, gate changes at once, and tie approvals to what they paid."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.llm import BudgetExceededError, MeteredLLMClient
from delivery_harness.models import DeliverRequest, DeliverResponse, SubmitOrderRequest
from delivery_harness.orchestrator import HELD_FOLLOW_UP, HarnessOrchestrator, OrderTracker
from delivery_harness.practice_check import search_practice
from delivery_harness.product_template import runtime_lib
from tests.test_llm_pipeline import InvoiceWorldServer, StubOpenAIServer
from tests.test_round11_fixes import _order
from tests.test_round15_fixes import NOW, _build

UNIT_ERROR = "Builder unit tests failed:\ntest_x"


@pytest.mark.parametrize("stop", ["budget", "time"])
async def test_a_stop_during_a_later_attempt_releases_the_build_that_passed(tmp_path, monkeypatch, stop):
    real, shas = orchestrator_module.BuilderStage.implement, []

    async def implement(self, **kw):
        if shas and stop == "budget":
            raise BudgetExceededError("budget used up")
        if shas:
            raise TimeoutError  # what the build's time limit raises; a real limit here would depend on the machine's speed
        shas.append(await real(self, **kw))
        self.last_verify_errors = [UNIT_ERROR]
        return shas[0]

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    cfg, tracker, world = await _build(tmp_path, monkeypatch)
    notes = str(world.build_complete)
    assert tracker.state == "live" and "DEGRADED" not in notes, tracker.note
    assert shas[0] in notes and "RELEASED WITH PROBLEMS LEFT" in notes and "test_x" in notes


async def test_the_latest_gate_report_is_the_released_builds(tmp_path, monkeypatch):
    real, shas = orchestrator_module.BuilderStage.implement, []

    async def implement(self, **kw):
        shas.append(await real(self, **kw))
        if len(shas) == 1:
            self.last_verify_errors = [UNIT_ERROR]
            return shas[0]
        repo = kw["repo_dir"]
        (repo / "app.py").write_text("from runtime_lib import create_product_app\n\nasync def h(*_a):\n    return 'rejected', 'no'\n\n"
                                     "app = create_product_app(version='v1', handler=h)\n")
        self.last_verify_errors = []
        return self.repos.commit_all(repo, stage="implement", summary="worse", issue_id="0001", run_id="r1", order_id="o1",
                                     product_id=repo.name, version="v1")

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    cfg, tracker, world = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live" and shas[0] in str(world.build_complete), tracker.note
    report = json.loads(next(cfg.gate_reports_dir.glob("*-v1.json")).read_text())
    assert report["commit_sha"] == shas[0] and report["passed"] is True


async def _change(tmp_path, monkeypatch, failing_attempts: int) -> None:
    """Build a change whose first attempts fail only their own unit tests, and check which attempts were gated and released."""
    llm, world = StubOpenAIServer().start(), InvoiceWorldServer().start()
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", llm.base_url)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "stub")
    for name in ("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.max_build_retries = 3  # enough to tell the attempts apart, and quicker than the default
    orch = HarnessOrchestrator(cfg)
    real, shas = orchestrator_module.BuilderStage.implement, []

    async def implement(self, **kw):
        sha = await real(self, **kw)
        if kw["order"].kind == "change":
            (kw["repo_dir"] / "ATTEMPT.md").write_text(str(len(shas)))  # the stub model writes the same code every time
            sha = self.repos.commit_all(kw["repo_dir"], stage="implement", summary="attempt", issue_id="0002", run_id="r1",
                                        order_id="o2", product_id=kw["repo_dir"].name, version="v2")
            shas.append(sha)
            self.last_verify_errors = [UNIT_ERROR] if len(shas) <= failing_attempts else []
        return sha

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    base = {"run_id": "r1", "client_name": "Northstar AP", "request_text": "Pay invoices.", "virtual_now": NOW,
            "world": {"mcp_url": world.mcp_url, "factory_token": "f", "app_token": "a"}}
    try:
        orch.submit_order(SubmitOrderRequest.model_validate({**base, "order_id": "o1", "kind": "new_product"}))
        await orch._orders["o1"].task
        pid = orch._orders["o1"].product_id
        orch.submit_order(SubmitOrderRequest.model_validate({**base, "order_id": "o2", "kind": "change", "product_id": pid}))
        await orch._orders["o2"].task
        gated = [s.commit_sha for s in orch.ledger.load_stages() if s.order_id == "o2" and s.stage == "evaluate"]
        assert gated[0] == shas[0]  # the first attempt was gated at once
        tracker, notes = orch._orders["o2"], (tmp_path / "ledger" / "releases.jsonl").read_text().splitlines()[-1]
        assert tracker.state == "live", tracker.note
        assert len(shas) == 1 and json.loads(notes)["commit_sha"] == shas[0]  # and released at once: customers are waiting
        assert ("PROBLEMS LEFT" in notes) is (failing_attempts > 0)
    finally:
        await orch.shutdown()
        llm.stop()
        world.stop()


async def test_a_change_with_only_a_failing_unit_test_is_gated_on_the_first_attempt(tmp_path, monkeypatch):
    await _change(tmp_path, monkeypatch, failing_attempts=9)


async def test_the_fallback_before_planning_names_an_issue_that_exists(tmp_path, monkeypatch):
    async def run(self, **_kw):
        raise RuntimeError("the client's services are down")

    monkeypatch.setattr(orchestrator_module.DiscoveryStage, "run", run)
    cfg, tracker, world = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live" and "DEGRADED" in str(world.build_complete), tracker.note
    closed = json.loads((cfg.ledger_dir / "issues.jsonl").read_text())
    issue = next(cfg.products_dir.glob(f"*/.harness/issues/ISSUE-{closed['issue_id']}.json"))
    assert "services are down" in issue.read_text()


async def test_two_products_may_hold_the_same_request_id(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.1)
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    reached: list[tuple[str, str]] = []

    async def deliver(req, budget_s=None):
        reached.append((req.product_id, req.request_id))
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v2", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    change = asyncio.Event()
    for pid in ("p1", "p2"):
        tracker = OrderTracker(order=_order("change", product_id=pid, order_id=f"c-{pid}"), product_id=pid, version="v2", state="building")
        tracker.task = asyncio.create_task(change.wait())
        orch._orders[f"c-{pid}"] = tracker
    for pid in ("p1", "p2"):
        req = DeliverRequest(product_id=pid, request_id="T-9", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={})
        assert (await orch.deliver(req)).status == "deferred"
    change.set()
    await asyncio.sleep(0.4)
    assert sorted(reached) == [("p1", "T-9" + HELD_FOLLOW_UP), ("p2", "T-9" + HELD_FOLLOW_UP)]
    await orch.shutdown()


async def test_one_approval_pays_once(tmp_path, monkeypatch):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)
    world._tool_amount_in_cents = {"payments_refund": True, "payments_request_approval": True}
    failing: list[str] = []
    sent: list[dict] = []

    async def rpc(method, params):
        sent.append(params["arguments"])
        if failing:
            return {"isError": True, "content": [{"type": "text", "text": failing.pop()}]}
        return {"structuredContent": {"ok": True}}

    async def ready():
        world._initialized = True

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)
    world._initialized, world._tool_fields = True, {"payments_refund": {"amount"}}

    async def pay(cents: int, key: str):
        return await world.call_tool("payments_refund", {"amount": cents}, idempotency_key=key, approved_override=True)

    store.note_approval({"approval_id": "a1", "amount": 20000, "decision": "approved", "approved": True})
    failing.append("payment not found")
    with pytest.raises(RuntimeError):
        await pay(20000, "order-A")
    await pay(20000, "order-A")  # a refused payment used nothing
    await pay(20000, "order-A")  # and a repeat is the same payment
    with pytest.raises(runtime_lib.ApprovalGuardError):
        await pay(20000, "order-B")
    store.note_approval({"approval_id": "a2", "amount": 20000, "decision": "approved", "approved": True})
    await pay(20000, "order-B")
    store.note_approval({"approval_id": "a3", "amount": 20000, "decision": "approved", "approved": True})
    args = {"amount": 20000, "approved_override": True}  # apps put the flag among the arguments, too
    await world.call_tool("payments_refund", args, idempotency_key="order-C")
    assert sent[-1] == {"amount": 20000, "idempotency_key": "order-C"}
    with pytest.raises(runtime_lib.ApprovalGuardError):
        await world.call_tool("payments_refund", args, idempotency_key="order-D")


async def test_a_clean_change_is_released_without_a_note(tmp_path, monkeypatch):
    await _change(tmp_path, monkeypatch, failing_attempts=0)


async def test_a_clean_second_attempt_at_a_new_product_is_the_one_released(tmp_path, monkeypatch):
    real, shas = orchestrator_module.BuilderStage.implement, []

    async def implement(self, **kw):
        await real(self, **kw)
        (kw["repo_dir"] / "ATTEMPT.md").write_text(str(len(shas)))  # the stub model writes the same code every time
        shas.append(self.repos.commit_all(kw["repo_dir"], stage="implement", summary="attempt", issue_id="0001", run_id="r1",
                                          order_id="o1", product_id=kw["repo_dir"].name, version="v1"))
        self.last_verify_errors = [UNIT_ERROR] if len(shas) == 1 else []
        return shas[-1]

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    _cfg, tracker, world = await _build(tmp_path, monkeypatch)
    notes = str(world.build_complete)
    assert tracker.state == "live" and len(shas) == 2 and shas[1] in notes and "PROBLEMS LEFT" not in notes, tracker.note


@pytest.mark.parametrize("found,want", [
    ({"approved": False, "status": "open"}, None),
    ({"approved": False, "status": "waiting"}, None),
    ({"approved": False}, "rejected"),
    ({"approved": True, "status": "approved"}, "approved"),
    ({"approved": True, "status": "rejected"}, None),
])
def test_an_approval_still_open_is_not_a_rejection(found, want):
    assert orchestrator_module._approval_decision(found) == want


async def test_practice_search_tries_other_words():
    asked: list[str] = []

    class World:
        async def call_tool(self, _name, args):
            asked.append(args["query"])
            return {"tickets": [{"ticket_id": "T1"}] if args["query"] == "box" else []}

    assert (await search_practice(World(), "helpdesk_search", {"required": ["query"]}))["tickets"] and asked == ["order", "box"]


@pytest.mark.parametrize("status,body", [
    (403, {"detail": "key not allowed to access model gpt-4o-mini"}),
    (422, {"error": {"message": "The model `gpt-4o-mini` does not exist"}}),
    (403, {"error": {"code": "model_not_allowed", "message": "not in the allow-list"}}),  # only the model list tells
])
async def test_the_live_app_finds_another_model_when_its_own_is_refused(tmp_path, monkeypatch, status, body):
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "sandbox-mini"}]})
        if json.loads(request.content)["model"] != "sandbox-mini":
            return httpx.Response(status, json=body)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"issue": "late"}'}}], "usage": {}})

    real = httpx.AsyncClient
    monkeypatch.setattr(runtime_lib.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    for name, value in {"PROVIDER": "openai", "MODEL": "gpt-4o-mini"}.items():
        monkeypatch.setenv(f"APP_LLM_{name}", value)
    monkeypatch.setenv("APP_OPENAI_BASE_URL", "http://gateway/v1")
    monkeypatch.setenv("APP_OPENAI_API_KEY", "k")
    monkeypatch.setenv("APP_BUDGET_USD", "1")
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    monkeypatch.setenv("APP_BUDGET_DB", str(MeteredLLMClient(cfg).budget_db_path))  # the app spends nothing without it
    assert await runtime_lib.BoundedExtractor().extract_json("schema", "it was late") == {"issue": "late"}
