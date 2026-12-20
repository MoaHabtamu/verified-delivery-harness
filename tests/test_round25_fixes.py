"""Fixes after round 25: what a change keeps, which figures count as the client's, and what replays, slow remotes and the report show."""

from __future__ import annotations

import json
import subprocess
import time

import httpx
import pytest

from delivery_harness.config import HarnessConfig
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness import repo_manager
from delivery_harness.discovery import DiscoveryStage, approval_limit_in, declined
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import LLMResponse, MeteredLLMClient
from delivery_harness.models import ConversationTurn, DeliverRequest, DeliverResponse, DeliveryLogEntry, MoldDecision, MoldRule, ProductMold, ServiceToolSpec
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.product_template import runtime_lib
from tests.test_round13_fixes import _order

NOW = "2026-12-14T10:00:00Z"


@pytest.mark.parametrize("returned,limit,kept", [
    ([], 150.0, {"skip at the cutoff": "Counts as in time", "approval_limit_usd": "v1 limit"}),
    ([], 100.0, {"skip at the cutoff": "Counts as in time"}),  # the limit moved, so what v1 recorded about it is out of date
    ([{"topic": "Skip at the cutoff", "decision": "Counts as late"}], 150.0, {"Skip at the cutoff": "Counts as late", "approval_limit_usd": "v1 limit"}),
])
async def test_a_change_keeps_the_decisions_the_model_left_out(tmp_path, monkeypatch, returned, limit, kept):
    before = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", approval_limit_usd=150.0,
                         delivery_kinds=["ticket.created"], rules=[MoldRule(id="R1", title="Limit", description=f"Refunds over $150 or ${limit:.0f} need approval")],
                         decisions=[MoldDecision(topic="skip at the cutoff", decision="Counts as in time"), MoldDecision(topic="approval_limit_usd", decision="v1 limit")])
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    stage = DiscoveryStage(cfg, MeteredLLMClient(cfg), LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir))

    async def complete(**_kw):
        answer = {"summary": "s", "delivery_kinds": ["ticket.created"], "rules": [], "decisions": returned, "approval_limit_usd": limit}
        return LLMResponse(text=json.dumps(answer), provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    monkeypatch.setattr(stage.llm, "complete", complete)
    order = _order("r", kind="change", product_id="p", request_text=f"The approval limit is ${limit:.0f}.")
    after = await stage._synthesize_mold_llm(
        route=stage.config.routes["discover"], order=order, product_id="p", version="v2", view_data={}, resources_text="", sample_outputs={}, service_tools=[],
        turns=[ConversationTurn(turn_id="v2:Q1", persona_id="a", persona_name="A", question="q", answer="a")], previous_mold=before, conv_rel="conversations/c.json")
    assert after.approval_limit_usd == limit
    decided = [(d.topic, d.decision) for d in after.decisions if d.topic.lower() == "skip at the cutoff" or d.decision == "v1 limit"]
    assert sorted(decided) == sorted(kept.items())


async def test_a_failing_ticket_sent_again_gets_one_note(tmp_path, monkeypatch):
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "http://w")
    monkeypatch.setenv("WORLD_APP_TOKEN", "t")
    keys: dict[str, list[str]] = {"helpdesk_note": [], "helpdesk_set_status": []}

    async def ready(self):
        return None

    async def call(self, name, arguments=None, *, idempotency_key=None, **_kw):
        keys[name].append(idempotency_key)

    async def handler(req, *_a):
        raise KeyError(req.payload.get("missing", "price"))

    monkeypatch.setattr(runtime_lib.ProductWorldClient, "ensure_initialized", ready)
    monkeypatch.setattr(runtime_lib.ProductWorldClient, "call_tool", call)
    app = runtime_lib.create_product_app(version="v1", handler=handler)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as client:
        for request_id, payload in (("r1", {"ticket_id": "T1"}), ("r2", {"ticket_id": "T1"}), ("r3", {"ticket_id": "T2"}), ("r4", {"ticket_id": "T1", "missing": "name"})):
            res = await client.post("/deliver", json={"request_id": request_id, "kind": "ticket.created", "virtual_now": NOW, "payload": payload})
            assert res.json()["status"] == "deferred"
    first, again, other_ticket, other_cause = keys["helpdesk_note"]
    assert first == again and len({first, other_ticket, other_cause}) == 3
    assert len(set(keys["helpdesk_set_status"])) == 4  # every delivery still marks its ticket for a person


