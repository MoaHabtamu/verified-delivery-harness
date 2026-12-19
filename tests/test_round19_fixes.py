"""Fixes after round 19: refused models, a changed approval limit, cited figures, approval records, and a ticket sent again."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.deployer import BlueGreenDeployer
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.llm import LLMResponse, MeteredLLMClient
from delivery_harness.models import ConversationTurn, ProductMold, ServiceToolSpec, SubmitOrderRequest
from delivery_harness.practice_check import run_practice_check
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldMCPClient
from tests.mock_pantry import PantryWorld
from tests.test_round15_fixes import NOW


@pytest.mark.parametrize("listed,replaced", [(["gpt-4.1"], True), (["openai/gpt-4o"], False), ([], False)])
async def test_a_model_the_provider_does_not_list_is_replaced(tmp_path, monkeypatch, listed, replaced):
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in listed]})
        asked.append(json.loads(request.content)["model"])
        if asked[-1] != "gpt-4.1":
            return httpx.Response(403, json={"error": {"code": "model_not_allowed", "message": "not in the allow-list"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {}})

    real = httpx.AsyncClient
    monkeypatch.setattr("delivery_harness.llm.httpx.AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    for name in ("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.sandbox_model_mode, cfg.model_api_key, cfg.openai_base_url, cfg.anthropic_base_url = True, "k", "http://gateway/v1", ""
    llm = MeteredLLMClient(cfg, budget_usd=5.0, budget_db_path=tmp_path / "b.sqlite")
    call = llm.complete(route=replace(cfg.routes["discover"], provider="openai", model="gpt-4o"), system="s", user="u", max_tokens=50)
    if replaced:
        assert (await call).text == "hi" and asked == ["gpt-4o", "gpt-4.1"]
    else:
        with pytest.raises(httpx.HTTPStatusError):
            await call
        assert asked == ["gpt-4o", *listed]  # the listed name of the same model is worth one try, and no other model is


def _order(kind: str, text: str) -> SubmitOrderRequest:
    return SubmitOrderRequest.model_validate({
        "order_id": "o1", "run_id": "r", "kind": kind, "client_name": "C", "request_text": text, "virtual_now": NOW,
        **({"product_id": "p"} if kind == "change" else {}),
        "world": {"mcp_url": "http://127.0.0.1:1", "factory_token": "f", "app_token": "a"}})


async def _mold(tmp_path, order, answer, turns=(), tools=(), previous=None) -> ProductMold:
    class LLM:
        async def complete(self, **_kw):
            return LLMResponse(text=json.dumps({"summary": "s", "delivery_kinds": ["ticket.created"], "rules": [], "decisions": [], **answer}),
                               provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    return await DiscoveryStage(cfg, LLM(), None)._synthesize_mold_llm(
        route=cfg.routes["discover"], order=order, product_id="p", version="v1", view_data={}, resources_text={}, sample_outputs={},
        service_tools=[ServiceToolSpec(name=t) for t in tools],
        turns=[ConversationTurn(turn_id=f"v1:Q{i}", persona_id="rosa", persona_name="Rosa", question="?", answer=a) for i, a in enumerate(turns, start=1)],
        previous_mold=previous, conv_rel="c.json")


def _rule(text: str, source: str) -> dict:
    return {"id": f"R-{source[-2:]}-{len(text)}", "title": "Rule", "description": text, "source": source, "reason": "asked", "is_default": False}


@pytest.mark.parametrize("text,kept,want", [
    ("From today approvals are needed above $150 instead of $250.", 250.0, 150.0),
    ("The approval limit is now $150.", None, 150.0),
    ("The approval limit is now $150.", 150.0, 150.0),
    ("Credits of $20 need approval by Ivy.", 250.0, 250.0),  # another rule, not the limit
    ("Holiday returns get 45 days.", 250.0, 250.0),
])
async def test_a_changed_approval_limit_is_not_left_at_the_old_figure(tmp_path, text, kept, want):
    previous = ProductMold(product_id="p", version="v1", client_name="C", order_id="o0", run_id="r", summary="s", approval_limit_usd=250.0)
    mold = await _mold(tmp_path, _order("change", text), {"approval_limit_usd": kept}, previous=previous)
    assert mold.approval_limit_usd == want


async def test_a_figure_must_be_stated_in_an_answer_the_rule_cites(tmp_path):
    turns = ["Late boxes: look into it.", "A missing item gets $10.", "Late means over 2 days."]
    rules = [_rule("a late box gets $10", "rosa v1:Q1"), _rule("a missing item gets $10", "rosa v1:Q2"),
             _rule("a box over 2 days late gets $10", "rosa v1:Q2, v1:Q3")]
    mold = await _mold(tmp_path, _order("new_product", "Answer tickets."), {"rules": rules}, turns=turns)
    assert [r.is_default for r in mold.rules] == [True, False, False]
    assert "does not state $10" in mold.rules[0].reason


async def test_the_rules_use_the_contracts_delivery_names_too(tmp_path):
    answer = {"delivery_kinds": ["ticket.message_received"], "rules": [_rule("on ticket.message_received, reply", "request_text")]}
    mold = await _mold(tmp_path, _order("new_product", "Answer tickets."), answer, tools=["helpdesk_reply"])
    assert "ticket.created" in mold.delivery_kinds and "ticket.created" in mold.rules[0].description


@pytest.mark.parametrize("answer,noted", [
    ({"approval": {"approval_id": "a1", "decision": "approved", "amount": 5}}, True),
    ({"approval_id": "a1", "state": "Approved"}, True),
    ({"status": "approved"}, True),  # the id is the one that was asked about
    ({"approval_id": "a1", "approved": True, "status": "rejected"}, False),
    ({"approval_id": "a1", "status": "pending"}, False),
])
async def test_an_approval_read_in_another_shape_counts(tmp_path, monkeypatch, answer, noted):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)

    async def rpc(_method, _params):
        return {"structuredContent": answer}

    async def ready():
        return None

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)
    await world.call_tool("teamchat_get_approval", {"approval_id": "a1"})
    assert [a[0] for a in store.approvals_left("k")] == (["a1"] if noted else [])


async def test_the_replacement_model_costs_about_what_the_default_does(tmp_path, monkeypatch):
    listed = ["o1", "claude-opus-4-5", "gpt-5", "gpt-4.1", "gpt-4o-mini", "mystery"]
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={"data": [{"id": m} for m in listed]}))
    monkeypatch.setattr("delivery_harness.llm.httpx.AsyncClient", lambda **kw: real(transport=transport))
    llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path), budget_usd=5.0, budget_db_path=tmp_path / "b.sqlite")
    assert await llm._discover_openai_model("http://g/v1", "k") in ("gpt-5", "gpt-4.1")


async def test_an_event_no_version_took_is_not_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "EVENT_RETRY_DELAYS", (0.01,))
    orch = orchestrator_module.HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    orch._product_runs["p"] = "r"
    event = {"type": "approval.decided", "data": {"approval_id": "a1", "decision": "approved"}}
    try:
        assert (await orch.receive_event(product_id="p", webhook_id="w", event=event))[0] == 503
    finally:
        await orch.shutdown()


REFUND = '''
from runtime_lib import create_product_app

async def handle(req, world, store, extractor):
    t = await world.call_tool("helpdesk_get_ticket", {"ticket_id": req.payload["ticket_id"]})
    await world.call_tool("payments_refund", {"payment_id": "pay-" + t["ticket"]["order_id"], "amount": 100, "reason": "spoiled"}, idempotency_key="r-" + KEY)
    return "handled", "refunded"

app = create_product_app(version="v1", handler=handle)
'''


@pytest.mark.parametrize("key,problems", [('t["ticket_id"]', 0), ("req.request_id", 1)])
async def test_practice_finds_a_second_payment_for_a_ticket_sent_again(tmp_path, key, problems):
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos = RepoManager(cfg)
    repo = repos.ensure_product_repo("bb", "Bramble Box")
    (repo / "runtime_lib.py").write_text(Path(runtime_lib.__file__).read_text())
    (repo / "app.py").write_text(REFUND.replace("KEY", key))
    sha = repos.commit_all(repo, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="bb", version="v1")
    mold = ProductMold(product_id="bb", version="v1", client_name="C", order_id="o", run_id="r", summary="s", delivery_kinds=["ticket.created"])
    deployer = BlueGreenDeployer(cfg, repos)
    try:
        done, found = await run_practice_check(
            deployer, WorldMCPClient(world.mcp_url, world.factory_token), mold, NOW, product_id="bb", version="v1", commit_sha=sha,
            product_repo_dir=repo, world_mcp_url=world.mcp_url, world_app_token=world.factory_token)
        assert len(found) == problems, (done, found)
        assert not problems or "payments_refund a second time" in found[0]
    finally:
        await deployer.shutdown_all()
        world.stop()
