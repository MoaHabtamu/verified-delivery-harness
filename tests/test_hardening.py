"""Targeted hardening tests addressing SamCounscil Round 1 findings:
1. Non-blocking event loop: live `deliver` and `order_status` stay fast (<2s) while v2 builds & gates!
2. Commit-after-act approval recovery: transient failure during `approval.decided` does NOT lose the refund on retry!
3. Runtime approval-limit guard blocks unauthorized money calls above APP_APPROVAL_LIMIT_USD!
4. Non-Halden scheduled-job workflow (`schedule.daily_sweep` + `StateStore.list_pending`).
5. LLM pricing prefix accuracy (`gpt-4o-mini`), Anthropic `/v1` URL joining, sandbox provider isolation, and scrubbed subprocess env!
6. Exact commit-SHA traceability across `implement`, `evaluate`, `deploy` ledger entries and `RELEASES.md`!
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from delivery_harness.builder import minimal_subprocess_env
from delivery_harness.config import HarnessConfig, StageRoute
from delivery_harness.llm import (
    MeteredLLMClient,
    build_anthropic_messages_url,
    build_openai_chat_url,
    estimate_cost,
)
from delivery_harness.models import MoldRule, ProductMold
from delivery_harness.product_template.runtime_lib import (
    ApprovalGuardError,
    BoundedExtractor,
    ProductWorldClient,
    StateStore,
)
from delivery_harness.repo_manager import redact_git_url
from delivery_harness.security import sign_request
from delivery_harness.server import create_front_door_app
from tests.mock_simhours import HaldenWorldSimulator


def test_pricing_longest_prefix_and_url_joining():
    # gpt-4o-mini MUST match $0.15/1M, NOT gpt-4o $2.50/1M
    mini_cost = estimate_cost("gpt-4o-mini", 1_000_000, 0)
    assert mini_cost == pytest.approx(0.15)
    full_cost = estimate_cost("gpt-4o", 1_000_000, 0)
    assert full_cost == pytest.approx(2.50)

    # Anthropic URL ending in /v1 must NOT become /v1/v1/messages
    assert build_anthropic_messages_url("http://gateway.local/anthropic/v1") == "http://gateway.local/anthropic/v1/messages"
    assert build_anthropic_messages_url("http://gateway.local/anthropic") == "http://gateway.local/anthropic/v1/messages"
    assert build_openai_chat_url("http://gateway.local/openai/v1") == "http://gateway.local/openai/v1/chat/completions"


def test_sandbox_provider_never_leaks_to_public_url(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SIMHOURS_WORKDIR", str(tmp_path / "simwork"))
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.delenv("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "sim-key-only")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("SIMHOURS_BUDGET_USD", "5.0")

    cfg = HarnessConfig.from_env()
    # Evidence paths route under SIMHOURS_WORKDIR
    assert cfg.ledger_dir.is_relative_to(tmp_path / "simwork")
    assert cfg.tmp_dir.is_relative_to(tmp_path / "simwork")

    # Anthropic is NOT available because SIMHOURS_MODEL_ANTHROPIC_BASE_URL wasn't given
    llm = MeteredLLMClient(cfg, model_gateway={"budget_usd": 50.0})
    assert llm.is_available("openai") is True
    assert llm.is_available("anthropic") is False
    # Sandbox cap ($5) cannot be raised by gateway ($50)
    assert llm.budget_usd == pytest.approx(5.0)

    # Runtime env vars pick openai + fast openai model, never anthropic
    rt_env = llm.runtime_env_vars(StageRoute("x", "anthropic", "claude-3-5-haiku-latest"))
    assert rt_env["APP_LLM_PROVIDER"] == "openai"
    assert rt_env["APP_LLM_MODEL"] == cfg.default_openai_fast_model
    assert "APP_ANTHROPIC_API_KEY" not in rt_env


def test_minimal_env_strips_harness_secrets(monkeypatch):
    monkeypatch.setenv("SIMHOURS_REGISTRATION_SECRET", "top-secret-reg")
    monkeypatch.setenv("SIMHOURS_GIT_REMOTE", "https://secret-git/repo.git")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    env = minimal_subprocess_env({"PRODUCT_VERSION": "v1"})
    assert "SIMHOURS_REGISTRATION_SECRET" not in env
    assert "SIMHOURS_GIT_REMOTE" not in env
    assert "OPENAI_API_KEY" not in env
    assert env["PRODUCT_VERSION"] == "v1"


def test_mold_defensive_validators():
    rule = MoldRule(id="R1", title="Price rule", description="desc", category="pricing")
    assert rule.category == "other"
    mold = ProductMold(
        product_id="p1",
        version="v1",
        client_name="Acme",
        order_id="o1",
        run_id="r1",
        summary="s",
        approval_limit_usd="$250.00",  # type: ignore[arg-type]
    )
    assert mold.approval_limit_usd == pytest.approx(250.0)


@pytest.mark.asyncio
async def test_runtime_approval_guard_and_state_store_scheduled_listing(tmp_path: Path):
    store = StateStore(tmp_path / "state.sqlite")
    # Scheduled job pending enumeration
    store.put_pending("invoice:INV-1", {"amount": 50.0, "due": "2026-12-10"})
    store.put_pending("invoice:INV-2", {"amount": 90.0, "due": "2026-12-12"})
    store.put_pending("approval:APP-1", {"amount": 400.0})
    invoices = store.list_pending("invoice:")
    assert [k for k, _ in invoices] == ["invoice:INV-1", "invoice:INV-2"]

    # Commit-after-act event dedup
    assert store.is_event_done("evt-1") is False
    store.mark_event_done("evt-1")
    assert store.is_event_done("evt-1") is True

    # Runtime approval-limit safety guard
    world = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", store, approval_limit_usd=250.0)
    try:
        with pytest.raises(ApprovalGuardError):
            await world.call_tool("payments_refund", {"order_id": "O1", "amount": 300.0})
    finally:
        await world.aclose()


@pytest.mark.asyncio
async def test_nonblocking_changeover_and_approval_retry_after_failure(tmp_path: Path):
    """Proves:
    1. Live `deliver` and `order_status` respond quickly (<3s) WHILE v2 gate & mutations are running!
    2. If `payments_refund` fails during `approval.decided`, retrying the same `event_id` succeeds (not lost!).
    3. Every release commit in RELEASES.md matches `implement`, `evaluate`, and `deploy` entries in ledger/stages.jsonl!
    """
    sim = HaldenWorldSimulator().start()
    bare_remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True, capture_output=True)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.registration_secret = "hardening-secret"
    cfg.git_remote = str(bare_remote)
    cfg.openai_api_key = ""
    cfg.anthropic_api_key = ""
    cfg.model_api_key = ""

    app, orch = create_front_door_app(cfg)

    async def call_fd(client: httpx.AsyncClient, tool: str, args: dict) -> dict:
        raw = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        ).encode("utf-8")
        headers = {
            **sign_request(cfg.registration_secret, raw),
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        r = await client.post("/mcp", content=raw, headers=headers)
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert not res.get("isError"), res
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])

    try:
        async with app.app.router.lifespan_context(app.app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=60.0) as client:
                sub = await call_fd(client, "submit_order", {
                    "order_id": "ord-1",
                    "run_id": "run-hard-1",
                    "kind": "new_product",
                    "client_name": "Halden Trail",
                    "request_text": "Refund desk app.",
                    "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token},
                    "virtual_now": "2026-12-14T08:00:00Z",
                })
                pid = sub["product_id"]

                for _ in range(160):
                    st = await call_fd(client, "order_status", {"order_id": "ord-1"})
                    if st["state"] in ("live", "failed"):
                        break
                    await asyncio.sleep(0.25)
                assert st["state"] == "live", st

                # Trigger E2 approval request ($412)
                d_e2 = await call_fd(client, "deliver", {
                    "product_id": pid,
                    "request_id": "req-e2",
                    "kind": "ticket.created",
                    "virtual_now": "2026-12-14T09:00:00Z",
                    "payload": {"ticket_id": "T-E2", "order_id": "ORD-E2", "body": "Unused tent, please refund"},
                })
                assert d_e2["status"] == "deferred"
                aid = sim.approvals[0]["approval_id"]

                # Simulate a hard failure on payments_refund during approval.decided first attempt
                orig_dispatch = sim._dispatch_tool
                fail_once = {"flag": True}

                def flaky_dispatch(name: str, args: dict):
                    if name == "payments_refund" and fail_once["flag"]:
                        fail_once["flag"] = False
                        raise RuntimeError("hard payment gateway error")
                    return orig_dispatch(name, args)

                sim._dispatch_tool = flaky_dispatch  # type: ignore[method-assign]

                # First attempt fails (500 from product)
                raw_fail = json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "deliver", "arguments": {
                        "product_id": pid, "request_id": "req-app-try1", "kind": "approval.decided",
                        "virtual_now": "2026-12-14T09:05:00Z",
                        "payload": {"event_id": "evt-recover-1", "approval_id": aid, "approved": True},
                    }},
                }).encode("utf-8")
                r_fail = await client.post(
                    "/mcp",
                    content=raw_fail,
                    headers={**sign_request(cfg.registration_secret, raw_fail), "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                )
                assert r_fail.status_code == 200
                assert r_fail.json()["result"].get("isError") is True
                assert len(sim.refunds) == 0

                # Retry with the SAME event_id MUST succeed (not be swallowed as duplicate!)
                d_rec = await call_fd(client, "deliver", {
                    "product_id": pid,
                    "request_id": "req-app-try2",
                    "kind": "approval.decided",
                    "virtual_now": "2026-12-14T09:06:00Z",
                    "payload": {"event_id": "evt-recover-1", "approval_id": aid, "approved": True},
                })
                assert d_rec["status"] == "handled"
                assert len([r for r in sim.refunds if r["order_id"] == "ORD-E2"]) == 1

                # Start v2 change order and pump concurrent live deliveries WHILE v2 is in `testing` (gate running)!
                await call_fd(client, "submit_order", {
                    "order_id": "ord-2",
                    "run_id": "run-hard-1",
                    "kind": "change",
                    "product_id": pid,
                    "client_name": "Halden Trail",
                    "request_text": "Holiday policy: Nov 15-Dec 31 gets 45 days, late credit +10% bonus, approval limit $150.",
                    "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token},
                    "virtual_now": "2026-12-14T12:00:00Z",
                })

                max_deliver_latency = 0.0
                saw_testing_state = False
                for i in range(160):
                    st2 = await call_fd(client, "order_status", {"order_id": "ord-2"})
                    if st2["state"] == "testing":
                        saw_testing_state = True
                        t_del = time.monotonic()
                        d_live = await call_fd(client, "deliver", {
                            "product_id": pid,
                            "request_id": f"req-burst-{i}",
                            "kind": "ticket.created",
                            "virtual_now": "2026-12-14T12:01:00Z",
                            "payload": {"ticket_id": f"T-B-{i}", "body": "Forgot my order id"},
                        })
                        lat = time.monotonic() - t_del
                        max_deliver_latency = max(max_deliver_latency, lat)
                        assert d_live["status"] == "handled"
                    if st2["state"] in ("live", "failed"):
                        break
                    await asyncio.sleep(0.25)

                assert st2["state"] == "live", st2
                assert saw_testing_state is True
                # Event loop remained unblocked during synchronous pytest gate (< 3s latency!)
                assert max_deliver_latency < 3.0, f"deliver blocked during gate: {max_deliver_latency:.2f}s"

                # Verify exact commit-SHA traceability: every release commit matches implement + evaluate + deploy ledger entries!
                stages = orch.ledger.load_stages()
                releases = orch.ledger.load_releases()
                assert len(releases) == 2
                for rel in releases:
                    matching = {s.stage for s in stages if s.commit_sha == rel.commit_sha}
                    assert {"implement", "evaluate", "deploy"}.issubset(matching), (rel.commit_sha, matching)
    finally:
        await orch.shutdown()
        sim.stop()


def test_r6_cap_and_holiday_bonus_and_url_redaction():
    """Verify R6 caps base credit at remaining paid ($20) before holiday +10% bonus (per brief E3 $167.20 example), and credentials redact."""
    from delivery_harness.builder import BuilderStage
    from delivery_harness.ledger import LedgerStore
    from delivery_harness.repo_manager import RepoManager
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        cfg = HarnessConfig.from_env(base_dir=Path(td))
        builder = BuilderStage(cfg, MeteredLLMClient(cfg), LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), RepoManager(cfg))
        mold_v1 = ProductMold(
            product_id="ht", version="v1", client_name="Halden Trail", order_id="o1", run_id="r1",
            summary="Standard policy", approval_limit_usd=250.0,
        )
        files_v1 = builder._generate_deterministic_product(mold_v1)
        ns1: dict = {}
        exec(files_v1["rules.py"], ns1)
        order = {
            "order_id": "ORD-CAP-HOL",
            "delivery_date": "2026-10-20",
            "shipping_fee": 0.0,
            "gift": False,
            "open_dispute": False,
            "lines": [{"line_id": "L1", "name": "Boots", "price_paid": 100.0, "final_sale": False, "already_refunded": 80.0}],
        }
        dec1 = ns1["evaluate_return"](facts={"unused": True}, order=order, virtual_now="2026-12-14")
        # Under v1: remaining paid is $20.00 -> R6 strictly caps at $20.00
        assert float(dec1.amount) == pytest.approx(20.00)
        assert "R6" in dec1.rules_cited

        mold_v2 = ProductMold(
            product_id="ht", version="v2", client_name="Halden Trail", order_id="o2", run_id="r1",
            summary="Holiday policy: 45 days and 10% bonus", approval_limit_usd=150.0,
            change_notes=["v2: holiday 10% bonus"],
        )
        files_v2 = builder._generate_deterministic_product(mold_v2)
        ns2: dict = {}
        exec(files_v2["rules.py"], ns2)
        dec2 = ns2["evaluate_return"](facts={"unused": True}, order=order, virtual_now="2026-12-14")
        # Under v2 holiday policy: R6 caps base at $20.00, then +10% holiday bonus = $22.00
        assert float(dec2.amount) == pytest.approx(22.00)
        assert "R6" in dec2.rules_cited

    # Git remote URL credential redaction
    assert redact_git_url("https://oauth2:ghp_secret123@git.example.com/org/repo.git") == "https://git.example.com/org/repo.git"
    assert redact_git_url("https://git.example.com:8443/org/repo.git") == "https://git.example.com:8443/org/repo.git"


@pytest.mark.asyncio
async def test_concurrent_extractor_usage_isolated_and_budget_reserved(tmp_path: Path):
    """Verify BoundedExtractor ContextVar isolates concurrent usage and upfront budget reservation blocks overshoot."""
    ext = BoundedExtractor()

    async def fake_req(toks: int) -> dict:
        ext.reset_request_usage()
        await asyncio.sleep(0.05)
        req_u = ext._req_usage_var.get()
        assert req_u is not None
        req_u["input_tokens"] += toks
        await asyncio.sleep(0.05)
        return ext.pop_request_usage()

    u1, u2 = await asyncio.gather(fake_req(111), fake_req(222))
    assert u1["input_tokens"] == 111
    assert u2["input_tokens"] == 222

    # Upfront budget reservation blocks concurrent overshoot on tight budget
    from delivery_harness.llm import BudgetExceededError

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.budget_usd = 0.01
    cfg.openai_api_key = "k"
    llm = MeteredLLMClient(cfg)

    async def slow_openai(**kwargs):
        await asyncio.sleep(0.1)
        return {"text": "ok", "input_tokens": 100, "output_tokens": 100, "cost_usd": 0.009}

    llm._call_openai = slow_openai  # type: ignore[method-assign]
    route = StageRoute("h", "openai", "gpt-4o")
    results = await asyncio.gather(
        llm.complete(route=route, system="s" * 2000, user="u" * 2000, max_tokens=2000),
        llm.complete(route=route, system="s" * 2000, user="u" * 2000, max_tokens=2000),
        return_exceptions=True,
    )
    # One succeeds, the concurrent second hits BudgetExceededError instead of overshooting!
    assert any(isinstance(r, BudgetExceededError) for r in results)
    assert llm.spent_usd <= 0.01

