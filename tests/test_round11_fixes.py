"""Round 11 blind-review fixes: held tickets, synthetic worlds, approval polling, relay webhook errors,
sandbox start-up, policy citations, the holdout tool list and the run-record push."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest

from delivery_harness import cli
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import _suggested_questions
from delivery_harness.examiner import HOLDOUT_HARNESS_PY, services_listing
from delivery_harness.models import DeliverRequest, DeliverResponse, ProductMold, ServiceToolSpec, SubmitOrderRequest
from delivery_harness.orchestrator import (
    HELD_FOLLOW_UP,
    HarnessOrchestrator,
    OrderTracker,
    _approval_decision,
    _requested_approvals,
    _synthetic_world,
)
from delivery_harness.relay import RelayItem, RelayRunner
from delivery_harness.repo_manager import RepoManager

NOW = "2026-12-14T10:00:00Z"


def _order(kind: str = "new_product", **extra) -> SubmitOrderRequest:
    return SubmitOrderRequest.model_validate(
        {
            "order_id": f"o-{kind}", "run_id": "run-1", "kind": kind, "client_name": "C", "request_text": "t",
            "virtual_now": NOW, "world": {"mcp_url": "https://w.example.org/mcp", "factory_token": "f", "app_token": "a"},
            **extra,
        }
    )


@pytest.mark.parametrize(
    "url,synthetic",
    [
        ("check-mcp_url", True),  # what the contract check really sends
        ("", True),
        ("http://synthetic.invalid/mcp", True),
        ("https://world.example.com/mcp", True),
        ("http://10.0.0.7:8080/mcp", False),  # a sandbox world on plain http is built
        ("http://world:9000/api/mcp", False),
        ("https://simhours.10academy.org/api/mcp", False),
    ],
)
def test_only_a_malformed_or_reserved_world_address_is_synthetic(url, synthetic):
    assert _synthetic_world(url) is synthetic


async def test_a_held_ticket_keeps_its_first_answer_and_is_logged(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.2)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    orch._product_runs["p1"] = "run-1"
    reached: list[tuple[str, float | None]] = []

    async def deliver(req, budget_s=None):
        reached.append((req.request_id, budget_s))
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v2", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    change = asyncio.Event()

    async def build():
        await change.wait()

    tracker = OrderTracker(order=_order("change", product_id="p1"), product_id="p1", version="v2", state="building")
    tracker.task = asyncio.create_task(build())
    orch._orders["o-change"] = tracker
    req = DeliverRequest(product_id="p1", request_id="T-9", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={})

    first = await orch.deliver(req)
    assert first.status == "deferred" and reached == []
    assert "served_by_version" not in first.model_dump(exclude_none=True)  # no version processed it
    again = await asyncio.wait_for(orch.deliver(req), timeout=1.0)  # no second hold
    assert again == first

    change.set()
    await asyncio.sleep(0.4)
    assert [rid for rid, _ in reached] == ["T-9" + HELD_FOLLOW_UP]  # processed once, under its own id
    after = await orch.deliver(req)
    assert after == first  # Sim Hours' request_id still gets the first answer
    rows = [json.loads(line) for f in cfg.deliveries_dir.glob("*.jsonl") for line in f.read_text().splitlines()]
    assert {r["request_id"]: r["status"] for r in rows} == {"T-9": "deferred", "T-9" + HELD_FOLLOW_UP: "handled"}
    assert next(r for r in rows if r["request_id"] == "T-9")["served_by_version"] == "harness-hold"
    assert [r["cached_replay"] for r in rows if r["request_id"] == "T-9"] == [False, True, True]  # both repeats are logged as repeats
    await orch.shutdown()


async def test_two_copies_of_a_ticket_held_at_once_are_both_logged(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.2)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    orch._product_runs["p1"] = "run-1"
    reached: list[str] = []

    async def deliver(req, budget_s=None):
        reached.append(req.request_id)
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v2", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    change = asyncio.Event()
    tracker = OrderTracker(order=_order("change", product_id="p1"), product_id="p1", version="v2", state="building")
    tracker.task = asyncio.create_task(change.wait())
    orch._orders["o-change"] = tracker
    req = DeliverRequest(product_id="p1", request_id="T-9", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={})

    first, second = await asyncio.gather(orch.deliver(req), orch.deliver(req))
    assert first == second and first.status == "deferred"
    change.set()
    await asyncio.gather(*orch._held.values())
    assert reached == ["T-9" + HELD_FOLLOW_UP]  # handled once
    rows = [json.loads(line) for f in cfg.deliveries_dir.glob("*.jsonl") for line in f.read_text().splitlines()]
    assert [r["cached_replay"] for r in rows if r["request_id"] == "T-9"] == [False, True]
    await orch.shutdown()


async def test_time_spent_holding_comes_out_of_the_delivery_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.3)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    orch._product_runs["p1"] = "run-1"
    budgets: list[float | None] = []

    async def deliver(req, budget_s=None):
        budgets.append(budget_s)
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v2", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    tracker = OrderTracker(order=_order("change", product_id="p1"), product_id="p1", version="v2", state="building")
    tracker.task = asyncio.create_task(asyncio.sleep(0.15))  # the change goes live within the hold
    orch._orders["o-change"] = tracker
    req = DeliverRequest(product_id="p1", request_id="T-1", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={})
    resp = await orch.deliver(req)
    assert resp.status == "handled"
    assert budgets and budgets[0] is not None and budgets[0] <= cfg.delivery_timeout_seconds - 0.1
    await orch.shutdown()


def test_approval_ids_are_read_from_the_apps_world_calls(tmp_path):
    trace = tmp_path / "app_calls-p1.jsonl"
    raw = {"structuredContent": {"ok": True, "data": {"status": "ok", "response": {"approval_id": "ap_7"}, "tool": "teamchat_request_approval"}}}
    lines = [
        {"tool": "helpdesk_get_ticket", "args": {}, "result": json.dumps({"approval_id": "not-this"})},
        {"tool": "teamchat_request_approval", "args": {}, "result": json.dumps(raw)},
        {"tool": "teamchat_request_approval", "args": {}, "result": json.dumps({"content": [{"type": "text", "text": json.dumps({"approval_id": "ap_8"})}]})},
    ]
    trace.write_text("".join(json.dumps(x) + "\n" for x in lines) + '{"tool": "teamchat_request_appr')  # partial last line
    pending: dict = {}
    offset = _requested_approvals(trace, 0, pending)
    assert set(pending) == {"ap_7", "ap_8"}
    assert offset < trace.stat().st_size  # the partial line is read next time
    assert _requested_approvals(tmp_path / "missing.jsonl", 5, pending) == 5


@pytest.mark.parametrize(
    "found,want",
    [
        ({"status": "pending"}, None),
        ({"decision": "approved"}, "approved"),
        ({"status": "denied"}, "rejected"),
        ({"approved": False, "status": "decided"}, "rejected"),
        ({"approved": True, "status": "pending"}, None),
        ("approved", None),
    ],
)
def test_approval_decisions_are_read_conservatively(found, want):
    assert _approval_decision(found) == want


async def test_a_polled_decision_goes_in_like_a_webhook_once(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    orch._product_runs["p1"] = "run-1"
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps({"tool": "teamchat_request_approval", "args": {}, "result": json.dumps({"approval_id": "ap_1"})}) + "\n")
    answers = iter([{"approval_id": "ap_1", "status": "pending"}] + [{"approval_id": "ap_1", "decision": "approved", "amount": 41200}] * 50)
    reached: list[DeliverRequest] = []

    class World:
        async def call_tool(self, name, args, retries=None):
            assert name == "teamchat_get_approval" and args == {"approval_id": "ap_1"}
            return next(answers)

    async def deliver(req, budget_s=None):  # the live version; the real receive_event path leads here
        reached.append(req)
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="ok"), False, {}

    orch.deployer.deliver = deliver
    task = asyncio.create_task(orch._poll_approvals("p1", World(), trace, every_s=0.02))
    await asyncio.sleep(0.4)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert len(reached) == 1
    req = reached[0]
    assert req.kind == "approval.decided" and req.request_id == "event:approval.decided:ap_1"  # same key as a webhook
    assert req.payload["decision"] == "approved" and req.payload["approved"] is True
    # A real webhook for the same approval afterwards changes nothing.
    status, _ = await orch.receive_event(
        product_id="p1", webhook_id="wh-late", event={"type": "approval.decided", "data": {"approval_id": "ap_1", "decision": "approved"}}
    )
    assert status == 200
    await asyncio.sleep(0.05)
    assert {r.request_id for r in reached} == {"event:approval.decided:ap_1"}
    await orch.shutdown()


def test_the_live_app_records_world_calls_beside_its_own_state(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    assert orch.deployer.trace_path("p1") == cfg.state_dir / "app_calls-p1.jsonl"
    orch.deployer._trace_paths["p1"] = tmp_path / "live" / "app_calls-p1.jsonl"
    assert orch.deployer.trace_path("p1") == tmp_path / "live" / "app_calls-p1.jsonl"


async def test_a_relay_webhook_that_was_not_processed_is_answered_as_an_error(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)

    async def receive(*, product_id, webhook_id, event):
        return 503, {"ok": False, "error": "event_not_processed"}

    orch.receive_event = receive
    raw = {"message_id": "wh:1", "run_id": "run-1", "kind": "webhook", "type": "approval.decided", "webhook_id": "evt-1",
           "body": {"type": "approval.decided", "data": {"approval_id": "a1", "decision": "approved"}}}
    result = await RelayRunner(cfg, orch, client=object())._handle(RelayItem("wh:1", "webhook", raw))
    await orch.shutdown()
    assert "error" in result and "503" in result["error"]["message"]


def test_sandbox_without_a_signing_secret_accepts_unsigned_calls(tmp_path, monkeypatch, caplog):
    for name in ("SIMHOURS_SIGNING_SECRET", "SIMHOURS_REGISTRATION_SECRET", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "k")
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", "http://models.local/v1")
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cli._startup_warnings(cfg, serving_http=True)
    assert cfg.allow_unsigned_dev is True

    for name in ("SIMHOURS_MODEL_API_KEY", "SIMHOURS_MODEL_OPENAI_BASE_URL", "SIMHOURS_WORKDIR"):
        monkeypatch.delenv(name, raising=False)
    local = HarnessConfig.from_env(base_dir=tmp_path)
    with caplog.at_level("WARNING"):
        cli._startup_warnings(local, serving_http=True)
    assert local.allow_unsigned_dev is False  # off the sandbox, a missing secret is not quietly waived
    assert "NO MODEL KEY" in caplog.text and "NO SIGNING SECRET" in caplog.text


def test_suggested_questions_are_found_in_a_nested_view():
    view = {"data": {"scenario": {"people": [{"persona_id": "rosa", "suggested_questions": ["What is the limit?"]}]}}}
    assert _suggested_questions(view) == {"rosa": ["What is the limit?"]}


def test_the_holdout_world_lists_the_services_tools(tmp_path):
    mold = ProductMold(
        product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s",
        services=[ServiceToolSpec(name="payments_refund", input_schema={"properties": {"amount": {"type": "integer"}}})],
    )
    (tmp_path / "services.json").write_text(services_listing(mold))
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY)
    out = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.'); import holdout_harness, json; print(json.dumps(holdout_harness._listed_tools()))"],
        cwd=tmp_path, capture_output=True, text=True, check=True,
    )
    tools = json.loads(out.stdout)
    assert tools == [{"name": "payments_refund", "description": "", "inputSchema": {"properties": {"amount": {"type": "integer"}}}}]


def test_run_records_are_pushed_to_the_git_remote(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "work")
    cfg.git_remote = str(remote)
    for d in (cfg.ledger_dir, cfg.deliveries_dir):
        d.mkdir(parents=True, exist_ok=True)
    (cfg.deliveries_dir / "run-1.jsonl").write_text('{"request_id": "T-1"}\n')
    (cfg.base_dir / "RESULTS.md").write_text("# Results\n")
    repos = RepoManager(cfg)
    assert repos.push_evidence() == "harness-evidence"
    (cfg.deliveries_dir / "run-1.jsonl").write_text('{"request_id": "T-1"}\n{"request_id": "T-2"}\n')
    repos.push_evidence()  # a later snapshot replaces the branch
    shown = subprocess.run(["git", "--git-dir", str(remote), "show", "harness-evidence:deliveries/run-1.jsonl"],
                           capture_output=True, text=True, check=True).stdout
    assert "T-2" in shown
    files = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", "harness-evidence"],
                           capture_output=True, text=True, check=True).stdout.split()
    assert "RESULTS.md" in files
    cfg.git_remote = ""
    assert repos.push_evidence() == ""


async def test_the_tools_own_schema_decides_cents_over_the_app_setting(monkeypatch, tmp_path):
    from delivery_harness.product_template.runtime_lib import ApprovalGuardError, ProductWorldClient, StateStore

    monkeypatch.setenv("APP_AMOUNTS_IN_CENTS", "1")
    client = ProductWorldClient("http://127.0.0.1:1/mcp", "t", StateStore(tmp_path / "s.sqlite"), approval_limit_usd=100.0)
    client._tool_amount_in_cents["payments_refund"] = False  # the world listed it with a dollar amount
    with pytest.raises(ApprovalGuardError):
        client._check_approval_guard("payments_refund", {"order_id": "O1", "amount": 400.0}, approved_override=False)
    client._check_approval_guard("payments_issue_credit", {"order_id": "O1", "amount": 9000}, approved_override=False)  # unlisted: cents
    await client.aclose()


def test_an_unsigned_call_keeps_its_webhook_id_for_replay():
    from delivery_harness.security import verify_simhours_request

    res = verify_simhours_request(headers={"Webhook-Id": "msg_1"}, secret="", raw_body=b"{}", allow_unsigned_dev=True)
    assert res.ok and res.message_id == "msg_1"


def test_a_gateway_prefixed_model_is_priced_as_the_model():
    from delivery_harness.llm import estimate_cost

    assert estimate_cost("openai/gpt-4o-mini", 1_000_000, 0) == estimate_cost("gpt-4o-mini", 1_000_000, 0)


async def test_a_delivery_does_not_wait_out_a_slow_change_over(tmp_path, monkeypatch):
    from delivery_harness import deployer as deployer_module

    monkeypatch.setattr(deployer_module, "CUTOVER_WAIT_S", 0.1)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = HarnessOrchestrator(cfg)
    dep = orch.deployer
    lock = dep._lock_for("p1")
    await lock.acquire()  # a change-over is telling the world
    try:
        req = DeliverRequest(product_id="p1", request_id="R1", kind="ticket.created", virtual_now=NOW, payload={})
        with pytest.raises(deployer_module.NoLiveVersionError):  # it went on without the lock, to the (absent) live version
            await asyncio.wait_for(dep.deliver(req), timeout=1.0)
    finally:
        lock.release()
    await orch.shutdown()


def test_a_schema_that_says_nothing_about_units_leaves_the_app_setting():
    from delivery_harness.product_template.runtime_lib import _amounts_are_cents

    assert _amounts_are_cents({}, {"amount": {}}) is None
    assert _amounts_are_cents({}, {"order_id": {"type": "string"}}) is None
    assert _amounts_are_cents({}, {"amount": {"type": "integer"}}) is True
    assert _amounts_are_cents({}, {"amount": {"type": "number"}}) is False
    assert _amounts_are_cents({}, {"amount": {"type": "number", "description": "Amount in cents"}}) is True
