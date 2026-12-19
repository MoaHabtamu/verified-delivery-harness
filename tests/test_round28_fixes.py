"""Fixes after round 28: a retry's result that the ledger could not take, what a person is told before going live, quoted settings,
a sandbox without the harness's accounts, the fast model it picks, wrapped approvals and amounts in cents."""

from __future__ import annotations

import asyncio
import logging

import pytest

import httpx

from delivery_harness import builder
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.cli import _startup_warnings
from delivery_harness.config import HarnessConfig
from delivery_harness.gate import isolation_mode
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MeteredLLMClient
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.product_template import runtime_lib
from tests.test_round13_fixes import _order
from tests.test_round15_fixes import _build
from tests.test_round23_fixes import _mold, _rule

NOW = "2026-12-14T10:00:00Z"


async def test_a_retry_result_the_ledger_could_not_take_is_asked_for_again(tmp_path, monkeypatch):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    orch._product_runs["p"] = "run"
    kept = {r: {"request_id": r, "kind": "ticket.created", "virtual_now": NOW, "served_by_version": "v1", "status": "handled", "summary": "ok", "finished_at": 1.0} for r in ("a", "b")}

    async def retry_reports(_product, recorded=None):
        for r in recorded or []:
            kept.pop(r, None)
        return list(kept.values()), 0

    real, full = orch.ledger.record_delivery, {"b:retry"}

    def record(entry):
        if entry.request_id in full:
            raise OSError(28, "No space left on device")
        real(entry)

    monkeypatch.setattr(orch.deployer, "retry_reports", retry_reports)
    monkeypatch.setattr(orch.ledger, "record_delivery", record)
    assert await orch._record_retries("p") == 1 and list(kept) == ["b"]
    assert await orch._record_retries("p") == 1 and list(kept) == ["b"]
    full.clear()
    assert await orch._record_retries("p") == 0 and not kept
    assert [r.request_id for r in orch.ledger.load_deliveries("run")] == ["a:retry", "b:retry"]
    await orch.shutdown()


@pytest.mark.parametrize("limits,said", [({"build_limit_s": 0.5}, "DEGRADED SAFE FALLBACK"), ({}, "Gate passed")])
async def test_the_person_who_starts_the_shift_is_told_what_was_built(tmp_path, monkeypatch, limits, said):
    asked, real = [], asyncio.sleep

    async def sleep(seconds, *a):
        for tracker in [t for o in made for t in o._orders.values() if "waiting for a person" in t.note]:
            asked.append(tracker.note)
            (made[0].config.state_dir / "go-o1").touch()
        await real(seconds if not asked else 0, *a)

    made, init = [], HarnessOrchestrator.__init__

    def keep(self, cfg):
        init(self, cfg)
        made.append(self)

    monkeypatch.setattr(HarnessOrchestrator, "__init__", keep)
    monkeypatch.setattr(orchestrator_module.asyncio, "sleep", sleep)
    _, tracker, _ = await _build(tmp_path, monkeypatch, review_before_live=True, **limits)
    assert tracker.state == "live" and asked and said in asked[0]


def test_settings_that_kept_their_quotes_are_named_at_the_start(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("SIMHOURS_RELAY_KEY", '"secret-value"')
    monkeypatch.setenv("HARNESS_BUILDER_MODEL", "m")
    with caplog.at_level(logging.WARNING):
        _startup_warnings(HarnessConfig.from_env(base_dir=tmp_path), serving_http=False)
    line, = [r.getMessage() for r in caplog.records if "QUOTES" in r.getMessage()]
    assert "SIMHOURS_RELAY_KEY" in line and "HARNESS_BUILDER_MODEL" not in line and "secret-value" not in line


@pytest.mark.parametrize("missing", ["candidate", "live"])
def test_a_container_that_does_not_map_the_accounts_runs_under_one(monkeypatch, missing):
    real = {"candidate": 65501, "live": 65502}
    monkeypatch.setattr(builder, "_account_for", lambda role: {"user": real[role], "group": real[role], "extra_groups": []}, raising=False)

    def run(*_a, user=None, **_k):
        if user in (real[missing], 65534):
            raise OSError(22, "Invalid argument")

    monkeypatch.setattr(builder.os, "geteuid", lambda: 0)
    monkeypatch.setattr(builder.os, "chown", lambda *_a: None)
    monkeypatch.setattr(builder.subprocess, "run", run)
    builder.can_switch_accounts.cache_clear()
    try:
        assert isolation_mode() == "same account"
    finally:
        builder.can_switch_accounts.cache_clear()


async def test_the_extractor_gets_a_quick_model_of_known_price(tmp_path, monkeypatch):
    listed = ["strange-mini", "o4-mini", "gpt-5-nano", "gpt-4o", "gpt-4o-mini"]

    async def get(self, url, **_kw):
        return httpx.Response(200, json={"data": [{"id": m} for m in listed]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setenv("APP_OPENAI_API_KEY", "k")
    for fast in (True, False):
        llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path))
        await llm._discover_openai_model("http://gateway/v1", "k", prefer_fast=fast)
        assert llm._discovered_openai_fast_model == "gpt-4o-mini"
    async with httpx.AsyncClient() as client:
        assert await runtime_lib.BoundedExtractor()._discover_runtime_model(client) == "gpt-4o-mini"


@pytest.mark.parametrize("answer", [{"approval_id": "a1"}, {"approval": {"id": "a1"}}, {"approval": {"approval_id": "a1"}}, {"id": "a1"}])
async def test_an_approval_is_tied_to_what_it_was_asked_for_however_its_id_comes(tmp_path, monkeypatch, answer):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)

    async def rpc(_method, _params=None, **_kw):
        return {"structuredContent": answer}

    monkeypatch.setattr(world, "_rpc", rpc)
    world._initialized = True
    await world.call_tool("teamchat_request_approval", {"text": "Refund order 101"}, idempotency_key="ask")
    assert "101" in (store.approval_subject("a1") or "")


@pytest.mark.parametrize("said,default", [("A late box earns 600 cents.", False), ("A late box earns 60 cents.", True)])
async def test_an_amount_the_client_gave_in_cents_is_the_clients(tmp_path, said, default):
    mold = await _mold(tmp_path, _order("r", request_text="Answer tickets."), {"rules": [_rule("A late box earns a $6 credit.", "v1:Q1")]}, turns=[said])
    assert mold.rules[0].is_default is default, mold.rules[0]


async def test_the_practice_stage_names_the_model_the_app_used(tmp_path, monkeypatch):
    real = MeteredLLMClient.runtime_env_vars
    monkeypatch.setattr(MeteredLLMClient, "runtime_env_vars", lambda self, route: {**real(self, route), "APP_LLM_MODEL": "the-one-used"})
    cfg, tracker, _ = await _build(tmp_path, monkeypatch)
    rows = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir).load_stages()
    assert tracker.state == "live" and [r.model for r in rows if r.stage == "practice"] == ["the-one-used"]
