"""Fixes after round 14 and the real-model rehearsal: contract delivery names, the practice check, the build time
limit, gateway prices, and pushing the checks repositories."""

from __future__ import annotations

import asyncio
import json
import subprocess
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from delivery_harness import llm as llm_module
from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig
from delivery_harness.deployer import BlueGreenDeployer
from delivery_harness.discovery import DiscoveryStage, _clauses_without_amount, _with_contract_kinds
from delivery_harness.examiner import ExaminerStage
from delivery_harness.gate import ReleaseGate, isolation_mode
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MODEL_MISSING, LLMResponse, MeteredLLMClient, _billed_cost, estimate_cost, reasoning_effort
from delivery_harness.models import ProductMold, SubmitOrderRequest
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.practice_check import bad_calls, run_practice_check
from delivery_harness.product_template import runtime_lib
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldMCPClient
from tests.mock_pantry import POLICY, PantryWorld
from tests.test_llm_pipeline import InvoiceWorldServer, StubOpenAIServer

NOW = "2026-12-14T10:00:00Z"

APP = '''
from runtime_lib import create_product_app

async def handle(req, world, store, extractor):
    if req.kind == "ticket.created":
        t = await world.call_tool("helpdesk_get_ticket", {"ticket_id": req.payload["ticket_id"]})
        await world.call_tool("helpdesk_reply", {"ticket_id": t["ticket_id"], TEXT_FIELD: "hello"}, idempotency_key="r-" + t["ticket_id"])
        return "handled", "replied"
    await world.call_tool("kitchen_file_packing_report", {"week": req.payload["week"], "box_count": 9}, idempotency_key="p")
    return "handled", "filed"

app = create_product_app(version="v1", handler=handle)
'''


@pytest.mark.parametrize("field,problems", [("text", 0), ("message", 1)])
async def test_practice_check_finds_a_call_the_real_service_refuses(tmp_path, field, problems):
    """The examiner's mock may accept `message`; the client's own practice copy says the field is `text`."""
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos, deployer = RepoManager(cfg), None
    repo = repos.ensure_product_repo("bb", "Bramble Box")
    (repo / "runtime_lib.py").write_text(Path(runtime_lib.__file__).read_text())
    (repo / "app.py").write_text(APP.replace("TEXT_FIELD", repr(field)))
    sha = repos.commit_all(repo, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="bb", version="v1")
    mold = ProductMold(product_id="bb", version="v1", client_name="C", order_id="o", run_id="r", summary="s",
                       delivery_kinds=["ticket.created", "schedule.packing_report", "approval.decided"])
    try:
        deployer = BlueGreenDeployer(cfg, repos)
        done, found = await run_practice_check(
            deployer, WorldMCPClient(world.mcp_url, world.factory_token), mold, NOW, product_id="bb", version="v1", commit_sha=sha,
            product_repo_dir=repo, world_mcp_url=world.mcp_url, world_app_token=world.factory_token,
        )
        assert len(found) == problems, (done, found)
        assert "schedule.packing_report handled" in done
        if problems:
            assert "helpdesk_reply" in found[0] and "message" in found[0]
        assert world.practice_resets == 1 and not world.calls  # only the practice copy was written to, and it was restored
        assert not deployer.is_running("bb")
    finally:
        if deployer:
            await deployer.shutdown_all()
        world.stop()


def test_a_refusal_on_the_merits_is_not_a_malformed_call():
    def row(answer: str) -> str:
        import json

        result = {"content": [{"type": "text", "text": json.dumps({"ok": True, "data": {"status": "error", "response": {"error": answer}, "tool": "payments_refund"}, "error": None})}]}
        return json.dumps({"tool": "payments_refund", "args": {"amount": 1}, "result": json.dumps(result)})

    assert not bad_calls([row("amount_exceeds_remaining"), row("out_of_stock"), row("phase_closed"), row("approval is required above the limit")])
    assert len(bad_calls([row("channel_unknown"), row("channel_unknown"), row("invalid_args: amount must be integer")])) == 2


