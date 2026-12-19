"""Fixes after round 27: a request repeated while a change is ordered, the time a delivery waited, one key given to two actions,
and what a refused search, a refused tag, an unread tool list and a broken build lose."""

from __future__ import annotations

import asyncio
import json
import subprocess

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.models import DeliverRequest, ProductMold, ServiceToolSpec
from delivery_harness.orchestrator import HarnessOrchestrator, OrderTracker
from delivery_harness.practice_check import search_practice
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldToolError
from tests.test_round11_fixes import _order
from tests.test_round15_fixes import _build

REQ = DeliverRequest(product_id="p1", request_id="T-9", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={})


class _Live:
    """A live version that takes its time to answer."""

    pending_world_token, pending_extra_env, in_flight, internal_secret = "", {}, 0, "s"
    process = type("P", (), {"poll": staticmethod(lambda: None)})

    def __init__(self, version: str) -> None:
        self.version, self.base_url = version, f"http://{version}"


def _harness(tmp_path, takes_s: float):
    orch, reached = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path)), []
    orch._product_runs["p1"] = "run-1"

    async def answer(request):
        reached.append((request.url.host, json.loads(request.content)["request_id"]))
        await asyncio.sleep(takes_s)
        return httpx.Response(200, json={"status": "handled", "served_by_version": request.url.host, "summary": "ok", "usage": {}})

    orch.deployer._http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    orch.deployer._active["p1"] = _Live("v1")
    return orch, reached


def _change(orch, change: asyncio.Event) -> None:
    tracker = OrderTracker(order=_order("change", product_id="p1"), product_id="p1", version="v2", state="building")
    tracker.task = asyncio.create_task(change.wait())
    orch._orders["o-change"] = tracker


async def test_a_repeat_of_a_request_the_old_version_is_working_on_waits_for_its_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "HOLD_SECONDS", 0.1)
    orch, reached = _harness(tmp_path, 0.8)
    original = asyncio.create_task(orch.deliver(REQ))
    await asyncio.sleep(0.1)
    change = asyncio.Event()
    _change(orch, change)
    repeat = await orch.deliver(REQ)
    assert repeat == await original and repeat.status == "handled"
    orch.deployer._active["p1"] = _Live("v2")
    change.set()
    await asyncio.sleep(0.4)
    assert reached == [("v1", "T-9")]  # v2 never gets it
    orch.deployer._active.clear()
    await orch.shutdown()


async def test_the_time_recorded_includes_the_wait_for_a_change(tmp_path):
    orch, reached = _harness(tmp_path, 0.0)
    change = asyncio.Event()
    _change(orch, change)
    waiting = asyncio.create_task(orch.deliver(REQ))
    await asyncio.sleep(0.6)
    orch.deployer._active["p1"] = _Live("v2")
    change.set()
    assert (await waiting).served_by_version == "v2" and reached == [("v2", "T-9")]
    row, = orch.ledger.load_deliveries("run-1")
    assert row.latency_ms >= 600
    orch.deployer._active.clear()
    await orch.shutdown()


def _world(tmp_path, monkeypatch, sent):
    """A client on the database in `tmp_path`, as a new process would open it."""
    world = runtime_lib.ProductWorldClient("http://w", "t", runtime_lib.StateStore(tmp_path / "s.sqlite"), approval_limit_usd=150.0)

    async def rpc(_method, params):
        await asyncio.sleep(0.01)
        sent.append((params["name"], params["arguments"]["idempotency_key"]))
        return {"structuredContent": {"did": params["name"]}}

    async def ready():
        return None

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)
    return world


@pytest.mark.parametrize("together", [False, True])
async def test_two_actions_given_one_key_both_happen_and_only_once(tmp_path, monkeypatch, together):
    sent = []
    tools = ["helpdesk_reply", "helpdesk_set_status", "teamchat_request_approval", "payments_refund"]
    for _ in range(2):  # the second time after a restart
        world = _world(tmp_path, monkeypatch, sent)
        calls = [world.call_tool(t, {"amount": 10.0} if t.startswith("pay") else {}, idempotency_key="T1") for t in tools]
        answers = await asyncio.gather(*calls) if together else [await c for c in calls]
        assert [a["did"] for a in answers] == tools
    assert sorted(t for t, _ in sent) == sorted(tools) and len({k for _, k in sent}) == 4
    assert sent[0] == ("helpdesk_reply", "T1")  # the first keeps the key as it was given