async def _rule(tmp_path, monkeypatch, *, source, answer="", question="Is the credit $10?", tools=(), samples=None, resources=None):
    """What the mold says of a $10 credit rule with this source."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    stage = DiscoveryStage(cfg, MeteredLLMClient(cfg), LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir))

    async def complete(**_kw):
        rule = {"id": "R1", "title": "Credit", "description": "A late box earns a $10 credit", "source": source, "is_default": False}
        return LLMResponse(text=json.dumps({"summary": "s", "delivery_kinds": ["ticket.created"], "rules": [rule]}), provider="openai", model="m",
                           input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    monkeypatch.setattr(stage.llm, "complete", complete)
    mold = await stage._synthesize_mold_llm(
        route=stage.config.routes["discover"], order=_order("r"), product_id="p", version="v1", view_data={}, resources_text=resources or {}, sample_outputs=samples or {}, service_tools=list(tools),
        turns=[ConversationTurn(turn_id="v1:Q1", persona_id="a", persona_name="Dana", question=question, answer=answer or "Fine."),
               *([ConversationTurn(turn_id="v1:Q2", persona_id="b", persona_name="Rosa", question="And for a late box?", answer="A $10 credit.")] if resources else [])], previous_mold=None, conv_rel="c.json")
    return mold.rules[0]


@pytest.mark.parametrize("answer,default", [
    ("I don\u2019t know, ask Rosa.", True),
    ("I can't confirm that.", True),
    ("Yes, exactly.", False),
    ("Yes. For anything else ask Rosa.", False),
    ("I don't know the history, but it is $10.", False),
])
async def test_a_figure_the_person_did_not_confirm_is_a_default(tmp_path, monkeypatch, answer, default):
    rule = await _rule(tmp_path, monkeypatch, source="Dana Q1", answer=answer)
    assert rule.is_default is default and (rule.source == "default") is default


@pytest.mark.parametrize("source", ["tool:payments_credit", "payments_credit"])
@pytest.mark.parametrize("description,samples,default", [
    ("Issue a credit", {}, True),
    ("Issue a credit of at most $10", {}, False),
    ("Issue a credit", {"payments_credit": '{"amount": 1000}'}, False),  # in cents
])
async def test_a_tool_is_no_source_for_a_figure_it_does_not_show(tmp_path, monkeypatch, source, description, samples, default):
    tools = [ServiceToolSpec(name="payments_credit", description=description)]
    rule = await _rule(tmp_path, monkeypatch, source=source, question="Hello?", tools=tools, samples=samples)
    assert rule.is_default is default


def test_declining_and_limits_are_read_from_plain_text():
    assert not declined("Ask me about approvals and I will tell you") and not declined("Not above $50.")
    assert approval_limit_in("Holidays start now. And finance wants more: the approval limit drops to $150. Everything else stays.") == 150.0
    assert approval_limit_in("Anything over $1,200.50 needs sign-off") == 1200.5
    assert approval_limit_in("Give a $6 credit without approval") is None and approval_limit_in("") is None


@pytest.mark.parametrize("text,held_to", [("The approval limit drops to $150.", 150.0), ("Skips now earn a $6 credit.", None)])
async def test_a_change_that_failed_before_its_mold_still_lowers_the_limit(tmp_path, monkeypatch, text, held_to):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    asked = []

    async def lower(product_id, limit):
        asked.append(limit)
        return True

    monkeypatch.setattr(orch.deployer, "lower_approval_limit", lower)
    note = await orch._keep_lower_limit(_order("r", kind="change", product_id="p", request_text=text), "p", None)
    assert asked == ([held_to] if held_to else []) and bool(note) is bool(held_to)
    await orch.shutdown()


async def test_a_stored_answer_names_the_version_that_gave_it(tmp_path):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))

    class Live:
        version, process, base_url, internal_secret = "v2", type("P", (), {"poll": staticmethod(lambda: None)}), "http://app", "s"
        pending_world_token, pending_extra_env, in_flight = "", {}, 0

    async def answer(request):
        return httpx.Response(200, json={"status": "handled", "served_by_version": "v1", "summary": "ok", "usage": {}})

    orch.deployer._active["p"] = Live()
    orch.deployer._http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    resp, _, _ = await orch.deployer.deliver(DeliverRequest(product_id="p", request_id="r1", kind="ticket.created", virtual_now=NOW, payload={}))
    assert resp.served_by_version == "v1"
    orch.deployer._active.clear()
    await orch.shutdown()


def test_a_slow_remote_cannot_use_up_the_shift(tmp_path, monkeypatch):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos = repo_manager.RepoManager(cfg)
    cfg.git_remote = "https://git.example.org/p.git"
    monkeypatch.setattr(repo_manager, "PUSH_LIMIT_S", 3.0)
    real, waits = repos._git, []

    def git(repo_dir, *args, check=True, timeout=120.0):
        if args[0] not in ("push", "ls-remote"):
            return real(repo_dir, *args, check=check, timeout=timeout)
        waits.append(timeout)
        time.sleep(min(timeout, 5.0))
        raise subprocess.TimeoutExpired("git", timeout)

    monkeypatch.setattr(repos, "_git", git)
    repo = repos.ensure_product_repo("p", "C")
    real(repo, "commit", "--allow-empty", "-m", "a release")
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="timed out"):
        repos.push_to_remote(repo, "p", "v1", repos.head_sha(repo))
    assert waits and max(waits) <= 3.0 and time.monotonic() - began < 5.0


def test_the_report_lists_each_delivery_with_its_time_and_cost(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    for request_id, cost, repeat in (("r1", 0.01, False), ("r2", 0.02, False), ("r2", 0.0, True)):
        ledger.record_delivery(DeliveryLogEntry(run_id="run", product_id="p", request_id=request_id, kind="ticket.created", virtual_now=NOW, served_by_version="v1",
                                                status="handled", latency_ms=12.0, cost_usd=cost, cached_replay=repeat))
    rows = ledger.write_results_md().read_text().split("## Each Delivery")[1].splitlines()
    assert [r for r in rows if "`r" in r] == [f"| `p` | `r{n}` | `ticket.created` | `v1` | handled | 12.0 | $0.0{n}00000 |" for n in (1, 2)]


@pytest.mark.parametrize("source,default", [
    ("policy:care (B1)", False), ("policy:care", False), ("resource:policy:care, B1", False), ("policy:careful", True), ("policy:returns", True),
    ("v1:Q1, v1:Q2", False), ("Dana Q1; Rosa Q2", False), ("Dana v1:Q1 and Rosa v1:Q2", False), ("v1:Q1, Dana v1:Q2", True),
])
async def test_a_clause_or_several_turns_are_a_source(tmp_path, monkeypatch, source, default):
    rule = await _rule(tmp_path, monkeypatch, source=source, question="Hello?", resources={"policy:care": "B1: a late box earns a $10 credit"})
    assert rule.is_default is default and rule.source == ("default" if default else source), rule.reason


async def test_an_approval_that_arrives_before_the_release_is_taken_once_it_is_live(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "EVENT_RETRY_DELAYS", (0.01, 0.01))
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    orch._product_runs["p"] = "r"
    real, calls = orch.deployer.deliver, []

    async def deliver(req, budget_s=None):
        calls.append(req.request_id)
        if len(calls) < 3 or orch.deployer.first_answer(req.product_id, req.request_id):
            return await real(req, budget_s=budget_s)  # nothing is live yet
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="paid"), False, {}

    monkeypatch.setattr(orch.deployer, "deliver", deliver)
    event = {"type": "approval.decided", "data": {"approval_id": "a1", "decision": "approved"}}
    code, body = await orch.receive_event(product_id="p", webhook_id="w", event=event)
    assert (code, body["status"]) == (200, "handled") and len(calls) == 3
    await orch.shutdown()


@pytest.mark.parametrize("refuses", [False, True])
def test_the_records_reach_a_remote_that_refuses_to_replace_a_branch(tmp_path, refuses):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "-C", str(remote), "config", "receive.denyNonFastForwards", str(refuses).lower()], check=True)
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "h")
    cfg.git_remote = str(remote)
    repos = repo_manager.RepoManager(cfg)
    cfg.ledger_dir.mkdir(parents=True, exist_ok=True)
    branches = []
    for text in ("first", "second"):
        (cfg.ledger_dir / "stages.jsonl").write_text(text)
        branches.append(repos.push_evidence())
    shown = subprocess.run(["git", "-C", str(remote), "show", f"{branches[1]}:{cfg.ledger_dir.name}/stages.jsonl"], capture_output=True, text=True, check=True).stdout
    assert shown == "second" and branches[0] == "harness-evidence" and (branches[1] != branches[0]) is refuses


@pytest.mark.parametrize("strong", [True, False])
def test_the_examiner_is_told_which_planted_bugs_its_checks_miss(tmp_path, strong):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos = repo_manager.RepoManager(cfg)
    gate = ReleaseGate(cfg, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), repos)
    product, checks = repos.ensure_product_repo("p", "C"), repos.ensure_checks_repo("p", "C")
    (product / "rules.py").write_text("LIMIT = 10\n\n\ndef needs_approval(amount):\n    return amount > LIMIT\n")
    sha = repos.commit_all(product, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="p", version="v1")
    asserts = "[rules.needs_approval(n) for n in (9, 10, 11)] == [False, False, True] and rules.LIMIT == 10" if strong else "rules"
    (checks / "test_holdout.py").write_text(
        f"import os\nimport sys\n\nsys.path.insert(0, os.environ['PRODUCT_APP_DIR'])\nimport rules\n\n\ndef test_limit():\n    assert {asserts}\n")
    (checks / "coverage_map.json").write_text(json.dumps({"rule_coverage": {"R1": ["test_limit"]}, "money_tests": ["test_limit"]}))
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", rules=[MoldRule(id="R1", title="Limit", description="d", moves_money=True)])
    report = gate.evaluate(order=_order("r"), mold=mold, product_dir=product, checks_dir=checks, commit_sha=sha)
    missed = [m.description for m in report.mutations if m.status == "survived"]
    assert report.passed is strong, report.failure_summary
    if not strong:
        assert missed and all(any(d in line for line in gate.examiner_detail) for d in missed)
        assert not any(d in line for line in report.failure_summary for d in missed)  # this part goes to the builder