async def _build(tmp_path, monkeypatch, **limits):
    llm, world = StubOpenAIServer().start(), InvoiceWorldServer().start()
    monkeypatch.setenv("SIMHOURS_MODEL_OPENAI_BASE_URL", llm.base_url)
    monkeypatch.setenv("SIMHOURS_MODEL_API_KEY", "stub")
    for name in ("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    for name, value in limits.items():
        setattr(cfg, name, value)
    orch = HarnessOrchestrator(cfg)
    try:
        order = SubmitOrderRequest.model_validate(
            {"order_id": "o1", "run_id": "r1", "kind": "new_product", "client_name": "Northstar AP", "request_text": "Pay invoices.", "virtual_now": NOW,
             "world": {"mcp_url": world.mcp_url, "factory_token": "f", "app_token": "a"}}
        )
        orch.submit_order(order)
        await orch._orders["o1"].task
        return cfg, orch._orders["o1"], world
    finally:
        await orch.shutdown()
        llm.stop()
        world.stop()


async def test_what_practice_refuses_goes_back_to_the_builder(tmp_path, monkeypatch):
    answers = [("1 refused", ["The client's practice service refused ledger_pay_invoice"]), ("clean", [])]
    feedback: list = []
    real = orchestrator_module.BuilderStage.implement

    async def implement(self, **kw):
        feedback.append(kw.get("sanitized_gate_feedback"))
        return await real(self, **kw)

    async def check(*_a, **_k):
        return answers.pop(0)

    monkeypatch.setattr(orchestrator_module, "run_practice_check", check)
    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    cfg, tracker, world = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live", tracker.note
    assert feedback == [None, ["The client's practice service refused ledger_pay_invoice"]]
    assert "DEGRADED" not in str(world.build_complete)
    report = next(cfg.gate_reports_dir.glob("*-v1.json")).read_text()
    assert '"practice_check": "clean"' in report and isolation_mode() in report


async def test_a_build_past_its_time_limit_ships_the_safe_fallback(tmp_path, monkeypatch):
    _, tracker, world = await _build(tmp_path, monkeypatch, build_limit_s=0.5)
    assert tracker.state == "live", tracker.note
    assert "build time limit" in str(world.build_complete) and "DEGRADED" in str(world.build_complete)


def test_the_limit_leaves_half_the_run_for_the_shift(tmp_path):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))

    def limit(kind: str, left_s: float | None) -> float:
        ends = None if left_s is None else (datetime.now(timezone.utc) + timedelta(seconds=left_s)).isoformat()
        return orch._build_limit_s(SubmitOrderRequest.model_validate(
            {"order_id": "o", "run_id": "r", "kind": kind, "client_name": "C", "request_text": "t", "virtual_now": NOW,
             "world": {"mcp_url": "m", "factory_token": "f", "app_token": "a", "expires_at": ends}}))

    assert limit("new_product", None) == 2700
    assert limit("new_product", 7200) == 2700
    assert limit("new_product", 1800) == pytest.approx(900, abs=2)
    assert limit("change", 7200) == 1080
    assert limit("new_product", -60) == 2700  # the contract check sends a date in the past


def test_made_up_delivery_names_become_the_contracts_own():
    data = {"delivery_kinds": ["ticket.message_received", "refund.settled", "invoice.submitted"],
            "rules": [{"id": "R1", "description": "On ticket.message_received, read the ticket."}]}
    out = _with_contract_kinds(data, {"helpdesk_reply", "teamchat_request_approval", "kitchen_file_packing_report"})
    assert out["delivery_kinds"] == ["ticket.created", "refund.settled", "invoice.submitted", "approval.decided", "schedule.packing_report"]
    assert out["rules"][0]["description"] == "On ticket.created, read the ticket."
    assert _with_contract_kinds({"delivery_kinds": ["invoice.submitted"]}, {"ledger_pay"})["delivery_kinds"] == ["invoice.submitted"]


def test_openrouter_names_and_cost_field():
    assert estimate_cost("z-ai/glm-5.3:free", 10**6, 10**6) == 0.0
    assert estimate_cost("anthropic/claude-opus-5.5", 1_000_000, 0) == estimate_cost("claude-opus-5-5", 1_000_000, 0) == 4.0
    assert estimate_cost("openai/gpt-6.2-sol", 0, 1_000_000) == runtime_lib._estimate_cost("openai/gpt-6.2-sol", 0, 1_000_000) == 10.0
    assert _billed_cost({"cost": 0.02}, {}) == runtime_lib._billed_cost({"cost": 0.02}, {}) == 0.02
    assert _billed_cost({"cost_usd": 0, "cost": 1}, {}) == 0.0
    assert _billed_cost({}, {}) is None