async def test_one_key_never_pays_in_two_ways(tmp_path, monkeypatch):
    sent = []
    world = _world(tmp_path, monkeypatch, sent)
    await world.call_tool("payments_refund", {"amount": 10.0}, idempotency_key="T1")
    with pytest.raises(RuntimeError, match="already used to pay with payments_refund"):
        await world.call_tool("payments_issue_credit", {"amount": 10.0}, idempotency_key="T1")
    assert [t for t, _ in sent] == ["payments_refund"]


@pytest.mark.parametrize("unreachable", [False, True])
async def test_a_search_goes_on_after_a_refused_word_but_not_after_an_outage(unreachable):
    asked = []

    class World:
        async def call_tool(self, name, args):
            asked.append(args)
            if unreachable:
                raise WorldToolError("tools/call", "connection refused")
            if args.get("query") != "box":
                raise WorldToolError(name, "query is required")
            return {"tickets": [{"ticket_id": "T1"}]}

    search = search_practice(World(), "helpdesk_search", {"properties": {"query": {}}})
    if unreachable:
        with pytest.raises(WorldToolError):
            await search
        assert asked == [{}]
    else:
        assert (await search)["tickets"] and asked == [{}, {"query": "order"}, {"query": "box"}]


@pytest.mark.parametrize("amount,cents", [({"type": "integer"}, True), ({"type": "number"}, False), ({"type": "integer", "description": "US dollars"}, False), ({}, True)])
async def test_the_app_is_told_cents_only_if_no_payment_tool_takes_dollars(tmp_path, amount, cents):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    tools = [ServiceToolSpec(name="helpdesk_reply", description="", input_schema={"properties": {"text": {}}}),
             ServiceToolSpec(name="payments_refund", description="", input_schema={"properties": {"amount": amount}})]
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", services=tools)
    llm = type("L", (), {"runtime_env_vars": staticmethod(lambda _route: {})})
    assert ("APP_AMOUNTS_IN_CENTS" in orch._app_env(llm, mold)) is cents
    await orch.shutdown()


async def test_a_payment_in_dollars_waits_for_approval_though_the_tool_list_failed_at_first(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_AMOUNTS_IN_CENTS", "1")
    world, lists, paid = runtime_lib.ProductWorldClient("http://w", "t", runtime_lib.StateStore(tmp_path / "s.sqlite"), approval_limit_usd=60.0), [], []

    async def rpc(method, params=None, notify=False):
        if method == "tools/list":
            lists.append(1)
            if len(lists) == 1:
                raise RuntimeError("502")
            return {"tools": [{"name": "payments_refund", "inputSchema": {"properties": {"amount": {"type": "number"}}}}]}
        if method == "tools/call":
            paid.append(params)
        return {"structuredContent": {"ok": True}}

    monkeypatch.setattr(world, "_rpc", rpc)
    await world.ensure_initialized()
    with pytest.raises(runtime_lib.ApprovalGuardError):
        await world.call_tool("payments_refund", {"amount": 120.0}, idempotency_key="k")
    assert paid == []
    await world.call_tool("payments_refund", {"amount": 20.0}, idempotency_key="k2")
    assert len(paid) == 1


def test_a_remote_that_refuses_tags_still_has_the_release(tmp_path, monkeypatch):
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "h")
    remote = tmp_path / "r.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    hook = remote / "hooks" / "update"
    hook.write_text('#!/bin/sh\ncase "$1" in refs/tags/*) exit 1;; esac\n')
    hook.chmod(0o755)
    cfg.git_remote = f"file://{remote}"
    repos = RepoManager(cfg)
    repo = repos.ensure_product_repo("p", "C")
    repos._git(repo, "commit", "--allow-empty", "-m", "a release")
    sha = repos.head_sha(repo)
    assert repos.push_to_remote(repo, "p", "v1", sha) == cfg.git_remote
    assert sha in subprocess.run(["git", "ls-remote", str(remote)], capture_output=True, text=True, check=True).stdout


async def test_a_build_that_does_not_start_keeps_what_the_checks_found(tmp_path, monkeypatch):
    real_build, real_gate, told = orchestrator_module.BuilderStage.implement, orchestrator_module.ReleaseGate.evaluate, []

    async def implement(self, **kw):
        told.append(kw.get("sanitized_gate_feedback"))
        sha = await real_build(self, **kw)
        self.last_verify_errors = ["Import app:app failed: no such name"] if len(told) == 2 else []
        return sha

    def evaluate(self, **kw):
        report = real_gate(self, **{**kw, "max_mutants": 0})
        report.passed, report.failure_summary = len(told) > 2, ["R7 failed"]
        return report

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    monkeypatch.setattr(orchestrator_module.ReleaseGate, "evaluate", evaluate)
    await _build(tmp_path, monkeypatch, max_build_retries=3)
    assert told[2] == ["R7 failed", "Import app:app failed: no such name"]
