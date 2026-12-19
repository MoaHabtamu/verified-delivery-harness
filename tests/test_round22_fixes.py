"""Fixes after round 22: a client's own number is not read as an outage, current Claude models have their price, and the
model-led questions go to everyone at once without passing the limit."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from delivery_harness import deployer as deployer_module
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import LLMResponse, MeteredLLMClient, estimate_cost
from delivery_harness.models import DeliverRequest, DeliveryLogEntry, ProductMold, ServiceToolSpec, SubmitOrderRequest
from delivery_harness.practice_check import PAID_TWICE, paid_again, practice_deliveries
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldMCPClient
from tests.mock_pantry import PantryWorld
from tests.test_round15_fixes import NOW
from tests.test_round19_fixes import _mold, _order, _rule


@pytest.mark.parametrize("check", [runtime_lib.ProductWorldClient._is_transient_message, WorldMCPClient._is_transient])
@pytest.mark.parametrize("text,outage", [
    ("order LP-502 is already refunded", False),
    ("order 503 is closed", False),
    ("ticket #504: no_further_action", False),
    ("ORD-429-A cannot be changed", False),
    ("refund of $502 refused", False),
    ("HTTP 503", True),
    ("HTTP-503", True),
    ("the service answered with a 503.", True),
    ('{"status": 502}', True),
    ("upstream (504)", True),
    ("429: slow down", True),
])
def test_only_a_code_of_its_own_is_an_outage(check, text, outage):
    assert check(text) is outage


@pytest.mark.parametrize("estimate", [estimate_cost, runtime_lib._estimate_cost])
@pytest.mark.parametrize("model,price", [
    ("claude-opus-5-5", 24.0), ("anthropic/claude-opus-5", 30.0), ("claude-opus-4-8", 30.0), ("claude-sonnet-5-5", 12.0), ("claude-sonnet-5", 12.0),
    ("claude-sonnet-4-6", 18.0), ("claude-haiku-5-5", 0.6), ("claude-haiku-4-5", 6.0),
])
def test_current_claude_models_have_their_price(estimate, model, price):
    assert estimate(model, 10**6, 10**6) == pytest.approx(price)


@pytest.mark.parametrize("limit,asked", [(55, 6), (4, None)])
async def test_planned_questions_go_to_everyone_at_once(tmp_path, monkeypatch, limit, asked):
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    llm = MeteredLLMClient(cfg, budget_usd=5.0)
    people = ["nadia", "omar", "priya"]
    plans = [json.dumps({"questions": [{"persona_id": p, "question": f"Planned {n} for {p}?"} for p in people for n in (1, 2)]})]
    busy = {"now": 0, "most": 0, "planned": []}

    async def complete(**_kw):
        if not plans:
            raise RuntimeError("no plan")
        return LLMResponse(text=plans.pop(), provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    client = WorldMCPClient(world.mcp_url, world.factory_token)
    real = client.ask_person

    async def ask_person(persona_id, question):
        if not question.startswith("Planned"):
            return await real(persona_id, question)
        busy["planned"].append((persona_id, question))
        busy["now"] += 1
        busy["most"] = max(busy["most"], busy["now"])
        await asyncio.sleep(0.05)
        busy["now"] -= 1
        return {"answer": "Yes, always, for every order and without exception, as we have done for years."}

    monkeypatch.setattr(client, "ask_person", ask_person)
    monkeypatch.setattr(llm, "is_available", lambda *_a: True)
    monkeypatch.setattr(llm, "complete", complete)
    order = SubmitOrderRequest.model_validate(
        {"order_id": "o", "run_id": "r", "kind": "new_product", "client_name": "Bramble Box", "request_text": "Run our help desk.", "virtual_now": NOW,
         "world": {"mcp_url": world.mcp_url, "factory_token": world.factory_token, "app_token": world.app_token}})
    cfg.max_discovery_questions = limit
    try:
        with pytest.raises(RuntimeError):  # the rules are not written here; only the questions matter
            await DiscoveryStage(cfg, llm, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, tmp_path)).run(order=order, product_id="bb", version="v1", world=client)
    finally:
        world.stop()
    if asked:
        assert len(busy["planned"]) == asked and busy["most"] == len(people)
        assert [q for p, q in busy["planned"] if p == "omar"] == ["Planned 1 for omar?", "Planned 2 for omar?"]  # each person's in order
    else:
        assert len(world.questions_asked) + len(busy["planned"]) <= limit


@pytest.mark.parametrize("field,rules,want", [
    (60.0, ["Refunds above $25 need approval by Ivy."], 25.0),  # $60 is the price of a box
    (25.0, ["Refunds above $25 need approval by Ivy.", "Credits over $10 need approval."], 25.0),  # a figure some rule names
    (20.0, ["Refunds above $25 need approval by Ivy.", "A late box gets a $20 credit."], 20.0),  # never raised
    (60.0, ["A box costs $60.", "A late box gets a $10 credit."], 60.0),  # no rule names a limit
])
async def test_a_price_is_not_taken_for_the_approval_limit(tmp_path, field, rules, want):
    turns = ["A box costs $60.", *rules]
    data = {"approval_limit_usd": field, "rules": [_rule(text, f"rosa v1:Q{n}") for n, text in enumerate(rules, start=2)]}
    mold = await _mold(tmp_path, _order("new_product", "Answer tickets."), data, turns=turns)
    assert mold.approval_limit_usd == want


async def test_a_limit_from_the_change_order_is_not_lowered_to_an_old_rule(tmp_path):
    previous = ProductMold(product_id="p", version="v1", client_name="C", order_id="o0", run_id="r", summary="s", approval_limit_usd=25.0)
    data = {"approval_limit_usd": 25.0, "rules": [_rule("Refunds above $25 need approval by Ivy.", "rosa v1:Q1")]}
    mold = await _mold(tmp_path, _order("change", "The approval limit is now $150, not $25."), data, turns=["Yes."], previous=previous)
    assert mold.approval_limit_usd == 150.0


async def _start(tmp_path, cfg, world, code: str) -> tuple[RepoManager, dict]:
    repos = RepoManager(cfg)
    repo = repos.ensure_product_repo("bb", "Bramble Box")
    (repo / "runtime_lib.py").write_text(Path(runtime_lib.__file__).read_text())
    (repo / "app.py").write_text(code)
    sha = repos.commit_all(repo, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="bb", version="v1")
    return repos, dict(product_id="bb", version="v1", commit_sha=sha, product_repo_dir=repo, world_mcp_url=world.mcp_url, world_app_token=world.app_token)


SLOW_AND_CARELESS = '''
import asyncio
from runtime_lib import create_product_app

async def handle(req, world, store, extractor):
    if req.kind == "ticket.created":
        await asyncio.sleep(60)
    await world.call_tool("helpdesk_reply", {"ticket_id": "T-1", "text": "job"}, idempotency_key="r-" + req.request_id)
    return "handled", "done"

app = create_product_app(version="v1", handler=handle)
'''


async def test_one_slow_ticket_does_not_lose_what_the_practice_check_found(tmp_path, monkeypatch):
    monkeypatch.setattr(deployer_module, "PRACTICE_ROUND_S", 3.0, raising=False)
    world = PantryWorld()
    world.start()
    world.add_ticket("T-1", "BB-1", "Hello?")
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos, args = await _start(tmp_path, cfg, world, SLOW_AND_CARELESS)
    deployer = deployer_module.BlueGreenDeployer(cfg, repos)
    try:
        work = [{"kind": "ticket.created", "payload": {"ticket_id": "T-1"}}, {"kind": "schedule.weekly", "payload": {"week": "2026-W51"}}]
        async with asyncio.timeout(30):
            statuses, first, _, again = await deployer.practice_run(work, virtual_now=NOW, **args)
    finally:
        await deployer.shutdown_all()
        world.stop()
    assert statuses == ["not finished", "handled"]
    replies = [[json.loads(line)["args"]["idempotency_key"] for line in lines if '"helpdesk_reply"' in line] for lines in (first, again)]
    assert replies == [["r-practice-1"], ["r-practice-1-again"]]  # the job was sent again, the unfinished ticket was not


@pytest.mark.parametrize("tool,found,blocks", [("payments_refund", True, True), ("reports_submit", True, False), ("helpdesk_reply", False, False)])
def test_a_job_sent_again_is_checked_for_a_second_payment_or_report(tool, found, blocks):
    first, again = (json.dumps({"tool": tool, "args": {"week": "2026-W51", "text": key, "idempotency_key": key}, "result": "{}"}) for key in "ab")
    problems = paid_again([first], [again])
    assert bool(problems) is found and any(p.startswith(PAID_TWICE) for p in problems) is blocks


OUTAGE = '''
from runtime_lib import create_product_app

tries = []

async def handle(req, world, store, extractor):
    tries.append(1)
    extractor._req_usage_var.get().update({"input_tokens": 10, "output_tokens": 1, "cost_usd": 0.01})  # in place, as the extractor counts
    if len(tries) < 3:
        raise RuntimeError("HTTP 503")
    if req.payload["ticket_id"] == "T-2":
        raise ValueError("no such box")
    return "handled", "refunded"

app = create_product_app(version="v1", handler=handle)
'''


@pytest.mark.parametrize("ticket,status,handled", [("T-1", "handled", 1), ("T-2", "deferred", 0)])
async def test_a_delivery_finished_in_the_background_is_recorded_with_its_cost(tmp_path, monkeypatch, ticket, status, handled):
    monkeypatch.setattr(orchestrator_module, "RETRY_POLL_S", 0.5, raising=False)
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    orch = orchestrator_module.HarnessOrchestrator(cfg)
    repos, args = await _start(tmp_path, cfg, world, OUTAGE)
    orch._product_runs["bb"] = "run1"
    req = DeliverRequest(request_id="a", product_id="bb", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": ticket})
    try:
        await orch.deployer.activate_candidate(await orch.deployer.start_candidate(**args))
        assert (await orch.deliver(req)).status == "deferred"
        for _ in range(80):
            if len(orch.ledger.load_deliveries("run1")) > 1:
                break
            await asyncio.sleep(0.25)
        assert (await orch.deliver(req)).status == "deferred"  # a repeat keeps its first answer
        rows = orch.ledger.load_deliveries("run1")
        assert [(r.request_id, r.status) for r in rows if not r.cached_replay] == [("a", "deferred"), ("a:retry", status)]
        assert rows[1].cost_usd == pytest.approx(0.02) and rows[1].input_tokens == 20  # both background tries
        await asyncio.sleep(1.2)
        assert orch._retry_watch["bb"].done()  # nothing left to wait for
    finally:
        await orch.shutdown()
        world.stop()
    assert f"| `run1` | `bb` | 1 | {handled} |" in (tmp_path / "RESULTS.md").read_text()  # its repeat is no second delivery


def test_a_held_delivery_finished_in_the_background_counts_once(tmp_path):
    ledger = LedgerStore(tmp_path / "ledger", tmp_path / "deliveries", tmp_path)
    for rid, version, status, ms, at, cost in [
        ("a", "harness-hold", "deferred", 15000.0, "00:15", 0.0),
        ("a:after-change", "v2", "deferred", 1000.0, "04:00", 0.01),
        ("a:after-change:retry", "v2", "handled", 0.0, "05:00", 0.02),
    ]:
        ledger.record_delivery(DeliveryLogEntry(timestamp=f"2026-12-18T10:{at}+00:00", run_id="r", product_id="p", request_id=rid, kind="ticket.created",
                                                virtual_now=NOW, served_by_version=version, status=status, latency_ms=ms, cost_usd=cost))
    text = ledger.write_results_md().read_text()
    assert "| `r` | `p` | 1 | 1 | 0 | 0 | 0 | 300000.0 |" in text and "0.0300" in text


async def test_a_long_search_answer_still_gives_ids_and_a_readable_sample(tmp_path):
    orders = [{"order_id": f"BB-{n}", "lines": [{"sku": f"box-{k}", "note": "x" * 60} for k in range(6)]} for n in range(12)]
    read = []

    class World:
        async def list_resources(self):
            return []

        async def call_tool(self, name, args):
            if name == "orders_search":
                return {"orders": orders}
            read.append(args)
            return {"order_id": args["order_id"], "total": 100}

    tools = [ServiceToolSpec(name="orders_search", input_schema={"required": ["query"], "properties": {"query": {}}}),
             ServiceToolSpec(name="orders_get", input_schema={"required": ["order_id"], "properties": {"order_id": {}}})]
    _, samples = await DiscoveryStage(HarnessConfig.from_env(base_dir=tmp_path), None, None)._probe_practice_context(World(), tools)
    assert read == [{"order_id": "BB-0"}] and samples["orders_get"]["total"] == 100
    assert samples["orders_search"]["orders"][0]["lines"][0]["sku"] == "box-0" and len(json.dumps(samples["orders_search"])) <= 2000


async def test_the_list_of_incident_causes_is_not_sent_to_the_model(tmp_path, monkeypatch):
    world = PantryWorld()
    world.start()
    sent = []

    async def view(_self):
        return {"data": {"people": [{"id": "nadia", "name": "Nadia"}], "mechanisms": [{"id": "breaker-stuck-open"}]}}

    async def complete(**kw):
        sent.append(kw["user"])
        raise RuntimeError("enough")

    monkeypatch.setattr(WorldMCPClient, "view", view)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    llm = MeteredLLMClient(cfg, budget_usd=5.0)
    monkeypatch.setattr(llm, "complete", complete)
    monkeypatch.setattr(llm, "is_available", lambda *_a: True)
    order = SubmitOrderRequest(order_id="o", run_id="r", kind="new_product", client_name="C", request_text="Answer tickets.", virtual_now=NOW,
                               world={"mcp_url": world.mcp_url, "factory_token": world.factory_token, "app_token": world.app_token})
    client = WorldMCPClient(world.mcp_url, world.factory_token)
    try:
        await DiscoveryStage(cfg, llm, LedgerStore(tmp_path / "l", tmp_path / "d", tmp_path)).run(order=order, product_id="p", version="v1", world=client)
    except RuntimeError:
        pass
    finally:
        world.stop()
    assert sent and all('"nadia"' in text and "breaker-stuck-open" not in text for text in sent)


@pytest.mark.parametrize("tools,fits", [({"payments_refund": False}, True), ({"payments_refund": False, "teamchat_request_approval": True}, False)])
def test_an_approval_without_a_unit_is_read_in_the_payments_unit(tmp_path, tools, fits):
    """The app-wide guess says cents; the payment tool says dollars, and the approval tool may say nothing."""
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=50.0)
    world.amounts_in_cents, world._tool_amount_in_cents = True, tools
    store.note_approval({"approval_id": "a1", "decision": "approved", "amount": 100})
    if fits:
        assert world._check_approval_guard("payments_refund", {"amount": 100.0}, True, idempotency_key="k")[0] == "a1"
    else:
        with pytest.raises(runtime_lib.ApprovalGuardError):
            world._check_approval_guard("payments_refund", {"amount": 100.0}, True, idempotency_key="k")


async def test_a_ticket_list_may_call_its_key_id():
    class World:
        async def list_tools(self):
            return [{"name": "helpdesk_search", "inputSchema": {}}]

        async def call_tool(self, _name, _args):
            return {"tickets": [{"id": "T-1", "customer": {"id": "C-1"}}, {"ticket_id": "T-2", "id": "row-2"}]}

    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", delivery_kinds=["ticket.created"])
    assert [d["payload"]["ticket_id"] for d in await practice_deliveries(World(), mold, NOW)] == ["T-1", "T-2"]


class Gateway(BaseHTTPRequestHandler):
    """Lists its models with the provider in front and refuses the bare name without saying why."""

    asked: list[str] = []

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(200, {"data": [{"id": m} for m in ("openai/gpt-4.1-mini", "openai/gpt-4o-mini", "openai/gpt-4o")]})

    def do_POST(self):
        model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        self.asked.append(model)
        if "/" not in model:
            return self._send(400, {"error": {"message": "Bad request"}})
        self._send(200, {"choices": [{"message": {"content": '{"a": 1}'}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    def log_message(self, *_a):
        pass


@pytest.mark.parametrize("client", ["harness", "app"])
async def test_a_gateway_with_prefixed_names_gets_the_same_model_by_its_name(tmp_path, monkeypatch, client):
    server = HTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1"
    Gateway.asked = []
    try:
        if client == "harness":
            llm = MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path), budget_usd=1.0, budget_db_path=tmp_path / "b.sqlite")
            await llm._complete_impl(provider="openai", model="gpt-4o-mini", requested_model="gpt-4o-mini", base_url=url, api_key="k",
                                     system="s", user="u", temperature=0.0, max_tokens=100, json_mode=True)
        else:
            MeteredLLMClient(HarnessConfig.from_env(base_dir=tmp_path), budget_usd=1.0, budget_db_path=tmp_path / "b.sqlite")
            for key, value in {"OPENAI_API_KEY": "k", "OPENAI_BASE_URL": url, "APP_BUDGET_DB": str(tmp_path / "b.sqlite")}.items():
                monkeypatch.setenv(key, value)
            extractor = runtime_lib.BoundedExtractor()
            extractor.provider, extractor.model, extractor.openai_key, extractor.openai_base = "openai", "gpt-4o-mini", "k", url
            assert await extractor.extract_json("s", "u") == {"a": 1}
    finally:
        server.shutdown()
        server.server_close()
    assert Gateway.asked == ["gpt-4o-mini", "openai/gpt-4o-mini"]