def test_checks_repositories_are_pushed_with_their_history(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "work")
    repos = RepoManager(cfg)
    assert repos.push_checks() == []
    cfg.git_remote = str(remote)
    checks = cfg.checks_dir / "p1"
    checks.mkdir(parents=True)
    git = ["git", "-C", str(checks), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    subprocess.run([*git, "init", "-q"], check=True)
    for n in (1, 2):
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", f"checks {n}"], check=True)
    assert repos.push_checks() == ["checks/p1"]
    log = subprocess.run(["git", "--git-dir", str(remote), "log", "--format=%s", "checks/p1"], capture_output=True, text=True, check=True).stdout
    assert log.split("\n")[:2] == ["checks 2", "checks 1"]


def test_a_claimed_record_comes_back_as_it_was_written(tmp_path):
    """A generated app compared the two and stopped on its second delivery, because the store added `_claimed_at`."""
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    policy = {"limit": 60}
    assert store.claim_pending_once("policy", policy) == (True, policy)
    assert store.claim_pending_once("policy", {"limit": 50}) == (False, policy)
    assert store.get_pending("policy") == policy and dict(store.list_pending())["policy"] == policy
    store.put_pending("policy", {"limit": 70})  # an update keeps the claim time, so a live claim does not look expired
    assert store.claim_pending_once("policy", policy, ttl_seconds=60) == (False, {"limit": 70})


def test_the_builder_is_told_what_its_own_code_raised(tmp_path, monkeypatch):
    from delivery_harness.gate import app_errors

    log = tmp_path / "errors.jsonl"
    monkeypatch.setenv("APP_ERROR_LOG", str(log))
    source = tmp_path / "rules.py"
    source.write_text("def limit(order):\n    raise ValueError('no policy for order 48213')\n")
    namespace: dict = {}
    exec(compile(source.read_text(), str(source), "exec"), namespace)
    for _ in range(2):
        try:
            namespace["limit"]("o")
        except ValueError as exc:
            runtime_lib.report_handler_error("ticket.created", exc)
    assert app_errors(log) == [
        "Your app failed on `ticket.created`: ValueError: no policy for order N (rules.py:2 in limit), 2 time(s)"
    ]
    assert app_errors(tmp_path / "missing") == []


async def test_a_repair_keeps_the_files_that_need_no_change(tmp_path, monkeypatch):
    """One failing unit test used to make the builder write all four files again."""
    real = StubOpenAIServer._respond
    repaired: list[str] = []

    def respond(self, sys_msg, usr_msg):
        if "reply with the single word UNCHANGED" in sys_msg:
            name = sys_msg.split("Write ONLY `")[1].split("`")[0]
            if name != "test_unit.py":
                return "UNCHANGED"
            repaired.append(name)
        elif "Write ONLY `test_unit.py`" in sys_msg:
            return "```python\ndef test_wrong():\n    assert False\n```"
        return real(self, sys_msg, usr_msg)

    monkeypatch.setattr(StubOpenAIServer, "_respond", respond)
    _, tracker, world = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live", tracker.note
    assert repaired == ["test_unit.py"] and "DEGRADED" not in str(world.build_complete)


async def test_a_build_that_crashes_on_the_practice_copy_goes_back(tmp_path):
    """No malformed call, but the app's own code raises on a real ticket."""
    world = PantryWorld()
    world.start()
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    repos = RepoManager(cfg)
    repo = repos.ensure_product_repo("bb", "Bramble Box")
    (repo / "runtime_lib.py").write_text(Path(runtime_lib.__file__).read_text())
    (repo / "app.py").write_text(APP.replace("TEXT_FIELD: \"hello\"", "'text': t['nope']"))
    sha = repos.commit_all(repo, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="bb", version="v1")
    mold = ProductMold(product_id="bb", version="v1", client_name="C", order_id="o", run_id="r", summary="s", delivery_kinds=["ticket.created"])
    deployer = BlueGreenDeployer(cfg, repos)
    try:
        _, found = await run_practice_check(
            deployer, WorldMCPClient(world.mcp_url, world.factory_token), mold, NOW, product_id="bb", version="v1", commit_sha=sha,
            product_repo_dir=repo, world_mcp_url=world.mcp_url, world_app_token=world.factory_token,
        )
        assert len(found) == 1 and "KeyError: 'nope'" in found[0] and "app.py:" in found[0]
    finally:
        await deployer.shutdown_all()
        world.stop()


def test_saying_approved_is_not_enough(tmp_path):
    store = runtime_lib.StateStore(tmp_path / "s.sqlite")
    world = runtime_lib.ProductWorldClient("http://w", "t", store, approval_limit_usd=150.0)
    world._tool_amount_in_cents = {"payments_refund": True, "payments_request_approval": True}

    def pay(cents: int) -> None:
        world._check_approval_guard("payments_refund", {"amount": cents}, approved_override=True)

    store.note_approval({"approval_id": "a0", "amount": 90000, "decision": "rejected", "approved": False})
    with pytest.raises(runtime_lib.ApprovalGuardError):
        pay(20000)
    store.note_approval({"approval_id": "a1", "amount": 20000, "decision": "approved", "approved": True})
    pay(20000)
    with pytest.raises(runtime_lib.ApprovalGuardError):
        pay(20001)
    ticket = runtime_lib.DeliverPayload(request_id="r1", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": "T-1"})
    store.first_limit("T-1", 250.0)  # it came in while the earlier version was live
    world.begin_request(ticket)
    pay(25000)
    world._check_approval_guard("payments_refund", {"amount": 25000}, approved_override=False)  # it needed no approval then
    world.begin_request(ticket.model_copy(update={"payload": {"ticket_id": "T-2"}}))
    with pytest.raises(runtime_lib.ApprovalGuardError):
        pay(25000)
    with pytest.raises(runtime_lib.ApprovalGuardError):
        world._check_approval_guard("payments_refund", {"amount": 25000}, approved_override=False)


async def test_a_stage_cut_off_by_the_time_limit_is_still_in_the_ledger(tmp_path, monkeypatch):
    async def hang(self, **_kw):
        await asyncio.sleep(30)

    monkeypatch.setattr(MeteredLLMClient, "_call_openai", hang)
    cfg, _, _ = await _build(tmp_path, monkeypatch, build_limit_s=1.5)
    rows = [json.loads(line) for line in (cfg.ledger_dir / "stages.jsonl").read_text().splitlines()]
    cut = [r for r in rows if "stopped at the time limit" in r["notes"]]
    assert cut and cut[0]["outcome"] == "failed" and cut[0]["cost_usd"] > 0


async def test_a_failed_upstream_model_is_retried(tmp_path, monkeypatch):
    """OpenRouter answers HTTP 200 with an `error` and no choices when the model behind it fails."""
    answers = [{"error": {"code": 502, "message": "upstream"}}, {"choices": [{"message": {"content": "hi"}}], "usage": {"cost": 0.0}}]
    sent: list[dict] = []

    async def post(self, url, *, json, headers):
        sent.append(json)
        return httpx.Response(200, json=answers.pop(0), request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("HARNESS_REASONING_EFFORT", "low,deepseek=none")
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    route = replace(cfg.routes["implement"], provider="openai", model="z-ai/glm-5.3:free")
    res = await MeteredLLMClient(cfg).complete(route=route, system="s", user="u")
    assert res.text == "hi" and len(sent) == 2 and sent[0]["reasoning"] == {"effort": "low"}
    assert reasoning_effort("low,deepseek=none", "deepseek/deepseek-v4.1") == "none" and reasoning_effort("", "m") == ""


async def test_an_inherited_source_covers_only_the_figures_it_was_cited_for(tmp_path):
    def rule(rid, text, source="rosa v1:Q2"):
        return {"id": rid, "title": "Limit", "description": text, "source": source, "reason": "asked", "is_default": False}

    class LLM:
        async def complete(self, **_kw):
            rules = [rule("R1", "approval above $60"), rule("R2", "approval above $50"), rule("R3", "approval above $75")]
            return LLMResponse(text=json.dumps({"summary": "s", "delivery_kinds": ["ticket.created"], "rules": rules, "decisions": []}),
                               provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    before = ProductMold(product_id="p", version="v1", client_name="C", order_id="o1", run_id="r", summary="s", rules=[rule("R1", "approval above $60")])
    order = SubmitOrderRequest.model_validate({
        "order_id": "o2", "run_id": "r", "kind": "change", "client_name": "C", "request_text": "Approval from $50 now.", "virtual_now": NOW,
        "world": {"mcp_url": "http://127.0.0.1:1", "factory_token": "f", "app_token": "a"}})
    mold = await DiscoveryStage(cfg, LLM(), None)._synthesize_mold_llm(
        route=cfg.routes["discover"], order=order, product_id="p", version="v2", view_data={}, resources_text={}, sample_outputs={},
        service_tools=[], turns=[], previous_mold=before, conv_rel="c.json")
    assert [r.source for r in mold.rules] == ["rosa v1:Q2", "change_request", "default"]


async def test_a_gated_build_with_a_failing_unit_test_is_kept_but_tried_again(tmp_path, monkeypatch):
    feedback: list = []
    real = orchestrator_module.BuilderStage.implement

    async def implement(self, **kw):
        feedback.append(kw.get("sanitized_gate_feedback"))
        if len(feedback) > 1:
            raise RuntimeError("no better build")
        sha = await real(self, **kw)
        self.last_verify_errors = ["Builder unit tests failed:\ntest_x"]
        return sha

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", implement)
    cfg, tracker, world = await _build(tmp_path, monkeypatch)
    assert tracker.state == "live" and "DEGRADED" not in str(world.build_complete), tracker.note
    assert feedback[1] == ["Builder unit tests failed:\ntest_x"]
    assert "test_x" in next(cfg.gate_reports_dir.glob("*-v1.json")).read_text()


def test_a_model_the_key_may_not_use_counts_as_missing():
    assert MODEL_MISSING.search("key not allowed to access model. This key can only access models=['x']")
    assert MODEL_MISSING.search("You do not have access to the model gpt-4o")
    assert not MODEL_MISSING.search("Invalid API key") and not MODEL_MISSING.search("max_tokens too large for model")


def test_the_examiner_sees_what_its_own_check_saw_and_the_builder_does_not(tmp_path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    gate = ReleaseGate(cfg, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), RepoManager(cfg))
    checks = tmp_path / "c"
    checks.mkdir()
    (checks / "test_holdout.py").write_text("def test_count():\n    assert 11 == 9\n")
    told_builder = gate._run_pytest(checks_dir=checks, candidate_dir=checks)[5]
    assert "assert 11 == 9" in gate._failed_detail[0] and "test_count" in gate._failed_detail[0]
    assert "11" not in str(told_builder) and "test_count" not in str(told_builder)


def test_a_clause_that_pays_without_a_figure_is_asked_about():
    questions = _clauses_without_amount(POLICY, ["A box that arrives a day or more late gets a $10 credit."])
    assert questions == ["How much is the credit for missing ingredient?"]  # B2 was answered, B3 is a full refund


async def test_a_rate_limited_model_gives_way_to_the_default_one(tmp_path, monkeypatch):
    sent: list[str] = []

    async def post(self, url, *, json, headers):
        sent.append(json["model"])
        limited = json["model"] == "busy"
        return httpx.Response(429 if limited else 200, json={"choices": [{"message": {"content": "hi"}}]}, request=httpx.Request("POST", url))

    async def no_wait(_s):
        return None

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("delivery_harness.llm.asyncio.sleep", no_wait)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("HARNESS_OPENAI_MODEL", "spare")
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    res = await MeteredLLMClient(cfg).complete(route=replace(cfg.routes["implement"], provider="openai", model="busy"), system="s", user="u")
    assert res.model == "spare" and sent == ["busy"] * 3 + ["spare"]


@pytest.mark.parametrize("within", [llm_module._within, runtime_lib._within])
async def test_a_gateway_that_sends_filler_still_meets_the_time_limit(within):
    async def dribble(reader, writer):
        await reader.read(100)
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n")
        while True:
            writer.write(b" ")
            await writer.drain()
            await asyncio.sleep(0.05)

    server = await asyncio.start_server(dribble, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with httpx.AsyncClient(timeout=0.3) as client:
        with pytest.raises(httpx.ReadTimeout):
            await asyncio.wait_for(within(0.5, client.post(f"http://127.0.0.1:{port}/")), timeout=3)
    server.close()


def test_checks_that_use_a_missing_fixture_are_sent_back(tmp_path):
    validate = ExaminerStage._validate_holdout_sync
    good = "import pytest\n@pytest.fixture\ndef world():\n    raise RuntimeError('not run')\ndef test_a(world):\n    pass\n"
    assert validate(tmp_path, good) == (["test_a"], "")
    assert validate(tmp_path, "def test_a(world):\n    pass\n")[1] == "fixture 'world' not found"


async def test_an_idempotency_key_among_the_arguments_counts(tmp_path, monkeypatch):
    world = runtime_lib.ProductWorldClient("http://w", "t", runtime_lib.StateStore(tmp_path / "s.sqlite"))
    sent: list[dict] = []

    async def rpc(method, params):
        sent.append(params["arguments"])
        return {"structuredContent": {"ok": True}}

    async def ready():
        return None

    monkeypatch.setattr(world, "_rpc", rpc)
    monkeypatch.setattr(world, "ensure_initialized", ready)
    for _ in range(2):
        await world.call_tool("helpdesk_reply", {"ticket_id": "T1", "text": "hi", "idempotency_key": "k"})
    assert sent == [{"ticket_id": "T1", "text": "hi", "idempotency_key": "k"}]  # the repeat came from the app's own memory
    with pytest.raises(ValueError):
        await world.call_tool("helpdesk_reply", {"ticket_id": "T1", "text": "hi"})
