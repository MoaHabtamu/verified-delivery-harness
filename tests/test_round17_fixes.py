"""Fixes after round 17: approvals under load, the delivery deadline, cut-off model calls, and figures nobody stated."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from delivery_harness import deployer as deployer_module
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig, StageRoute
from delivery_harness.deployer import BlueGreenDeployer
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import LLMResponse, MeteredLLMClient
from delivery_harness.models import ConversationTurn, DeliverRequest, DeliverResponse, GateReport, ServiceToolSpec, SubmitOrderRequest
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from tests.mock_pantry import PantryWorld
from tests.test_llm_pipeline import InvoiceWorldServer, StubOpenAIServer
from tests.test_round11_fixes import _order
from tests.test_round15_fixes import NOW, _build


async def test_two_payments_at_once_cannot_share_an_approval(tmp_path, monkeypatch):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)
    world._tool_amount_in_cents = {"payments_refund": True, "payments_request_approval": True}
    world._initialized, world._tool_fields = True, {"payments_refund": {"amount"}}
    paid: list[str] = []
    lose_answer = False

    async def rpc(method, params):
        await asyncio.sleep(0.05)
        paid.append(params["arguments"]["idempotency_key"])
        if lose_answer:
            raise httpx.ReadTimeout("no answer")
        return {"structuredContent": {"ok": True}}

    async def ready():
        return None

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)

    def pay(key: str):
        return world.call_tool("payments_refund", {"amount": 20000}, idempotency_key=key, approved_override=True)

    for named in ({"amount": 20000}, {}):  # an approval that named no amount covers one payment, too
        paid.clear()
        n = str(named)
        store.note_approval({"approval_id": f"a{n}", "decision": "approved", **named})
        results = await asyncio.gather(pay(f"A{n}"), pay(f"B{n}"), return_exceptions=True)
        assert len(paid) == 1 and [type(r) for r in results].count(runtime_lib.ApprovalGuardError) == 1

    # The service may have paid although its answer was lost, so only the same payment may try again.
    store.note_approval({"approval_id": "lost", "decision": "approved", "amount": 20000})
    lose_answer = True
    with pytest.raises(httpx.ReadTimeout):
        await pay("C")
    lose_answer = False
    with pytest.raises(runtime_lib.ApprovalGuardError):
        await pay("D")
    await pay("C")


async def test_a_slow_help_desk_does_not_hold_up_the_answer(tmp_path, monkeypatch):
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "http://w")
    monkeypatch.setenv("WORLD_APP_TOKEN", "t")
    told: list[str] = []

    async def slow(self, name, *_a, **_k):
        await asyncio.sleep(1.5)
        told.append(name)

    async def ready(self):
        return None

    monkeypatch.setattr(runtime_lib.ProductWorldClient, "call_tool", slow)
    monkeypatch.setattr(runtime_lib.ProductWorldClient, "ensure_initialized", ready)

    async def handler(*_a):
        raise ValueError("bad date")

    app = runtime_lib.create_product_app(version="v1", handler=handler)
    body = {"request_id": "r1", "kind": "ticket.created", "virtual_now": NOW, "payload": {"ticket_id": "T1"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as client:
        started = time.monotonic()
        answer = await client.post("/deliver", json=body, headers={"X-Deliver-Budget-S": "5"})
        took = time.monotonic() - started
    assert answer.json()["status"] == "deferred" and took < 2.6 and len(told) < 2, (answer.text, took)
    await asyncio.sleep(1.5)
    assert told == ["helpdesk_note", "helpdesk_set_status"]  # finished after the answer


async def test_a_model_call_cut_off_by_the_deadline_is_charged(tmp_path, monkeypatch):
    async def never(_request):
        await asyncio.sleep(30)

    real = httpx.AsyncClient
    monkeypatch.setattr(runtime_lib.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(never)))
    llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path))
    for name, value in {"APP_LLM_PROVIDER": "openai", "APP_LLM_MODEL": "gpt-4o-mini", "APP_OPENAI_BASE_URL": "http://gateway/v1",
                        "APP_OPENAI_API_KEY": "k", "APP_BUDGET_USD": "1", "APP_BUDGET_DB": str(llm.budget_db_path)}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(runtime_lib.BoundedExtractor().extract_json("schema", "it was late"), timeout=0.5)
    _, spent, reserved = llm._budget_ledger.snapshot()
    assert spent > 0 and reserved == 0


async def test_a_figure_nobody_stated_makes_the_rule_a_default(tmp_path):
    def rule(rid, text):
        return {"id": rid, "title": "Credit", "description": text, "source": "rosa v1:Q1", "reason": "asked", "is_default": False}

    class LLM:
        async def complete(self, **_kw):
            rules = [rule("R1", "a missing item gets $6"), rule("R2", "a missing item gets $6 and a late box $10"),
                     rule("R3", "a missing item gets $6, above $60 needs approval"),
                     rule("R4", "a missing item gets $6 plus a 20% bonus"), rule("R5", "regulars get $6 and a 10% bonus, or half, or a full 100% back")]
            return LLMResponse(text=json.dumps({"summary": "s", "delivery_kinds": ["ticket.created"], "rules": rules, "decisions": []}),
                               provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    order = SubmitOrderRequest.model_validate({
        "order_id": "o1", "run_id": "r", "kind": "new_product", "client_name": "C", "request_text": "Answer tickets.", "virtual_now": NOW,
        "world": {"mcp_url": "http://127.0.0.1:1", "factory_token": "f", "app_token": "a"}})
    turns = [ConversationTurn(turn_id=f"v1:Q{i}", persona_id="rosa", persona_name="Rosa", question="?", answer=text)
             for i, text in enumerate(["A missing item gets a $6 credit.", "Refunds above $60 need approval.", "Regulars get a ten percent bonus."], start=1)]
    mold = await DiscoveryStage(cfg, LLM(), None)._synthesize_mold_llm(
        route=cfg.routes["discover"], order=order, product_id="p", version="v1", view_data={}, resources_text={}, sample_outputs={},
        service_tools=[], turns=turns, previous_mold=None, conv_rel="c.json")
    assert [r.is_default for r in mold.rules] == [False, True, False, True, False]
    assert "nobody stated $10" in mold.rules[1].reason and "nobody stated 20%" in mold.rules[3].reason


async def test_a_build_kept_for_its_failing_unit_test_is_tried_on_the_practice_copy(tmp_path, monkeypatch):
    real, tried, feedback = orchestrator_module.BuilderStage.implement, [], []

    async def implement(self, **kw):
        feedback.append(kw.get("sanitized_gate_feedback"))
        if len(feedback) > 1:
            raise RuntimeError("no better build")
        sha = await real(self, **kw)
        self.last_verify_errors = ["Builder unit tests failed:\ntest_x"]
        return sha

    async def check(*_a, **kw):
        tried.append(kw["commit_sha"])
        return "1 refused", ["The practice service refused ledger_pay_invoice"]

    monkeypatch.setattr(orchestrator_module, "run_practice_check", check)
    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    _, tracker, world = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live" and len(tried) == 1, tracker.note
    assert feedback[1] == ["Builder unit tests failed:\ntest_x", "The practice service refused ledger_pay_invoice"]
    assert "test_x" in str(world.build_complete) and "refused ledger_pay_invoice" in str(world.build_complete)


async def test_held_work_is_freed_a_few_at_a_time_and_counted_once(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.05)
    orch = orchestrator_module.HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    running, most = 0, 0

    async def deliver(req, budget_s=None):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.05)
        running -= 1
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v2", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    change = asyncio.Event()
    tracker = orchestrator_module.OrderTracker(order=_order("change", product_id="p1"), product_id="p1", version="v2", state="building")
    tracker.task = asyncio.create_task(change.wait())
    orch._orders["o-change"] = tracker
    reqs = [DeliverRequest(product_id="p1", request_id=f"T-{i}", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={})
            for i in range(10)]
    await asyncio.gather(*(orch.deliver(r) for r in reqs))
    change.set()
    await asyncio.gather(*orch._held.values())
    assert most == 4
    assert "**Total deliveries served:** 10 (10 of them held first" in orch.ledger.write_results_md().read_text()
    await orch.shutdown()


async def test_a_model_that_cannot_write_as_much_is_asked_for_less(tmp_path, monkeypatch):
    asked: list[int] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content)["max_tokens"])
        if asked[-1] > 8192:
            return httpx.Response(400, json={"error": {"message": f"max_tokens: {asked[-1]} > 8192, the maximum for this model"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.openai_api_key = "k"
    out = await MeteredLLMClient(cfg).complete(route=StageRoute("builtin-coder", "openai", "gpt-4o"), system="s", user="u", max_tokens=16000)
    assert out.text == "ok" and asked == [16000, 8192]


async def test_policy_pages_are_read_with_the_field_the_service_names(tmp_path):
    class World:
        async def list_resources(self):
            return []

        async def call_tool(self, name, args=None):
            if name == "policy_list":
                return {"pages": [{"slug": "refunds", "title": "Refunds"}]}
            return {"text": "Refunds above $60 need approval."} if args == {"slug": "refunds"} else {}

    tools = [ServiceToolSpec(name="policy_list", description="", input_schema={}),
             ServiceToolSpec(name="policy_read", description="", input_schema={"required": ["slug"], "properties": {"slug": {}}})]
    pages, _ = await DiscoveryStage(HarnessConfig.from_env(base_dir=tmp_path), None, None)._probe_practice_context(World(), tools)
    assert "above $60" in pages["policy:refunds"]


PAY = '''
from runtime_lib import create_product_app

async def handle(req, world, store, extractor):
    store.put_pending("limit", {"usd": world.approval_limit_usd})
    if req.kind == "ticket.created":
        await world.call_tool("helpdesk_reply", {"ticket_id": req.payload["ticket_id"], "text": "hello"}, idempotency_key="r-" + req.request_id)
        return "handled", "replied"
    return "handled", f"limit {world.approval_limit_usd}"

app = create_product_app(version="v1", handler=handle)
'''


async def test_a_live_app_that_dies_is_started_again_and_keeps_its_work_and_limit(tmp_path):
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos = RepoManager(cfg)
    repo = repos.ensure_product_repo("bb", "Bramble Box")
    (repo / "runtime_lib.py").write_text(Path(runtime_lib.__file__).read_text())
    (repo / "app.py").write_text(PAY)
    sha = repos.commit_all(repo, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="bb", version="v1")
    deployer = BlueGreenDeployer(cfg, repos)

    async def send(rid: str, kind: str = "ticket.created"):
        req = DeliverRequest(request_id=rid, product_id="bb", kind=kind, virtual_now=NOW, payload={"ticket_id": "T-1"})
        return (await deployer.deliver(req))[0]

    def crash():
        deployer._active["bb"].process.kill()
        deployer._active["bb"].process.wait()

    world.add_ticket("T-1", "BB-1", "Hello?")
    try:
        await deployer.activate_candidate(
            await deployer.start_candidate(
                product_id="bb", version="v1", commit_sha=sha, product_repo_dir=repo, world_mcp_url=world.mcp_url,
                world_app_token=world.app_token, approval_limit_usd=150.0,
            )
        )
        assert (await send("a")).status == "handled"
        assert await deployer.lower_approval_limit("bb", 50.0) and not await deployer.lower_approval_limit("bb", 90.0)
        assert "50" in (await send("b", "schedule.x")).summary
        crash()
        deployer._delivery_cache.clear()  # the app itself must know what it has done
        answers = await asyncio.gather(send("a"), send("c"), send("d", "schedule.x"))
        assert [a.status for a in answers] == ["handled"] * 3 and "50" in answers[2].summary
        assert len(world.done("helpdesk_reply")) == 2 and deployer._active["bb"].restarts == 1  # one restart, and "a" replied once
        deployer._active["bb"].restarts = deployer_module.MAX_RESTARTS
        crash()
        with pytest.raises(httpx.HTTPError):
            await send("e")
    finally:
        await deployer.shutdown_all()
        world.stop()


async def test_a_failed_change_still_lowers_the_live_approval_limit(tmp_path, monkeypatch):
    llm, world = StubOpenAIServer().start(), InvoiceWorldServer().start()
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", llm.base_url)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "stub")
    for name in ("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    discover, build = orchestrator_module.DiscoveryStage.run, orchestrator_module.BuilderStage.implement

    async def run(self, **kw):
        mold, turns, path = await discover(self, **kw)
        if kw["order"].kind == "change":
            mold.approval_limit_usd = 50.0
        return mold, turns, path

    async def implement(self, **kw):
        if kw["order"].kind == "change":
            raise RuntimeError("no model answered")
        return await build(self, **kw)

    monkeypatch.setattr(orchestrator_module.DiscoveryStage, "run", run)
    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    base = {"run_id": "r1", "client_name": "Northstar AP", "request_text": "Pay invoices.", "virtual_now": NOW,
            "world": {"mcp_url": world.mcp_url, "factory_token": "f", "app_token": "a"}}
    try:
        orch.submit_order(SubmitOrderRequest.model_validate({**base, "order_id": "o1", "kind": "new_product"}))
        await orch._orders["o1"].task
        pid = orch._orders["o1"].product_id
        live = orch.deployer._active[pid]
        assert live.start_args["approval_limit_usd"] == 500.0
        orch.submit_order(SubmitOrderRequest.model_validate({**base, "order_id": "o2", "kind": "change", "product_id": pid}))
        await orch._orders["o2"].task
        tracker = orch._orders["o2"]
        assert tracker.state == "failed" and "now needs approval above $50" in tracker.note, tracker.note
        assert orch.deployer._active[pid] is live and live.start_args["approval_limit_usd"] == 50.0
    finally:
        await orch.shutdown()
        llm.stop()
        world.stop()


def test_a_gate_report_finishing_late_does_not_replace_the_released_builds(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    gate = ReleaseGate(cfg, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), RepoManager(cfg))

    def report(sha: str, attempt: int) -> GateReport:
        gate._attempt_path = cfg.gate_reports_dir / f"p-v1-{attempt}.json"
        return GateReport(product_id="p", version="v1", run_id="r", order_id="o", commit_sha=sha, attempt=attempt, passed=attempt == 1,
                          checks_repo_path="", total_checks=1, passed_checks=1, failed_checks=0)

    first = report("good", 1)
    gate.save_report(first)
    gate.save_latest(first)
    gate.save_report(report("late", 2))
    assert json.loads((cfg.gate_reports_dir / "p-v1.json").read_text())["commit_sha"] == "good"
    assert json.loads((cfg.gate_reports_dir / "p-v1-2.json").read_text())["commit_sha"] == "late"


def test_a_commit_waits_for_a_git_command_that_was_cut_off(tmp_path):
    repos = RepoManager(HarnessConfig.from_env(base_dir=tmp_path))
    repo = repos.ensure_product_repo("p", "P")
    before, lock = repos.head_sha(repo), repo / ".git" / "index.lock"
    (repo / "x.txt").write_text("x")
    lock.write_text("")
    timer = threading.Timer(0.5, lock.unlink)
    timer.start()
    sha = repos.commit_all(repo, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="p", version="v1")
    timer.join()
    assert sha != before and "x.txt" in repos._git(repo, "show", "--stat", sha).stdout


@pytest.mark.parametrize("names,want", [([], "with_person"), (["open", "with_person"], "with_person"),
                                        (["open", "human_review", "closed"], "human_review"), (["open", "closed"], "with_person")])
def test_the_hand_off_uses_the_help_desks_own_status(names, want):
    assert runtime_lib.person_status(names) == want
