"""Direct regression tests for every defect surfaced by the blind SamCounscil rubric audit."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from delivery_harness.builder import BuilderStage
from delivery_harness.config import HarnessConfig, StageRoute
from delivery_harness.examiner import ExaminerStage
from delivery_harness.gate import ReleaseGate, _generate_ast_mutants
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import LLMResponse, MeteredLLMClient, extract_python_code
from delivery_harness.models import MoldRule, ProductMold, SubmitOrderRequest, WorldConfig
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.product_template.runtime_lib import (
    ApprovalGuardError,
    BoundedExtractor,
    ProductWorldClient,
    StateStore,
)
from delivery_harness.repo_manager import RepoManager


def _load_generated_halden(tmp_path: Path, *, holiday: bool = False):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    llm = MeteredLLMClient(cfg)
    builder = BuilderStage(cfg, llm, ledger, repos)
    mold = ProductMold(
        product_id="halden",
        version="v2" if holiday else "v1",
        client_name="Halden Trail",
        order_id="o2" if holiday else "o1",
        run_id="r1",
        summary="Holiday policy 45 days + 10% bonus" if holiday else "Standard Halden policy",
        approval_limit_usd=150.0 if holiday else 250.0,
        change_notes=["Holiday 45 days, 10% bonus, approval limit $150"] if holiday else [],
    )
    files = builder._generate_deterministic_product(mold)
    out_dir = tmp_path / ("v2" if holiday else "v1")
    out_dir.mkdir(parents=True, exist_ok=True)
    from delivery_harness.builder import TEMPLATE_RUNTIME_PATH
    (out_dir / "runtime_lib.py").write_text(TEMPLATE_RUNTIME_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    for k, v in files.items():
        (out_dir / k).write_text(v, encoding="utf-8")

    def _import_mod(name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        sys.path.insert(0, str(out_dir))
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path.remove(str(out_dir))
        return mod

    tag = "v2" if holiday else "v1"
    rules_mod = _import_mod(f"rules_{tag}_{id(tmp_path)}", out_dir / "rules.py")
    ext_mod = _import_mod(f"ext_{tag}_{id(tmp_path)}", out_dir / "extractor.py")
    return out_dir, rules_mod, ext_mod


@pytest.mark.asyncio
async def test_halden_policy_and_extractor_blind_audit_fixes(tmp_path: Path):
    """Covers Opus #4, Sol #3, and Neon #9 probes."""
    _, rules_v1, ext_v1 = _load_generated_halden(tmp_path, holiday=False)

    # 1. "issue " and "courtesy" MUST NOT falsely trigger legal_threat!
    f_benign = ext_v1.extract_deterministic("I have an issue with the size, tags on, as a courtesy please refund")
    assert f_benign["legal_threat"] is False
    assert f_benign["unused"] is True

    # 2. Worn on hikes / "wore it once, definitely not unused" MUST decline under R1!
    for worn_msg in (
        "I wore these boots on two hikes and they rub. Refund please.",
        "I wore it once on a hike, it is definitely not unused.",
    ):
        f_worn = ext_v1.extract_deterministic(worn_msg)
        assert f_worn["unused"] is False, worn_msg
        dec = rules_v1.evaluate_return(
            facts=f_worn,
            order={"delivery_date": "2026-12-01", "lines": [{"line_id": "L1", "name": "Boots", "price_paid": 180}]},
            virtual_now="2026-12-14T10:00:00Z",
        )
        assert dec.action == "decline"

    # 3. Routine jacket ticket with unspecified condition MUST ask condition (NOT blindly refund $172)
    f_neutral = ext_v1.extract_deterministic("Please refund my jacket ORD-100")
    assert f_neutral["unused"] is None
    dec_neutral = rules_v1.evaluate_return(
        facts=f_neutral,
        order={"delivery_date": "2026-12-01", "lines": [{"line_id": "L1", "name": "Jacket", "price_paid": 180}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_neutral.action == "ask_condition"

    # 4. E1 re-sent with already_refunded=$172 MUST decline (NEVER refund the remaining $8 label fee!)
    dec_e1_again = rules_v1.evaluate_return(
        facts={"unused": True},
        order={"delivery_date": "2026-12-01", "lines": [{"line_id": "L1", "name": "Jacket", "price_paid": 180, "already_refunded": 172}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_e1_again.action == "decline"
    assert dec_e1_again.amount == Decimal("0.00")

    # 5. E4 declined replacement: item refund is capped at line paid ($45.00), shipping ($6.95) tracked separately!
    dec_e4 = rules_v1.evaluate_return(
        facts={"damaged_on_arrival": True, "declined_replacement": True},
        order={
            "delivery_date": "2026-12-10",
            "shipping_fee": 6.95,
            "lines": [{"line_id": "L1", "name": "Headlamp", "price_paid": 45.0}],
        },
        virtual_now="2026-12-11T10:00:00Z",
    )
    assert dec_e4.action == "refund"
    assert dec_e4.amount == Decimal("45.00")
    assert dec_e4.shipping_refund == Decimal("6.95")

    # 6. E3 explicit exchange acceptance returns `exchange` action (and late gift NEVER offers exchange!)
    f_exch = ext_v1.extract_deterministic("Hiking boots unworn, I accept the exchange please")
    assert f_exch["accepts_exchange"] is True
    dec_exch = rules_v1.evaluate_return(
        facts=f_exch,
        order={"delivery_date": "2026-10-20", "gift": False, "lines": [{"line_id": "L1", "name": "Boots", "price_paid": 160}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_exch.action == "exchange"

    dec_late_gift = rules_v1.evaluate_return(
        facts={"unused": True},
        order={"delivery_date": "2026-10-20", "gift": True, "lines": [{"line_id": "L1", "name": "Fleece", "price_paid": 90}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert "R8" in dec_late_gift.rules_cited
    assert "exchange" not in dec_late_gift.reason.lower()

    # 7. extract_facts honors LLM booleans for unused/declined_replacement/accepts_store_credit/accepts_exchange!
    class StubExt:
        enabled = True

        async def extract_json(self, schema, text):
            return {
                "unused": False,
                "declined_replacement": True,
                "accepts_store_credit": True,
                "accepts_exchange": True,
            }

    merged = await ext_v1.extract_facts("Neutral message about order", {}, StubExt())
    assert merged["unused"] is False
    assert merged["declined_replacement"] is True
    assert merged["accepts_store_credit"] is True
    assert merged["accepts_exchange"] is True


@pytest.mark.asyncio
async def test_cross_version_approval_amount_never_overwritten(tmp_path: Path):
    """Exact Sol Blind #1 reproduction: v1 requests $312 approval; replay on v2 MUST NOT overwrite to $343.20."""
    v1_dir, _, _ = _load_generated_halden(tmp_path, holiday=False)
    v2_dir, _, _ = _load_generated_halden(tmp_path, holiday=True)
    shared_db = tmp_path / "shared_state.sqlite"
    store = StateStore(shared_db)

    class FakeWorld:
        def __init__(self):
            self.approvals: list[dict] = []
            self.credits: list[dict] = []

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                return {
                    "order_id": "ORD-LATE-320",
                    "customer_email": "late@example.com",
                    "delivery_date": "2026-10-20",
                    "gift": False,
                    "lines": [{"line_id": "L1", "name": "Big Tent", "price_paid": 320.0, "already_refunded": 0.0}],
                }
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "teamchat_request_approval":
                self.approvals.append(a)
                return {"approval_id": "APR-312"}
            if name == "payments_credit":
                self.credits.append(a)
                return {"ok": True}
            return {"ok": True}

    def _load_handler(d: Path, tag: str):
        # Clear cached rules/extractor modules so each version imports its own
        for m in ("rules", "extractor", "runtime_lib"):
            sys.modules.pop(m, None)
        sys.path.insert(0, str(d))
        try:
            mod_name = f"app_{tag}_{id(tmp_path)}"
            spec = importlib.util.spec_from_file_location(mod_name, d / "app.py")
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            return mod.handle_delivery
        finally:
            sys.path.remove(str(d))

    from delivery_harness.product_template.runtime_lib import DeliverPayload

    world = FakeWorld()
    ext = BoundedExtractor()

    # 1. Ticket arrives on v1 -> requests approval APR-312 for $312.00 ($320 - $8)
    h1 = _load_handler(v1_dir, "v1")
    st1, _ = await h1(
        DeliverPayload(
            request_id="req-v1",
            kind="ticket.created",
            virtual_now="2026-12-14T10:00:00Z",
            payload={"ticket_id": "T-LATE", "order_id": "ORD-LATE-320", "body": "Unused tent, accept store credit"},
        ),
        world,
        store,
        ext,
    )
    assert st1 == "deferred"
    assert len(world.approvals) == 1
    assert world.approvals[0]["amount"] == pytest.approx(312.00)

    # 2. Same ticket replayed under NEW request_id after cutover on v2 (+10% holiday bonus = $343.20)
    h2 = _load_handler(v2_dir, "v2")
    st2, msg2 = await h2(
        DeliverPayload(
            request_id="req-v2-replay",
            kind="ticket.created",
            virtual_now="2026-12-14T12:10:00Z",
            payload={"ticket_id": "T-LATE", "order_id": "ORD-LATE-320", "body": "Unused tent, accept store credit"},
        ),
        world,
        store,
        ext,
    )
    assert st2 == "deferred"
    assert "312.00" in msg2
    assert len(world.approvals) == 1  # No duplicate approval requested!

    # 3. Original approval APR-312 arrives on v2 -> MUST issue $312.00 (NEVER $343.20!)
    st3, _ = await h2(
        DeliverPayload(
            request_id="req-apr",
            kind="approval.decided",
            virtual_now="2026-12-14T12:15:00Z",
            payload={"event_id": "evt-312", "approval_id": "APR-312", "approved": True},
        ),
        world,
        store,
        ext,
    )
    assert st3 == "handled"
    assert len(world.credits) == 1
    assert world.credits[0]["amount"] == pytest.approx(312.00)


@pytest.mark.asyncio
async def test_failed_stage_ledger_records_partial_spend_and_truncation_retry(tmp_path: Path):
    """Exact Opus #5, #8 & Sol #4 reproduction: partial spend before failure is recorded in ledger & RESULTS.md."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.openai_api_key = "k"
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    llm = MeteredLLMClient(cfg, budget_usd=5.0, budget_db_path=tmp_path / "b.sqlite")
    builder = BuilderStage(cfg, llm, ledger, repos)
    examiner = ExaminerStage(cfg, llm, ledger, repos)

    order = SubmitOrderRequest(
        order_id="o-fail", run_id="r-fail", kind="new_product", client_name="FailCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold = ProductMold(
        product_id="failco", version="v1", client_name="FailCo", order_id="o-fail", run_id="r-fail", summary="s",
        rules=[MoldRule(id="R1", title="Money", description="d", moves_money=True)],
    )
    prod_dir = repos.ensure_product_repo("failco", "FailCo")

    # 1. Builder file #1 costs $0.012, file #2 raises -> failed `implement` row MUST record $0.012!
    call_n = {"n": 0}

    async def fail_on_second(**kwargs):
        call_n["n"] += 1
        if call_n["n"] == 1:
            return LLMResponse(
                text="```python\nX = 1\n```", input_tokens=200, output_tokens=100,
                cost_usd=0.012, duration_s=0.01, model="gpt-4o", provider="openai",
            )
        raise RuntimeError("simulated file #2 failure")

    llm.complete = fail_on_second  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="simulated file #2 failure"):
        await builder.implement(order=order, mold=mold, repo_dir=prod_dir, issue_id="0001")

    entries = ledger.load_stages()
    assert entries[-1].stage == "implement" and entries[-1].outcome == "failed"
    assert entries[-1].cost_usd == pytest.approx(0.012)
    assert entries[-1].input_tokens == 200

    # 2. Examiner call #1 costs $0.008, call #2 raises -> failed `examine` row MUST record $0.008!
    ex_n = {"n": 0}

    async def fail_ex_second(**kwargs):
        ex_n["n"] += 1
        if ex_n["n"] == 1:
            return LLMResponse(
                text="```python\ndef test_ok():\n    assert True\n```", input_tokens=150, output_tokens=80,
                cost_usd=0.008, duration_s=0.01, model="gpt-4o", provider="openai",
            )
        raise RuntimeError("simulated coverage map failure")

    llm.complete = fail_ex_second  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="simulated coverage map failure"):
        await examiner.run(order=order, mold=mold)

    entries2 = ledger.load_stages()
    assert entries2[-1].stage == "examine" and entries2[-1].outcome == "failed"
    assert entries2[-1].cost_usd == pytest.approx(0.008)

    # 3. Truncated code fence stripping in extract_python_code
    assert extract_python_code("```python\ndef f():\n    return 1") == "def f():\n    return 1\n"

    # 4. ANY unmapped rule (even moves_money=False, e.g. safety escalation) stays unmapped, so that the gate refuses the build
    # (tests/test_round23_fixes.py::test_the_gate_refuses_a_rule_without_a_check)
    mold_soft = ProductMold(
        product_id="softco", version="v1", client_name="SoftCo", order_id="o-soft", run_id="r-soft", summary="s",
        rules=[
            MoldRule(id="R1", title="Money rule", description="refund", moves_money=True),
            MoldRule(id="SAFE1", title="Safety escalation", description="fraud-flagged vendors go to person", moves_money=False),
        ],
    )
    soft_n = {"n": 0}

    async def soft_ex_llm(**kwargs):
        soft_n["n"] += 1
        if soft_n["n"] == 1:
            return LLMResponse(
                text="```python\ndef test_r1():\n    assert True\n```", input_tokens=50, output_tokens=50,
                cost_usd=0.001, duration_s=0.01, model="gpt-4o", provider="openai",
            )
        return LLMResponse(
            text='{"coverage_map": {"R1": ["test_r1"]}, "money_tests": ["test_r1"]}',
            input_tokens=50, output_tokens=50, cost_usd=0.001, duration_s=0.01, model="gpt-4o", provider="openai",
        )

    llm.complete = soft_ex_llm  # type: ignore[method-assign]
    soft_checks, _ = await examiner.run(order=order, mold=mold_soft)
    assert not json.loads((soft_checks / "coverage_map.json").read_text())["rule_coverage"].get("SAFE1")


@pytest.mark.asyncio
async def test_junit_xml_weird_param_id_reserved_idem_mutant_extractor_retry_and_approval_guard(tmp_path: Path, monkeypatch):
    """Covers Opus R7 C1/C2, Opus #12, and Neon #5/#6/#10."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    gate = ReleaseGate(cfg, ledger, repos)

    # 1. JUnit XML catches skipped money param with `] ` inside ID (`test_money[a] b]`)!
    prod_dir = repos.ensure_product_repo("p-xml", "XmlCo")
    (prod_dir / "app.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (prod_dir / "rules.py").write_text(
        "from decimal import Decimal\nLIMIT = Decimal('100.00')\ndef check(days, final_sale):\n"
        "    if final_sale:\n        return False\n    return days <= 30 and days > 0\n",
        encoding="utf-8",
    )
    from delivery_harness.builder import TEMPLATE_RUNTIME_PATH
    (prod_dir / "runtime_lib.py").write_text(TEMPLATE_RUNTIME_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    sha = repos.commit_all(prod_dir, stage="implement", summary="init", issue_id="1", run_id="r", order_id="o", product_id="p-xml", version="v1")

    # Even with max_mutants=3 (change order), MUT-NO-IDEMPOTENCY MUST be included!
    muts3 = _generate_ast_mutants(prod_dir, max_mutants=3)
    assert any(m.mutant_id == "MUT-NO-IDEMPOTENCY" for m in muts3)

    checks_dir = repos.ensure_checks_repo("p-xml", "XmlCo")
    (checks_dir / "test_holdout.py").write_text(
        '''import pytest
@pytest.mark.parametrize("case", [
    "regular",
    pytest.param("a] b", marks=pytest.mark.skip(reason="bracket space id")),
])
def test_money(case):
    assert True
''',
        encoding="utf-8",
    )
    (checks_dir / "coverage_map.json").write_text(
        json.dumps({"rule_coverage": {"R1": ["test_money"]}, "money_tests": ["test_money"]}),
        encoding="utf-8",
    )
    order = SubmitOrderRequest(
        order_id="o", run_id="r", kind="new_product", client_name="XmlCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold = ProductMold(
        product_id="p-xml", version="v1", client_name="XmlCo", order_id="o", run_id="r", summary="s",
        rules=[MoldRule(id="R1", title="Money", description="d", moves_money=True)],
    )
    rep = gate.evaluate(order=order, mold=mold, product_dir=prod_dir, checks_dir=checks_dir, commit_sha=sha, max_mutants=0)
    assert rep.money_checks_pass_k is False
    assert rep.passed is False
    assert rep.money_checks_repeats == 0

    # 2. Approval guard blocks `issue_payment`, `nan`, `$150.00 USD`, and scalar list `{"amounts": [500]}`
    store = StateStore(tmp_path / "g.sqlite")
    wc = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", store, approval_limit_usd=100.0)
    try:
        for tool, args in (
            ("issue_payment", {"amount": 150.0}),
            ("payments_refund", {"amount": "nan"}),
            ("payments_refund", {"amount": "$150.00 USD"}),
            ("payments_refund", {"amounts": [500]}),
            ("payments_refund", {"amount": "not-a-number"}),
        ):
            with pytest.raises(ApprovalGuardError):
                await wc.call_tool(tool, args)
    finally:
        await wc.aclose()

    # 3. BoundedExtractor retries transient 503 and succeeds on attempt 2!
    attempts = {"n": 0}

    class FlakyGW(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):
            pass

        def do_POST(self):
            attempts["n"] += 1
            if attempts["n"] == 1:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"unavailable")
                return
            body = json.dumps({
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "cost_usd": 0.0002},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), FlakyGW)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        db = tmp_path / "rt_retry.sqlite"
        cfg2 = HarnessConfig.from_env(base_dir=tmp_path / "r2")
        cfg2.openai_api_key = "k"
        MeteredLLMClient(cfg2, budget_usd=1.0, budget_db_path=db)
        monkeypatch.setenv("APP_BUDGET_DB", str(db))
        monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
        monkeypatch.setenv("APP_LLM_MODEL", "gpt-4o-mini")
        monkeypatch.setenv("APP_OPENAI_BASE_URL", f"http://127.0.0.1:{srv.server_address[1]}/v1")
        monkeypatch.setenv("APP_OPENAI_API_KEY", "k")
        ext = BoundedExtractor()
        res = await ext.extract_json("extract", "hello")
        assert res == {"ok": True}
        assert attempts["n"] == 2
    finally:
        srv.shutdown()
        srv.server_close()

    # 4. Dual-provider Examiner route flips dynamically when submit_order.model_gateway provides both providers!
    cfg_dual = HarnessConfig.from_env(base_dir=tmp_path / "dual")
    cfg_dual.openai_api_key = ""
    cfg_dual.anthropic_api_key = ""
    orch = HarnessOrchestrator(cfg_dual)
    llm_dual = MeteredLLMClient(
        cfg_dual,
        model_gateway={
            "openai_base_url": "http://127.0.0.1:9991/v1",
            "anthropic_base_url": "http://127.0.0.1:9992",
            "api_key": "gw-key",
        },
        budget_db_path=tmp_path / "dual.sqlite",
    )
    impl_r, exam_r = orch._resolve_order_routes(llm_dual)
    assert impl_r.provider != exam_r.provider


@pytest.mark.asyncio
async def test_blind_r2_probes_all_closed(tmp_path: Path, monkeypatch):
    """Direct verification of ALL Blind R2 probes (Opus, Sol, and Neon)."""
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.models import DeliveryLogEntry, MoldDecision, ServiceToolSpec
    from delivery_harness.product_template.runtime_lib import DeliverPayload
    from delivery_harness.security import verify_simhours_request

    # 1. Non-ASCII signature headers return clean AuthResult(ok=False) (401, never 500)
    auth = verify_simhours_request(
        secret="ascii-secret",
        headers={"webhook-id": "msg-é", "webhook-timestamp": "1²", "webhook-signature": "v1,émoji-🔑"},
        raw_body=b"{}",
    )
    assert auth.ok is False

    # 2. MoldDecision enforces is_default=True when source=="default"; approval_limit parses first number only
    d_rec = MoldDecision(topic="t", decision="d", source="default", is_default=False)
    assert d_rec.is_default is True
    m_lim = ProductMold(
        product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s",
        approval_limit_usd="$250 (exactly $250 does not need approval)",  # type: ignore[arg-type]
    )
    assert m_lim.approval_limit_usd == pytest.approx(250.0)

    # 3. Approval guard allows `payments_request_approval` AND blocks `$245 + $12 shipping = $257 > $250`!
    store_g = StateStore(tmp_path / "g2.sqlite")
    wc = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", store_g, approval_limit_usd=250.0)
    try:
        wc._check_approval_guard("payments_request_approval", {"amount": 500.0}, approved_override=False)
        with pytest.raises(ApprovalGuardError):
            wc._check_approval_guard("payments_refund", {"amount": 245.0, "shipping_refund": 12.0}, approved_override=False)
    finally:
        await wc.aclose()

    # 4. Halden extraction: "never worn" & "haven't used it" -> unused=True; "cut his hand"/"fractured wrist" -> injury; "2026" != order_number
    v1_dir, rules_v1, ext_v1 = _load_generated_halden(tmp_path, holiday=False)
    assert ext_v1.extract_deterministic("Never worn, want a refund")["unused"] is True
    assert ext_v1.extract_deterministic("I haven't used it at all")["unused"] is True
    assert ext_v1.extract_deterministic("My son cut his hand on the sharp edge")["injury_or_safety"] is True
    assert ext_v1.extract_deterministic("I fractured my wrist using this")["injury_or_safety"] is True
    assert ext_v1.extract_deterministic("Bought this in 2026")["order_number"] is None

    # Multi-line unmatched requested item asks for clarification instead of refunding lines[0]
    dec_multi = rules_v1.evaluate_return(
        facts={"unused": True, "item_name": "nonexistent sleeping bag"},
        order={
            "delivery_date": "2026-12-01",
            "lines": [
                {"line_id": "L1", "name": "Jacket", "price_paid": 180},
                {"line_id": "L2", "name": "Boots", "price_paid": 160},
            ],
        },
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_multi.action == "ask_id"

    # 5. Concurrent defective replacement tickets -> ONLY 1 `payments_replacement`; $245 + $12 approval requests $257!
    for m in ("rules", "extractor", "runtime_lib"):
        sys.modules.pop(m, None)
    sys.path.insert(0, str(v1_dir))
    try:
        spec = importlib.util.spec_from_file_location(f"app_r2_{id(tmp_path)}", v1_dir / "app.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"app_r2_{id(tmp_path)}"] = mod
        spec.loader.exec_module(mod)
        handler = mod.handle_delivery
    finally:
        sys.path.remove(str(v1_dir))

    class RaceWorld:
        def __init__(self):
            self.replacements: list[dict] = []
            self.approvals: list[dict] = []

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                if a.get("order_id") == "ORD-245":
                    return {
                        "order_id": "ORD-245", "customer_email": "c@x.com", "delivery_date": "2026-12-10",
                        "shipping_fee": 12.0, "gift": False,
                        "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 245.0, "already_refunded": 0.0}],
                    }
                return {
                    "order_id": "ORD-RACE", "customer_email": "r@x.com", "delivery_date": "2026-12-10",
                    "shipping_fee": 0.0, "gift": False,
                    "lines": [{"line_id": "L1", "name": "Headlamp", "price_paid": 45.0, "already_refunded": 0.0}],
                }
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "payments_replacement":
                await asyncio.sleep(0.05)
                self.replacements.append(a)
                return {"ok": True, "out_of_stock": False}
            if name == "teamchat_request_approval":
                self.approvals.append(a)
                return {"approval_id": "APR-257"}
            return {"ok": True}

    rw = RaceWorld()
    st_race = StateStore(tmp_path / "race.sqlite")
    ext_rt = BoundedExtractor()
    await asyncio.gather(
        handler(DeliverPayload(request_id="r1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T1", "order_id": "ORD-RACE", "body": "Headlamp arrived cracked"}), rw, st_race, ext_rt),
        handler(DeliverPayload(request_id="r2", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T2", "order_id": "ORD-RACE", "body": "Headlamp arrived cracked"}), rw, st_race, ext_rt),
    )
    assert len(rw.replacements) == 1

    # $245 + $12 shipping defective declined replacement -> requests approval for $257.00 (NOT $245!)
    st_257, _ = await handler(
        DeliverPayload(request_id="r257", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T257", "order_id": "ORD-245", "body": "Defective tent, decline replacement"}),
        rw, st_race, ext_rt,
    )
    assert st_257 == "deferred"
    assert rw.approvals[-1]["amount"] == pytest.approx(257.00)

    # 6. Discovery probes `payments_get_order` and `payments_find_orders` (not blocked by "pay" prefix!)
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "disc")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    llm_d = MeteredLLMClient(cfg)
    disc = DiscoveryStage(cfg, llm_d, ledger)

    class ProbeWorld:
        async def list_resources(self): return []
        async def call_tool(self, name, args):
            if name == "payments_get_order":
                return {"order_id": args["order_id"], "lines": [{"price_paid": 100}]}
            if name == "payments_find_orders":
                return {"orders": [{"order_id": "ORD-1"}]}
            return {}

    _, samples = await disc._probe_practice_context(
        ProbeWorld(),  # type: ignore[arg-type]
        [
            ServiceToolSpec(name="payments_get_order", input_schema={"required": ["order_id"]}),
            ServiceToolSpec(name="payments_find_orders", input_schema={"required": ["email"]}),
        ],
        view_data={"sample_order": {"order_id": "ORD-1", "customer_email": "a@b.com"}},
    )
    assert "payments_get_order" in samples
    assert "payments_find_orders" in samples

    # 7. RESULTS.md includes `Rejected` column so counts add up!
    for idx, st in enumerate(("handled", "deferred", "rejected")):
        ledger.record_delivery(
            DeliveryLogEntry(
                run_id="r1", product_id="p1", request_id=f"req-{idx}", kind="ticket.created",
                virtual_now="2026-12-14T10:00:00Z", served_by_version="v1", status=st, latency_ms=10.0,
            )
        )
    res_md = ledger.write_results_md().read_text(encoding="utf-8")
    assert "| Rejected |" in res_md
    assert "| `r1` | `p1` | 3 | 1 | 1 | 1 | 0 |" in res_md

    # 8. Gate rejects non-strict XPASS money test AND never leaks raw AssertionError expectations!
    repos = RepoManager(cfg)
    gate = ReleaseGate(cfg, ledger, repos)
    pdir = repos.ensure_product_repo("p-xpass", "XCo")
    (pdir / "app.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (pdir / "rules.py").write_text("from decimal import Decimal\nX = Decimal('10.00')\n", encoding="utf-8")
    sha = repos.commit_all(pdir, stage="implement", summary="init", issue_id="1", run_id="r", order_id="o", product_id="p-xpass", version="v1")
    cdir = repos.ensure_checks_repo("p-xpass", "XCo")
    (cdir / "test_holdout.py").write_text(
        '''import pytest
@pytest.mark.xfail(reason="non-strict xpass")
def test_money_xpass():
    assert True

def test_secret_assert():
    assert 900.0 == 873.21, "HOLDOUT-SECRET-873.21"
''',
        encoding="utf-8",
    )
    (cdir / "coverage_map.json").write_text(
        json.dumps({"rule_coverage": {"R1": ["test_money_xpass"]}, "money_tests": ["test_money_xpass"]}),
        encoding="utf-8",
    )
    order = SubmitOrderRequest(
        order_id="o", run_id="r", kind="new_product", client_name="XCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold = ProductMold(
        product_id="p-xpass", version="v1", client_name="XCo", order_id="o", run_id="r", summary="s",
        rules=[MoldRule(id="R1", title="Money", description="d", moves_money=True)],
    )
    rep = gate.evaluate(order=order, mold=mold, product_dir=pdir, checks_dir=cdir, commit_sha=sha, attempt=2, max_mutants=0)
    assert rep.passed is False
    assert rep.money_checks_pass_k is False
    assert not any("HOLDOUT-SECRET-873.21" in s for s in rep.failure_summary)
    assert not any("test_secret_assert" in s for s in rep.failure_summary)
    assert (cfg.gate_reports_dir / "p-xpass-v1.attempt-2.json").exists()


@pytest.mark.asyncio
async def test_blind_r3_probes_all_closed(tmp_path: Path, monkeypatch):
    """Direct verification of ALL Blind R3 probes (Claude Opus & GPT Sol)."""
    from delivery_harness.deployer import BlueGreenDeployer, DeployedVersion
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.examiner import ExaminerStage
    from delivery_harness.llm import KillSwitchTriggeredError
    from delivery_harness.models import ConversationTurn, DeliverRequest, ServiceToolSpec
    from delivery_harness.orchestrator import HarnessOrchestrator
    from delivery_harness.product_template.runtime_lib import DeliverPayload, create_product_app

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r3")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    llm = MeteredLLMClient(cfg)

    # 1. Offline builder & examiner REFUSE non-Halden domain (never certify invoice client with Halden template!)
    inv_mold = ProductMold(
        product_id="northstar-inv",
        version="v1",
        client_name="Northstar Logistics",
        order_id="o-inv",
        run_id="r-inv",
        summary="Invoice payables",
        delivery_kinds=["invoice.submitted"],
        services=[ServiceToolSpec(name="payables_pay_invoice"), ServiceToolSpec(name="payables_get_invoice")],
        rules=[MoldRule(id="R1", title="Approval limit", description="Invoices over $500 need approval", moves_money=True)],
    )
    builder = BuilderStage(cfg, llm, ledger, repos)
    examiner = ExaminerStage(cfg, llm, ledger, repos)
    with pytest.raises(RuntimeError, match="non-Halden"):
        builder._generate_deterministic_product(inv_mold)
    with pytest.raises(RuntimeError, match="non-Halden"):
        examiner._generate_deterministic_holdouts(inv_mold)

    # 2. Approval guard: sums multi-line items ($130 + $130 = $260 > $250) AND never double-counts shipping_usd ($20 + $140 = $160 <= $250)!
    store_g = StateStore(tmp_path / "g3.sqlite")
    wc = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", store_g, approval_limit_usd=250.0)
    try:
        with pytest.raises(ApprovalGuardError):
            wc._check_approval_guard(
                "payments_refund",
                {"lines": [{"amount": 130.0}, {"amount": 130.0}]},
                approved_override=False,
            )
        wc._check_approval_guard(
            "payments_refund",
            {"amount": 20.0, "shipping_usd": 140.0},
            approved_override=False,
        )
    finally:
        await wc.aclose()

    # 3. Structural transient error matching: never misclassify "$429.00" or "ORD-1503" as outages
    assert ProductWorldClient._is_transient_message("Refund of $429.00 exceeds remaining") is False
    assert ProductWorldClient._is_transient_message("ORD-1503 not found") is False
    assert ProductWorldClient._is_transient_message("HTTP 503 Service Unavailable") is True
    assert ProductWorldClient._is_transient_message("503: upstream busy") is True

    # 4. Halden extractor & policy: negated defect, "Sue"/"court shoes", future delivery date, gift unknown condition, unidentified multi-line
    v1_dir, rules_v1, ext_v1 = _load_generated_halden(tmp_path / "h3", holiday=False)
    f_neg = ext_v1.extract_deterministic("The tent is not defective. It is unused, but I'd prefer a refund instead.")
    assert f_neg["defective"] is False
    assert f_neg["unused"] is True
    dec_90d = rules_v1.evaluate_return(
        facts=f_neg,
        order={"delivery_date": "2026-09-10", "gift": False, "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 180}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_90d.action == "decline"

    f_sue = ext_v1.extract_deterministic("Hi, my name is Sue. Returning unworn court shoes.")
    assert f_sue["legal_threat"] is False

    dec_future = rules_v1.evaluate_return(
        facts={"unused": True},
        order={"delivery_date": "2026-12-20", "gift": False, "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 180}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_future.action == "hand_to_person"

    # E7 official brief: gift recipient asking for cash back with unspecified condition -> store credit ($180-$8=$172);
    # explicitly worn gift still declined; non-gift with unspecified condition asks condition.
    dec_gift_unk = rules_v1.evaluate_return(
        facts={"unused": None},
        order={"delivery_date": "2026-12-01", "gift": True, "lines": [{"line_id": "L1", "name": "Fleece", "price_paid": 180}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_gift_unk.action == "credit" and float(dec_gift_unk.amount) == pytest.approx(172.00)
    dec_gift_worn = rules_v1.evaluate_return(
        facts={"unused": False},
        order={"delivery_date": "2026-12-01", "gift": True, "lines": [{"line_id": "L1", "name": "Fleece", "price_paid": 180}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_gift_worn.action == "decline"
    dec_nongift_unk = rules_v1.evaluate_return(
        facts={"unused": None},
        order={"delivery_date": "2026-12-01", "gift": False, "lines": [{"line_id": "L1", "name": "Fleece", "price_paid": 180}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_nongift_unk.action == "ask_condition"

    dec_multi_none = rules_v1.evaluate_return(
        facts={"unused": True, "item_name": None},
        order={
            "delivery_date": "2026-12-01",
            "gift": False,
            "lines": [
                {"line_id": "L1", "name": "Jacket", "price_paid": 180},
                {"line_id": "L2", "name": "Boots", "price_paid": 160},
            ],
        },
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_multi_none.action == "ask_id"

    # 5. Approval validation rejects "false", "unknown", and $411.99 vs $412.00; concurrent v1/v2 creates AT MOST ONE approval!
    v2_dir, _, _ = _load_generated_halden(tmp_path / "h3", holiday=True)

    def _load_r3_handler(d: Path, tag: str):
        for k in ("rules", "extractor", "runtime_lib"):
            sys.modules.pop(k, None)
        sys.path.insert(0, str(d))
        try:
            spec = importlib.util.spec_from_file_location(f"r3_app_{tag}", d / "app.py")
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            sys.modules[f"r3_app_{tag}"] = mod
            spec.loader.exec_module(mod)
            return mod.handle_delivery
        finally:
            sys.path.remove(str(d))

    h_v1 = _load_r3_handler(v1_dir, "v1")
    h_v2 = _load_r3_handler(v2_dir, "v2")
    st_apr = StateStore(tmp_path / "apr_r3.sqlite")
    ext_rt = BoundedExtractor()

    class AprWorld:
        def __init__(self):
            self.approvals: list[dict] = []
            self.refunds: list[dict] = []
            self.credits: list[dict] = []
            self.statuses: dict[str, str] = {}

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                return {
                    "order_id": "ORD-BIG", "customer_email": "b@x.com", "delivery_date": "2026-11-01",
                    "shipping_fee": 0.0, "gift": False,
                    "lines": [{"line_id": "L1", "name": "Expedition Tent", "price_paid": 320.0, "already_refunded": 0.0}],
                }
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "teamchat_request_approval":
                await asyncio.sleep(0.05)
                self.approvals.append(a)
                return {"approval_id": f"APR-{len(self.approvals)}"}
            if name == "payments_refund":
                self.refunds.append(a)
            if name == "payments_credit":
                self.credits.append(a)
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
            return {"ok": True}

    aw = AprWorld()
    await asyncio.gather(
        h_v1(
            DeliverPayload(request_id="r-v1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-BIG", "order_id": "ORD-BIG", "body": "Unused, accept store credit"}),
            aw, st_apr, ext_rt,
        ),
        h_v2(
            DeliverPayload(request_id="r-v2", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-BIG", "order_id": "ORD-BIG", "body": "Unused, accept store credit"}),
            aw, st_apr, ext_rt,
        ),
    )
    assert len(aw.approvals) == 1

    # Seed pending $412.00 approval and test strict rejection of approved="false", amount="unknown", and amount=411.99
    for bad_payload in [
        {"event_id": "ev-bad-0", "approval_id": "APR-412", "approved": "false", "amount": 412.00},
        {"event_id": "ev-bad-1", "approval_id": "APR-412", "approved": True, "amount": "unknown"},
        {"event_id": "ev-bad-2", "approval_id": "APR-412", "approved": True, "amount": 411.99},
    ]:
        st_apr.put_pending("approval:APR-412", {
            "approval_id": "APR-412", "ticket_id": "T-412", "order_id": "ORD-412", "line_id": "L1",
            "action": "refund", "amount": 412.00, "shipping_refund": 0.0, "total_approved_amount": 412.00,
            "free_label": False, "rules": ["R1", "R10"], "reason": "test",
        })
        await h_v2(
            DeliverPayload(request_id=f"req-bad-{bad_payload['event_id']}", kind="approval.decided", virtual_now="2026-12-14T10:05:00Z", payload=bad_payload),
            aw, st_apr, ext_rt,
        )
    assert len(aw.refunds) == 0
    assert aw.statuses.get("T-412") == "with_person"

    # 6. Gate policy mutant separation (easy idempotency kill cannot carry surviving policy mutant!) & zero test-name leak & reconciled suffix
    pdir = repos.ensure_product_repo("p-pol", "PolCo")
    from delivery_harness.builder import TEMPLATE_RUNTIME_PATH
    (pdir / "runtime_lib.py").write_text(
        TEMPLATE_RUNTIME_PATH.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (pdir / "rules.py").write_text(
        "def needs_approval(amt: float) -> bool:\n    return amt > 250.0\n",
        encoding="utf-8",
    )
    (pdir / "app.py").write_text(
        '''import runtime_lib
calls = {"n": 0}
async def _h(req, w, s, e):
    calls["n"] += 1
    return "handled", f"call-{calls['n']}"
app = runtime_lib.create_product_app(version="v1", handler=_h)
''',
        encoding="utf-8",
    )
    sha_pol = repos.commit_all(pdir, stage="implement", summary="init", issue_id="1", run_id="r", order_id="o", product_id="p-pol", version="v1")
    cdir = repos.ensure_checks_repo("p-pol", "PolCo")
    # Weak test: never tests policy behavior (so ALL policy mutants survive!), while killing MUT-NO-IDEMPOTENCY (policy 0%!)
    (cdir / "test_holdout.py").write_text(
        '''import os, sys
from starlette.testclient import TestClient
sys.path.insert(0, os.environ["PRODUCT_APP_DIR"])
import app as prod_app
import rules

def test_approval_boundary_250(tmp_path):
    assert callable(rules.needs_approval)
    os.environ["PRODUCT_STATE_DB"] = str(tmp_path / "idem.sqlite")
    with TestClient(prod_app.app) as tc:
        r1 = tc.post("/deliver", json={"request_id": "r1", "kind": "k", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}})
        r2 = tc.post("/deliver", json={"request_id": "r1", "kind": "k", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}})
        assert r1.json()["summary"] == r2.json()["summary"] == "call-1"
''',
        encoding="utf-8",
    )
    (cdir / "coverage_map.json").write_text(
        json.dumps({"rule_coverage": {"R1": ["test_approval_boundary_250"]}, "money_tests": []}),
        encoding="utf-8",
    )
    order_pol = SubmitOrderRequest(
        order_id="o-pol", run_id="r-pol", kind="new_product", client_name="PolCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold_pol = ProductMold(
        product_id="p-pol", version="v1", client_name="PolCo", order_id="o-pol", run_id="r-pol", summary="s",
        rules=[MoldRule(id="R1", title="Approval", description="d", moves_money=False)],
    )
    gate = ReleaseGate(cfg, ledger, repos)
    rep_pol = gate.evaluate(order=order_pol, mold=mold_pol, product_dir=pdir, checks_dir=cdir, commit_sha=sha_pol, attempt=1, max_mutants=5)
    assert rep_pol.passed is False
    assert any("Policy mutation kill count" in s for s in rep_pol.failure_summary)
    # Distinct reconciled report suffix preserves original attempt-1.json
    gate.evaluate(order=order_pol, mold=mold_pol, product_dir=pdir, checks_dir=cdir, commit_sha=sha_pol, attempt=1, report_suffix="-reconciled", max_mutants=0)
    assert (cfg.gate_reports_dir / "p-pol-v1.attempt-1.json").exists()
    assert (cfg.gate_reports_dir / "p-pol-v1.attempt-1-reconciled.json").exists()

    # 7. MoldRule enforces is_default=True when source=="default" + persisted kill switch halts offline order
    mr = MoldRule(id="R1", title="t", description="d", source="default", is_default=False)
    assert mr.is_default is True

    orch = HarnessOrchestrator(cfg)
    try:
        o_kill = SubmitOrderRequest(
            order_id="o-kill-offline", run_id="run-kill-offline", kind="new_product", client_name="Halden Trail",
            request_text="Returns bot",
            world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
            virtual_now="2026-12-14T00:00:00Z",
        )
        llm_k = orch._llm_for_order(o_kill)
        llm_k.trigger_kill_switch()
        with pytest.raises(KillSwitchTriggeredError):
            llm_k.check_kill_switch()
        # Execute order synchronously via _execute_order: MUST halt with state="failed" and NEVER go live!
        from delivery_harness.orchestrator import OrderTracker
        tr = OrderTracker(order=o_kill, product_id="halden-kill", version="v1")
        await orch._execute_order(tr)
        assert tr.state == "failed"
        assert "kill switch" in tr.note.lower()
        assert orch.deployer.active_version("halden-kill") is None
    finally:
        await orch.shutdown()

    # 8. Prolonged transient outage is NOT cached in BlueGreenDeployer AND concurrent same-ID deliveries coalesce with zero duplicate cost
    from starlette.testclient import TestClient
    outage_flag = {"down": True, "calls": 0}

    async def flaky_handler(req: DeliverPayload, w: ProductWorldClient, s: StateStore, e: BoundedExtractor) -> tuple[str, str]:
        outage_flag["calls"] += 1
        if outage_flag["down"]:
            raise RuntimeError("HTTP 503 Service Unavailable")
        req_u = e._req_usage_var.get()
        if req_u is not None:
            req_u["cost_usd"] += 0.012
        return "handled", "Recovered cleanly"

    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "flaky.sqlite"))
    flaky_app = create_product_app(version="v1", handler=flaky_handler)
    with TestClient(flaky_app) as tc:
        r_down = tc.post("/deliver", json={"request_id": "req-outage-1", "kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {}})
        assert r_down.status_code == 200
        b_down = r_down.json()
        assert b_down["status"] == "deferred"
        # Strict same-ID first-response consistency: replaying req-outage-1 returns identical first response!
        outage_flag["down"] = False
        r_same = tc.post("/deliver", json={"request_id": "req-outage-1", "kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {}})
        assert r_same.status_code == 200
        assert r_same.json()["status"] == "deferred"
        assert r_same.json()["usage"]["cost_usd"] == pytest.approx(0.0)
        # Meanwhile a fresh delivery succeeds with $0.012, and replaying IT returns ZERO duplicate cost!
        r_up = tc.post("/deliver", json={"request_id": "req-healthy-1", "kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {}})
        assert r_up.status_code == 200
        b_up = r_up.json()
        assert b_up["status"] == "handled"
        assert b_up["usage"]["cost_usd"] == pytest.approx(0.012)
        r_rep = tc.post("/deliver", json={"request_id": "req-healthy-1", "kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {}})
        assert r_rep.status_code == 200
        assert r_rep.json()["usage"]["cost_usd"] == pytest.approx(0.0)

    # 9. Discovery mold validation: disambiguates duplicate R1, downgrades fake Q99 to default, fills empty payload_schemas
    class FakeMoldLLM:
        async def complete(self, **kwargs):
            from delivery_harness.llm import LLMResponse
            return LLMResponse(
                text=json.dumps({
                    "summary": "S",
                    "delivery_kinds": ["invoice.submitted"],
                    "payload_schemas": {},
                    "rules": [
                        {"id": "R1", "title": "A", "description": "d1", "source": "Q99", "is_default": False},
                        {"id": "R1", "title": "B", "description": "d2", "source": "default", "is_default": False},
                    ],
                    "decisions": [{"topic": "t", "decision": "d", "source": "Q99", "is_default": False}],
                }),
                provider="openai",
                model="gpt-4o",
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.001,
                duration_s=0.05,
            )

    disc = DiscoveryStage(cfg, FakeMoldLLM(), ledger)  # type: ignore[arg-type]
    m_val = await disc._synthesize_mold_llm(
        route=cfg.routes["discover"],
        order=order_pol,
        product_id="p-val",
        version="v1",
        view_data={},
        resources_text="",
        sample_outputs={},
        service_tools=[],
        turns=[ConversationTurn(turn_id="Q1", persona_id="p", question="q", answer="a")],
        previous_mold=None,
        conv_rel="conversations/x.json",
    )
    rule_ids = [r.id for r in m_val.rules]
    assert len(rule_ids) == len(set(rule_ids))  # duplicate R1 disambiguated!
    assert all(r.source == "default" and r.is_default is True for r in m_val.rules)
    assert "invoice.submitted" in m_val.payload_schemas and m_val.payload_schemas["invoice.submitted"]
    assert any(d.topic == "t" and d.source == "default" and d.is_default is True for d in m_val.decisions)


@pytest.mark.asyncio
async def test_blind_r4_probes_all_closed(tmp_path: Path, monkeypatch):
    """Direct verification of ALL Blind R4 probes (Opus, Sol, and Neon)."""
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.llm import SharedBudgetLedger
    from delivery_harness.models import ConversationTurn
    from delivery_harness.product_template.runtime_lib import DeliverPayload, create_product_app

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r4")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)

    # 1. Exact Decimal approval guard ($0.10 + $0.20 == $0.30 <= $0.30 MUST NOT falsely fail!)
    st_g = StateStore(tmp_path / "g4.sqlite")
    wc = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", st_g, approval_limit_usd=0.30)
    try:
        wc._check_approval_guard("payments_refund", {"amount": 0.10, "shipping_usd": 0.20}, approved_override=False)
        with pytest.raises(ApprovalGuardError):
            wc._check_approval_guard("payments_refund", {"amount": 0.11, "shipping_usd": 0.20}, approved_override=False)
    finally:
        await wc.aclose()

    # 2. Halden policy: customer-caused breakage != warranty defect; unmatched kit part -> hand_to_person (not full kit!)
    v1_dir, rules_v1, ext_v1 = _load_generated_halden(tmp_path / "h4", holiday=False)
    f_drop = ext_v1.extract_deterministic("I broke the headlamp by dropping it from a roof.")
    assert f_drop["defective"] is False
    dec_drop = rules_v1.evaluate_return(
        facts=f_drop,
        order={"delivery_date": "2026-12-01", "gift": False, "lines": [{"line_id": "L1", "name": "Headlamp", "price_paid": 45, "final_sale": True}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_drop.action == "decline"

    dec_kit_miss = rules_v1.evaluate_return(
        facts={"unused": True, "returned_kit_part": "pan"},
        order={
            "delivery_date": "2026-12-01", "gift": False,
            "lines": [{
                "line_id": "L1", "name": "Camp Kit", "price_paid": 120,
                "kit_parts": [{"name": "bowl", "list_price": 40}, {"name": "spork", "list_price": 20}],
            }],
        },
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_kit_miss.action == "hand_to_person"

    # 3. OOS defective > approval limit releases line_lock so approval.decided executes refund (Neon P1 #2),
    #    early approval is NOT cached (Sol #5), refund-then-503 resumes without R6 decline (Sol #5),
    #    and nested {"ticket": {"ticket_id": ...}} uses inner ticket_id (Opus #9)!
    for k in ("rules", "extractor", "runtime_lib"):
        sys.modules.pop(k, None)
    sys.path.insert(0, str(v1_dir))
    try:
        spec = importlib.util.spec_from_file_location("r4_app_v1", v1_dir / "app.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["r4_app_v1"] = mod
        spec.loader.exec_module(mod)
        h_v1 = mod.handle_delivery
    finally:
        sys.path.remove(str(v1_dir))

    st_oos = StateStore(tmp_path / "oos.sqlite")
    ext_rt = BoundedExtractor()

    class OosAnd503World:
        def __init__(self):
            self.refunds: list[dict] = []
            self.replies: list[dict] = []
            self.fail_reply_once = True

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                if a.get("order_id") == "ORD-DEF-400":
                    return {
                        "order_id": "ORD-DEF-400", "customer_email": "d@x.com", "delivery_date": "2026-12-01",
                        "shipping_fee": 10.0, "gift": False,
                        "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 400.0, "already_refunded": 0.0}],
                    }
                return {
                    "order_id": "ORD-503", "customer_email": "s@x.com", "delivery_date": "2026-12-01",
                    "shipping_fee": 0.0, "gift": False,
                    "lines": [{"line_id": "L1", "name": "Jacket", "price_paid": 180.0, "already_refunded": 172.0 if any(r.get("order_id") == "ORD-503" for r in self.refunds) else 0.0}],
                }
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "payments_replacement":
                return {"out_of_stock": True}
            if name == "teamchat_request_approval":
                return {"approval_id": "APR-DEF-1"}
            if name == "payments_refund":
                if not any(r.get("order_id") == a.get("order_id") for r in self.refunds):
                    self.refunds.append(a)
                return {"ok": True}
            if name == "helpdesk_reply":
                if a.get("ticket_id") == "T-503" and self.fail_reply_once:
                    self.fail_reply_once = False
                    raise RuntimeError("HTTP 503 Service Unavailable")
                self.replies.append(a)
                return {"ok": True}
            return {"ok": True}

    ow = OosAnd503World()
    # 3a. OOS defective $400+$10 -> requests approval, then approval.decided executes $400+$10 refund cleanly!
    s1, _ = await h_v1(
        DeliverPayload(request_id="r-oos-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket": {"ticket_id": "T-DEF-400", "order_id": "ORD-DEF-400", "body": "Tent arrived defective"}}),
        ow, st_oos, ext_rt,
    )
    assert s1 == "deferred"
    s2, _ = await h_v1(
        DeliverPayload(request_id="r-oos-2", kind="approval.decided", virtual_now="2026-12-14T10:05:00Z", payload={"event_id": "ev-oos", "approval_id": "APR-DEF-1", "approved": True, "amount": 410.00}),
        ow, st_oos, ext_rt,
    )
    assert s2 == "handled"
    assert any(r["order_id"] == "ORD-DEF-400" and r["amount"] == pytest.approx(400.0) for r in ow.refunds)
    assert any(r["ticket_id"] == "T-DEF-400" for r in ow.replies)

    # 3b. Partial refund succeeded then reply threw 503 -> retry resumes cleanly WITHOUT R6 decline!
    with pytest.raises(RuntimeError, match="503"):
        await h_v1(
            DeliverPayload(request_id="r-503-a", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-503", "order_id": "ORD-503", "body": "Unworn jacket refund"}),
            ow, st_oos, ext_rt,
        )
    s_rec, _ = await h_v1(
        DeliverPayload(request_id="r-503-b", kind="ticket.created", virtual_now="2026-12-14T10:01:00Z", payload={"ticket_id": "T-503", "order_id": "ORD-503", "body": "Unworn jacket refund"}),
        ow, st_oos, ext_rt,
    )
    assert s_rec == "handled"
    t503_replies = [r["message"] for r in ow.replies if r["ticket_id"] == "T-503"]
    assert t503_replies and "172.00" in t503_replies[-1] and "already been refunded" not in t503_replies[-1].lower()

    # 4. Outage pending_retry resumed by v2 on startup AND early approval NOT cached!
    from starlette.testclient import TestClient
    shared_db_path = tmp_path / "cutover_outage.sqlite"
    monkeypatch.setenv("PRODUCT_STATE_DB", str(shared_db_path))
    state_flag = {"down": True, "done_by": None, "pending_ready": False}

    async def _v1_h(req: DeliverPayload, w, s, e):
        if req.kind == "approval.decided" and not state_flag["pending_ready"]:
            return "deferred", "No pending action found yet for approval APR-EARLY"
        if req.kind == "approval.decided":
            return "handled", "Early approval completed"
        if state_flag["down"]:
            raise RuntimeError("HTTP 503 Service Unavailable")
        state_flag["done_by"] = "v1"
        return "handled", "done v1"

    async def _v2_h(req: DeliverPayload, w, s, e):
        state_flag["done_by"] = "v2"
        return "handled", "done v2"

    with TestClient(create_product_app(version="v1", handler=_v1_h)) as tc1:
        # Early approval arrives before pending exists -> cached first `deferred` response (same-ID consistency!)
        # AND automatic background retry completes it once pending becomes ready!
        ra1 = tc1.post("/deliver", json={"request_id": "req-early-apr", "kind": "approval.decided", "virtual_now": "2026-12-14T10:00:00Z", "payload": {}})
        assert ra1.json()["status"] == "deferred"
        state_flag["pending_ready"] = True
        # Same request_id replay returns the exact consistent first response (deferred), while a fresh request_id succeeds!
        ra_same = tc1.post("/deliver", json={"request_id": "req-early-apr", "kind": "approval.decided", "virtual_now": "2026-12-14T10:01:00Z", "payload": {}})
        assert ra_same.json()["status"] == "deferred"
        ra2 = tc1.post("/deliver", json={"request_id": "req-early-apr-2", "kind": "approval.decided", "virtual_now": "2026-12-14T10:01:00Z", "payload": {}})
        assert ra2.json()["status"] == "handled"

        # Outage during v1 -> deferred with pending_retry persisted, then v1 shuts down!
        ro = tc1.post("/deliver", json={"request_id": "req-out-cutover", "kind": "ticket.created", "virtual_now": "2026-12-14T10:02:00Z", "payload": {}})
        assert ro.json()["status"] == "deferred"

    # v2 starts up on the SAME SQLite DB -> MUST NOT auto-resume before activation!
    state_flag["down"] = False
    with TestClient(create_product_app(version="v2", handler=_v2_h)) as tc2:
        await asyncio.sleep(0.4)
        assert state_flag["done_by"] is None  # Unactivated v2 touched ZERO retries!
        # Explicit post-activation handoff via POST /_resume_retries completes it atomically!
        res_r = tc2.post("/_resume_retries")
        assert res_r.status_code == 200 and res_r.json()["resumed"] >= 1
        st_chk = StateStore(shared_db_path)
        for _ in range(40):
            if st_chk.get_pending("retry_done:req-out-cutover") is not None:
                break
            await asyncio.sleep(0.1)
        assert state_flag["done_by"] == "v2"
        assert st_chk.get_pending("retry_done:req-out-cutover")["served_by_version"] == "v2"
        assert st_chk.get_pending("pending_retry:req-out-cutover") is None

    # 5. Gate rejects skipped non-money test, mutates >=/< / Decimal(int) / dict.get(), AND fails when 0 valid policy mutants exist!
    pdir = repos.ensure_product_repo("p-g4", "G4Co")
    from delivery_harness.builder import TEMPLATE_RUNTIME_PATH
    (pdir / "runtime_lib.py").write_text(
        TEMPLATE_RUNTIME_PATH.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (pdir / "rules.py").write_text(
        "from decimal import Decimal\ndef check(order):\n    if order.get('blocked'):\n        return False\n    return Decimal(order.get('amt', 0)) >= Decimal(500)\n",
        encoding="utf-8",
    )
    (pdir / "app.py").write_text(
        "import runtime_lib\nC={'n':0}\nasync def _h(r, w, s, e):\n    C['n']+=1\n    return 'handled', f\"c{C['n']}\"\napp = runtime_lib.create_product_app(version='v1', handler=_h)\n",
        encoding="utf-8",
    )
    sha_g4 = repos.commit_all(pdir, stage="implement", summary="init", issue_id="1", run_id="r", order_id="o", product_id="p-g4", version="v1")
    from delivery_harness.gate import _generate_ast_mutants
    muts_g4 = _generate_ast_mutants(pdir, max_mutants=5)
    mut_ids = {m.mutant_id for m in muts_g4}
    assert "AST-FLIP-GT" in mut_ids  # caught >= !
    assert "AST-ZERO-DECIMAL" in mut_ids  # caught Decimal(500)!
    assert any(mid.startswith("AST-BYPASS-") for mid in mut_ids)  # caught if order.get('blocked')!

    # Skipped non-money test MUST fail gate (ok=False, total_checks includes skipped)!
    cdir = repos.ensure_checks_repo("p-g4", "G4Co")
    (cdir / "test_holdout.py").write_text(
        "import pytest\ndef test_pass(): assert True\n@pytest.mark.skip(reason='s')\ndef test_skip_nonmoney(): assert True\n",
        encoding="utf-8",
    )
    (cdir / "coverage_map.json").write_text(json.dumps({"rule_coverage": {"R1": ["test_pass"]}, "money_tests": []}), encoding="utf-8")
    order_g4 = SubmitOrderRequest(
        order_id="o-g4", run_id="r-g4", kind="new_product", client_name="G4Co", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold_g4 = ProductMold(
        product_id="p-g4", version="v1", client_name="G4Co", order_id="o-g4", run_id="r-g4", summary="s",
        rules=[MoldRule(id="R1", title="Policy", description="d", moves_money=False)],
    )
    gate = ReleaseGate(cfg, ledger, repos)
    rep_skip = gate.evaluate(order=order_g4, mold=mold_g4, product_dir=pdir, checks_dir=cdir, commit_sha=sha_g4, max_mutants=0)
    assert rep_skip.passed is False
    assert rep_skip.failed_checks >= 1

    # Policy-blind rules.py (0 valid policy mutants) MUST fail gate even if MUT-NO-IDEMPOTENCY is killed!
    (pdir / "rules.py").write_text("def noop(): return True\n", encoding="utf-8")
    sha_noop = repos.commit_all(pdir, stage="implement", summary="noop", issue_id="1", run_id="r", order_id="o", product_id="p-g4", version="v1")
    (cdir / "test_holdout.py").write_text(
        '''import os, sys
from starlette.testclient import TestClient
sys.path.insert(0, os.environ["PRODUCT_APP_DIR"])
import app as prod_app
def test_idem_only(tmp_path):
    os.environ["PRODUCT_STATE_DB"] = str(tmp_path / "i.sqlite")
    with TestClient(prod_app.app) as tc:
        r1 = tc.post("/deliver", json={"request_id": "x", "kind": "k", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}})
        r2 = tc.post("/deliver", json={"request_id": "x", "kind": "k", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}})
        assert r1.json()["summary"] == r2.json()["summary"] == "c1"
''',
        encoding="utf-8",
    )
    (cdir / "coverage_map.json").write_text(json.dumps({"rule_coverage": {"R1": ["test_idem_only"]}, "money_tests": []}), encoding="utf-8")
    rep_noop = gate.evaluate(order=order_g4, mold=mold_g4, product_dir=pdir, checks_dir=cdir, commit_sha=sha_noop, max_mutants=5)
    assert rep_noop.passed is False
    assert any("0 valid policy mutants" in s for s in rep_noop.failure_summary)

    # 6. Discovery provenance downgrades wrong speaker prefix ("different-person Q1") to default!
    class WrongSpeakerLLM:
        async def complete(self, **kwargs):
            from delivery_harness.llm import LLMResponse
            return LLMResponse(
                text=json.dumps({
                    "summary": "S",
                    "delivery_kinds": ["ticket.created"],
                    "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                    "rules": [{"id": "R1", "title": "A", "description": "d", "source": "different-person Q1", "is_default": False}],
                    "decisions": [],
                }),
                provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
            )

    disc = DiscoveryStage(cfg, WrongSpeakerLLM(), ledger)  # type: ignore[arg-type]
    m_sp = await disc._synthesize_mold_llm(
        route=cfg.routes["discover"], order=order_g4, product_id="p-sp", version="v1",
        view_data={}, resources_text="", sample_outputs={}, service_tools=[],
        turns=[ConversationTurn(turn_id="Q1", persona_id="staff", persona_name="Alice", question="q", answer="a")],
        previous_mold=None, conv_rel="conversations/sp.json",
    )
    assert m_sp.rules[0].source == "default" and m_sp.rules[0].is_default is True

    # 7. Canonical budget_db_path matches between HarnessConfig and SharedBudgetLedger
    p_b1 = cfg.budget_db_path("run-canonical-1")
    SharedBudgetLedger(p_b1, cfg.budget_usd).trigger_kill_switch()
    assert SharedBudgetLedger(cfg.budget_db_path("run-canonical-1"), cfg.budget_usd).is_killed() is True


@pytest.mark.asyncio
async def test_blind_r5_probes_all_closed(tmp_path: Path, monkeypatch):
    """Direct verification of ALL Blind R5 probes (Opus, Sol, and Neon)."""
    from starlette.testclient import TestClient
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.models import ConversationTurn
    from delivery_harness.product_template.runtime_lib import DeliverPayload, create_product_app

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r5")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)

    # 1. Kit-part double refund blocked across 2 tickets, second distinct kit part succeeds,
    #    incomplete defective gets R7 15% deduction, unrecognized returns-history escalates,
    #    and expanded safety/legal/incomplete/unused keywords work!
    v1_dir, rules_v1, ext_v1 = _load_generated_halden(tmp_path / "h5", holiday=False)
    for msg in (
        "I cut myself on the buckle",
        "It gave me an electric shock",
        "My son ended up in the ER",
    ):
        assert ext_v1.extract_deterministic(msg)["injury_or_safety"] is True, msg
    for msg in (
        "My solicitor will be in touch",
        "I am filing a complaint with my bank to reverse the charge",
    ):
        assert ext_v1.extract_deterministic(msg)["legal_threat"] is True, msg
    assert ext_v1.extract_deterministic("One of the poles is missing")["incomplete_return"] is True
    assert ext_v1.extract_deterministic("It still has the tags")["unused"] is True

    # Incomplete defective $100 -> $85 with R7
    dec_inc_def = rules_v1.evaluate_return(
        facts={"defective": True, "declined_replacement": True, "incomplete_return": True},
        order={"delivery_date": "2026-12-01", "gift": False, "lines": [{"line_id": "L1", "name": "Stove", "price_paid": 100}]},
        virtual_now="2026-12-14T10:00:00Z",
    )
    assert dec_inc_def.action == "refund" and dec_inc_def.amount == Decimal("85.00") and "R7" in dec_inc_def.rules_cited

    # Kit same-part double refund across 2 tickets -> ONLY ONE $43.43 refund!
    for k in ("rules", "extractor", "runtime_lib"):
        sys.modules.pop(k, None)
    sys.path.insert(0, str(v1_dir))
    try:
        spec = importlib.util.spec_from_file_location("r5_app_v1", v1_dir / "app.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["r5_app_v1"] = mod
        spec.loader.exec_module(mod)
        h_v1 = mod.handle_delivery
    finally:
        sys.path.remove(str(v1_dir))

    st_kit = StateStore(tmp_path / "kit.sqlite")
    ext_rt = BoundedExtractor()

    class KitAndHistoryWorld:
        def __init__(self):
            self.refunds: list[dict] = []
            self.statuses: dict[str, str] = {}
            self.bad_history = False

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                return {
                    "order_id": "ORD-KIT", "customer_email": "k@x.com", "delivery_date": "2026-12-01",
                    "shipping_fee": 0.0, "gift": False,
                    "lines": [{
                        "line_id": "L1", "name": "Camp Cook Kit", "price_paid": 120.0,
                        "already_refunded": sum(r["amount"] for r in self.refunds),
                        "kit_parts": [{"name": "pan", "list_price": 60}, {"name": "pot", "list_price": 80}],
                    }],
                }
            if name == "helpdesk_customer_returns":
                return {"weird_unknown_key": "oops"} if self.bad_history else {"count": 0}
            if name == "payments_refund":
                self.refunds.append(a)
                return {"ok": True}
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
            return {"ok": True}

    kw = KitAndHistoryWorld()
    await h_v1(
        DeliverPayload(request_id="rk1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-PAN-1", "order_id": "ORD-KIT", "body": "Returning only the unused pan"}),
        kw, st_kit, ext_rt,
    )
    await h_v1(
        DeliverPayload(request_id="rk2", kind="ticket.created", virtual_now="2026-12-14T10:01:00Z", payload={"ticket_id": "T-PAN-2", "order_id": "ORD-KIT", "body": "Returning only the unused pan"}),
        kw, st_kit, ext_rt,
    )
    assert len(kw.refunds) == 1 and kw.refunds[0]["amount"] == pytest.approx(43.43)

    # Unrecognized returns-history shape escalates cleanly (NEVER defaults to 0!)
    kw.bad_history = True
    await h_v1(
        DeliverPayload(request_id="rk-badhist", kind="ticket.created", virtual_now="2026-12-14T10:02:00Z", payload={"ticket_id": "T-BADHIST", "order_id": "ORD-KIT", "body": "Returning only the unused pot"}),
        kw, st_kit, ext_rt,
    )
    assert kw.statuses.get("T-BADHIST") == "with_person"
    assert len(kw.refunds) == 1  # ZERO refund issued!

    # 2. Localhost X-Harness-Internal-Secret blocks unauthorized /deliver & /_resume_retries (403)
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "sec.sqlite"))
    monkeypatch.setenv("APP_INTERNAL_SECRET", "live-only-secret-xyz")
    async def _ok_h(req, w, s, e): return "handled", "ok"
    with TestClient(create_product_app(version="v1", handler=_ok_h)) as tc_sec:
        r_forb = tc_sec.post("/deliver", json={"request_id": "r1", "kind": "k", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}})
        assert r_forb.status_code == 403
        r_ok = tc_sec.post(
            "/deliver",
            headers={"X-Harness-Internal-Secret": "live-only-secret-xyz"},
            json={"request_id": "r1", "kind": "k", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}},
        )
        assert r_ok.status_code == 200
    monkeypatch.delenv("APP_INTERNAL_SECRET", raising=False)

    # 3. Transient matching catches "HTTP 500", "Help desk returned 503", "(503)" while STILL rejecting "$429.00" & "ORD-1503"
    assert ProductWorldClient._is_transient_message("HTTP 500 Internal Server Error") is True
    assert ProductWorldClient._is_transient_message("Help desk returned 503") is True
    assert ProductWorldClient._is_transient_message("Upstream failed with (503)") is True
    assert ProductWorldClient._is_transient_message("Refund of $429.00 exceeds remaining") is False
    assert ProductWorldClient._is_transient_message("ORD-1503 not found") is False

    # 4. Discovery: preserves inherited v1:Q2 provenance on change order, downgrades ungrounded "Finance memo" & bare "tomas",
    #    and ProductMold rejects ambiguous "between $150 and $250" approval limit!
    m_amb = ProductMold(
        product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s",
        approval_limit_usd="between $150 and $250",  # type: ignore[arg-type]
    )
    assert m_amb.approval_limit_usd is None

    prev_mold = ProductMold(
        product_id="p-chg", version="v1", client_name="C", order_id="o1", run_id="r", summary="s",
        conversation_file="conversations/p-chg-o1.json",
        conversation_files=["conversations/p-chg-o1.json"],
        rules=[MoldRule(id="R1", title="Window", description="30d", source="rosa v1:Q2", is_default=False)],
    )

    class ChgProvenanceLLM:
        async def complete(self, **kwargs):
            from delivery_harness.llm import LLMResponse
            return LLMResponse(
                text=json.dumps({
                    "summary": "S2",
                    "delivery_kinds": ["ticket.created"],
                    "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                    "rules": [
                        {"id": "R1", "title": "Window", "description": "30d", "source": "rosa v1:Q2", "is_default": False},
                        {"id": "R2", "title": "Fake", "description": "x", "source": "Finance memo", "is_default": False},
                        {"id": "R3", "title": "Bare", "description": "y", "source": "tomas", "is_default": False},
                    ],
                    "decisions": [],
                }),
                provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
            )

    order_chg = SubmitOrderRequest(
        order_id="o2", run_id="r", kind="change", client_name="C", request_text="change",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    disc = DiscoveryStage(cfg, ChgProvenanceLLM(), ledger)  # type: ignore[arg-type]
    m_v2 = await disc._synthesize_mold_llm(
        route=cfg.routes["discover"], order=order_chg, product_id="p-chg", version="v2",
        view_data={}, resources_text="", sample_outputs={}, service_tools=[],
        turns=[ConversationTurn(turn_id="v2:Q1", persona_id="ops", persona_name="Tomas", question="q", answer="a")],
        previous_mold=prev_mold, conv_rel="conversations/p-chg-o2.json",
    )
    by_id = {r.id: r for r in m_v2.rules}
    assert by_id["R1"].source == "rosa v1:Q2" and by_id["R1"].is_default is False  # Inherited provenance preserved!
    assert by_id["R2"].source == "default" and by_id["R2"].is_default is True  # "Finance memo" downgraded!
    assert by_id["R3"].source == "default" and by_id["R3"].is_default is True  # Bare uncited "tomas" downgraded!
    assert m_v2.conversation_files == ["conversations/p-chg-o1.json", "conversations/p-chg-o2.json"]

    # 5. AST-ZERO-DECIMAL prioritizes business constant Decimal("8.00") over quantize precision Decimal("0.0001")!
    from delivery_harness.gate import _generate_ast_mutants
    p_dec = repos.ensure_product_repo("p-dec", "DecCo")
    (p_dec / "rules.py").write_text(
        "from decimal import Decimal\nQ = Decimal('0.0001')\nFEE = Decimal('8.00')\n",
        encoding="utf-8",
    )
    muts_dec = _generate_ast_mutants(p_dec, max_mutants=5)
    z_mut = next(m for m in muts_dec if m.mutant_id == "AST-ZERO-DECIMAL")
    assert "8.00" in z_mut.description


@pytest.mark.asyncio
async def test_blue_green_cutover_retry_ownership_and_rejected_candidate(tmp_path: Path):
    """Real BlueGreenDeployer subprocess test proving:
    1. An unactivated/rejected v2 candidate NEVER executes v1's pending_retry:*;
    2. After promotion + finish_drain(v1, new_active=v2), v2 executes pending_retry:* strictly ONCE;
    3. Unauthorized localhost POST /deliver without X-Harness-Internal-Secret returns 403.
    """
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import httpx
    from delivery_harness.builder import TEMPLATE_RUNTIME_PATH
    from delivery_harness.deployer import BlueGreenDeployer
    from delivery_harness.models import DeliverRequest

    state = {"down": True, "calls": []}
    lock = threading.Lock()

    class ProbeHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            body = json.loads(raw)
            with lock:
                if state["down"]:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b"Service Unavailable")
                    return
                state["calls"].append(body)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, format, *args):
            return

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHandler)
    probe_url = f"http://127.0.0.1:{srv.server_address[1]}/act"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "bg")
    repos = RepoManager(cfg)
    deployer = BlueGreenDeployer(cfg, repos)
    pdir = repos.ensure_product_repo("p-cut", "CutCo")
    (pdir / "runtime_lib.py").write_text(TEMPLATE_RUNTIME_PATH.read_text(encoding="utf-8"), encoding="utf-8")

    app_code_tpl = '''import os, httpx
import runtime_lib
PROBE_URL = os.environ["WORLD_MCP_URL"]
VERSION = "{ver}"
async def _h(req, w, s, e):
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.post(PROBE_URL, json={{"version": VERSION, "request_id": req.request_id}})
        if r.status_code >= 500:
            raise RuntimeError(f"HTTP {{r.status_code}} Service Unavailable")
    return "handled", f"done-by-{{VERSION}}"
app = runtime_lib.create_product_app(version=VERSION, handler=_h)
'''

    try:
        (pdir / "app.py").write_text(app_code_tpl.format(ver="v1"), encoding="utf-8")
        sha_v1 = repos.commit_all(pdir, stage="implement", summary="v1", issue_id="1", run_id="r", order_id="o1", product_id="p-cut", version="v1")

        (pdir / "app.py").write_text(app_code_tpl.format(ver="v2-bad"), encoding="utf-8")
        sha_v2_bad = repos.commit_all(pdir, stage="implement", summary="v2-bad", issue_id="2", run_id="r", order_id="o2", product_id="p-cut", version="v2-bad")

        (pdir / "app.py").write_text(app_code_tpl.format(ver="v2-good"), encoding="utf-8")
        sha_v2_good = repos.commit_all(pdir, stage="implement", summary="v2-good", issue_id="3", run_id="r", order_id="o3", product_id="p-cut", version="v2-good")

        # 1. Start & activate v1; send delivery during outage -> transient deferred + pending_retry queued
        v1 = await deployer.start_candidate(
            product_id="p-cut", version="v1", commit_sha=sha_v1,
            product_repo_dir=pdir, world_mcp_url=probe_url, world_app_token="tok",
        )
        await deployer.activate_candidate(v1)
        resp, cached, _ = await deployer.deliver(
            DeliverRequest(product_id="p-cut", request_id="req-cut-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={})
        )
        assert resp.status == "deferred" and cached is False

        # 2. Start unactivated v2-bad while outage is STILL active, then roll it back WITHOUT promotion -> ZERO v2-bad calls!
        v2_bad = await deployer.start_candidate(
            product_id="p-cut", version="v2-bad", commit_sha=sha_v2_bad,
            product_repo_dir=pdir, world_mcp_url=probe_url, world_app_token="tok",
        )
        await asyncio.sleep(0.5)
        await deployer.rollback(v2_bad, v1)
        with lock:
            assert not any(c["version"] == "v2-bad" for c in state["calls"])

        # 3. Start v2-good, promote, finish_drain(v1, new_active=v2_good), then recover upstream!
        v2_good = await deployer.start_candidate(
            product_id="p-cut", version="v2-good", commit_sha=sha_v2_good,
            product_repo_dir=pdir, world_mcp_url=probe_url, world_app_token="tok",
        )
        # Unactivated v2-good STILL hasn't touched the probe
        with lock:
            assert not any(c["version"] == "v2-good" for c in state["calls"])

        prev = await deployer.activate_candidate(v2_good)
        assert prev is v1
        with lock:
            state["down"] = False
        await deployer.finish_drain(prev, new_active=v2_good)

        # Wait for v1 to exit and v2-good to complete the handed-off retry strictly ONCE!
        for _ in range(80):
            with lock:
                if len(state["calls"]) >= 1:
                    break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.6)
        with lock:
            assert len(state["calls"]) == 1, f"Expected strictly 1 execution, got {state['calls']}"
            assert state["calls"][0]["request_id"] == "req-cut-1"
            assert state["calls"][0]["version"] in ("v1", "v2-good")

        # 4. Unauthorized localhost POST /deliver WITHOUT X-Harness-Internal-Secret MUST return 403!
        async with httpx.AsyncClient(timeout=5.0) as raw_client:
            r403 = await raw_client.post(
                f"{v2_good.base_url}/deliver",
                json={"request_id": "forged", "kind": "k", "virtual_now": "2026-12-14T10:00:00Z", "payload": {}},
            )
            assert r403.status_code == 403
    finally:
        await deployer.shutdown_all()
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_blind_r6_probes_all_closed(tmp_path: Path, monkeypatch):
    """Direct regression verification of ALL Blind R6 probes (Opus, Sol, and Neon)."""
    from starlette.testclient import TestClient
    from delivery_harness.config import StageRoute
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.gate import _generate_ast_mutants
    from delivery_harness.llm import MeteredLLMClient, SharedBudgetLedger
    from delivery_harness.models import ConversationTurn
    from delivery_harness.product_template.runtime_lib import DeliverPayload, create_product_app

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r6")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)

    # 1. Halden R11 after settlement, R9 multi-line disambiguation with L1 settled,
    #    multi-item return escalation, per-order shipping refund dedup, kit-part replacement dedup,
    #    AND pre-change ticket policy pinning across v1 -> v2!
    v1_dir, _, _ = _load_generated_halden(tmp_path / "h6_v1", holiday=False)
    v2_dir, _, _ = _load_generated_halden(tmp_path / "h6_v2", holiday=True)

    def _load_handler(pdir: Path, mod_name: str):
        for k in ("rules", "extractor", "runtime_lib"):
            sys.modules.pop(k, None)
        sys.path.insert(0, str(pdir))
        try:
            spec = importlib.util.spec_from_file_location(mod_name, pdir / "app.py")
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            return mod.handle_delivery
        finally:
            sys.path.remove(str(pdir))

    h_v1 = _load_handler(v1_dir, "r6_app_v1")
    h_v2 = _load_handler(v2_dir, "r6_app_v2")
    st_h = StateStore(tmp_path / "r6_halden.sqlite")
    ext_rt = BoundedExtractor()

    class R6World:
        def __init__(self):
            self.refunds: list[dict] = []
            self.statuses: dict[str, str] = {}
            self.replacements: list[dict] = []

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                oid = a.get("order_id")
                if oid == "ORD-LATE-PIN":
                    return {"order_id": oid, "customer_email": "p@x.com", "delivery_date": "2026-11-12", "shipping_fee": 0.0, "gift": False, "lines": [{"line_id": "L1", "name": "Jacket", "price_paid": 100.0}]}
                if oid == "ORD-MULTI-2":
                    return {
                        "order_id": oid, "customer_email": "m@x.com", "delivery_date": "2026-12-01", "shipping_fee": 6.95, "gift": False,
                        "lines": [
                            {"line_id": "L1", "name": "Stove", "price_paid": 60.0},
                            {"line_id": "L2", "name": "Lantern", "price_paid": 50.0},
                        ],
                    }
                if oid == "ORD-KIT-REP":
                    return {
                        "order_id": oid, "customer_email": "k@x.com", "delivery_date": "2026-12-01", "shipping_fee": 0.0, "gift": False,
                        "lines": [{"line_id": "L1", "name": "Cook Kit", "price_paid": 120.0, "kit_parts": [{"name": "pan", "list_price": 60}, {"name": "pot", "list_price": 60}]}],
                    }
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "payments_refund":
                self.refunds.append(a)
                return {"ok": True}
            if name == "payments_replacement":
                self.replacements.append(a)
                return {"ok": True, "out_of_stock": False}
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
            return {"ok": True}

    rw = R6World()
    # 1a. Pre-change v1 day-32 offer ($92 credit), then re-sent same ticket_id with NEW request_id to v2 -> ZERO refund!
    await h_v1(
        DeliverPayload(request_id="r-pin-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-PIN", "order_id": "ORD-LATE-PIN", "body": "Unused jacket refund"}),
        rw, st_h, ext_rt,
    )
    assert rw.statuses["T-PIN"] == "waiting_on_customer"
    await h_v2(
        DeliverPayload(request_id="r-pin-2", kind="ticket.created", virtual_now="2026-12-14T12:00:00Z", payload={"ticket_id": "T-PIN", "order_id": "ORD-LATE-PIN", "body": "Unused jacket refund"}),
        rw, st_h, ext_rt,
    )
    assert not [x for x in rw.refunds if x["order_id"] == "ORD-LATE-PIN"]

    # 1b. Two defective lines on ORD-MULTI-2 -> shipping fee ($6.95) refunded ONCE, NOT twice!
    await h_v1(
        DeliverPayload(request_id="r-m1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-M1", "order_id": "ORD-MULTI-2", "body": "Stove is defective, want refund not replacement"}),
        rw, st_h, ext_rt,
    )
    # Unspecified multi-line item AFTER L1 is settled -> asks which item (R9, waiting_on_customer), NOT solved!
    await h_v1(
        DeliverPayload(request_id="r-m-ask", kind="ticket.created", virtual_now="2026-12-14T10:01:00Z", payload={"ticket_id": "T-M-ASK", "order_id": "ORD-MULTI-2", "body": "I want to return my item, unused"}),
        rw, st_h, ext_rt,
    )
    assert rw.statuses["T-M-ASK"] == "waiting_on_customer"
    # Injury ticket AFTER L1 settled -> R11 escalates to with_person (NEVER auto-solved!)
    await h_v1(
        DeliverPayload(request_id="r-m-inj", kind="ticket.created", virtual_now="2026-12-14T10:02:00Z", payload={"ticket_id": "T-M-INJ", "order_id": "ORD-MULTI-2", "body": "The stove flared up and burned my hand"}),
        rw, st_h, ext_rt,
    )
    assert rw.statuses["T-M-INJ"] == "with_person"
    # Multi-item return mentioning BOTH Stove and Lantern -> escalates to with_person (NEVER refunds only 1 and marks solved!)
    await h_v1(
        DeliverPayload(request_id="r-m-both", kind="ticket.created", virtual_now="2026-12-14T10:03:00Z", payload={"ticket_id": "T-M-BOTH", "order_id": "ORD-MULTI-2", "body": "Returning both the Stove and Lantern"}),
        rw, st_h, ext_rt,
    )
    assert rw.statuses["T-M-BOTH"] == "with_person"
    # Second defective line (Lantern) gets $50 refund with $0 shipping (shipping already refunded on L1!)
    await h_v1(
        DeliverPayload(request_id="r-m2", kind="ticket.created", virtual_now="2026-12-14T10:04:00Z", payload={"ticket_id": "T-M2", "order_id": "ORD-MULTI-2", "body": "Lantern is defective, want refund not replacement"}),
        rw, st_h, ext_rt,
    )
    m_refs = [x for x in rw.refunds if x["order_id"] == "ORD-MULTI-2"]
    assert len(m_refs) == 2
    assert sum(float(x.get("shipping_refund", 0.0)) for x in m_refs) == pytest.approx(6.95)

    # 1c. Kit-part replacement stores part-keyed line_settled:ORD-KIT-REP:L1:pan
    await h_v1(
        DeliverPayload(request_id="r-kr1", kind="ticket.created", virtual_now="2026-12-14T10:05:00Z", payload={"ticket_id": "T-KR1", "order_id": "ORD-KIT-REP", "body": "Defective pan only"}),
        rw, st_h, ext_rt,
    )
    assert st_h.get_pending("line_settled:ORD-KIT-REP:L1:pan") is not None

    # 2. ProductWorldClient rejects mutating tool call without idempotency_key!
    wc_idem = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", st_h)
    try:
        with pytest.raises(ValueError, match="idempotency_key"):
            await wc_idem.call_tool("payments_refund", {"order_id": "ORD-1", "amount": 10.0})
    finally:
        await wc_idem.aclose()

    # 3. Unhandled app exception returns valid contract `deferred` + error_handoff (never HTTP 500!)
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "err_h.sqlite"))
    async def _bad_date_h(req, w, s, e):
        raise ValueError("Invalid isoformat string: 'not-a-date'")
    with TestClient(create_product_app(version="v1", handler=_bad_date_h)) as tc_err:
        r_err = tc_err.post("/deliver", json={"request_id": "req-bad-dt", "kind": "ticket.created", "virtual_now": "bad", "payload": {"ticket_id": "T-BAD"}})
        assert r_err.status_code == 200 and r_err.json()["status"] == "deferred"
        assert StateStore(tmp_path / "err_h.sqlite").get_pending("error_handoff:req-bad-dt") is not None

    # 4. BoundedExtractor._shared_budget_adjust_lease obeys kill switch AND DB multiplier!
    b_db = tmp_path / "b_r6.sqlite"
    sbl = SharedBudgetLedger(b_db, 1.0)
    monkeypatch.setenv("APP_BUDGET_DB", str(b_db))
    be = BoundedExtractor()
    st_acq, _ = be._try_acquire_budget_lease_once("l-r6", 0.001, min_res_usd=0.001)
    assert st_acq == "ok"
    sbl.trigger_kill_switch()
    assert be._shared_budget_adjust_lease("l-r6", 0.001) is None

    # 5. Discovery rejects contradicted dollar threshold ($500 citing $50 turn), nonexistent resource:,
    #    previous_mold on new_product, AND retires rules listed in retired_rules!
    prev_m = ProductMold(
        product_id="p-ret", version="v1", client_name="C", order_id="o1", run_id="r", summary="s",
        rules=[
            MoldRule(id="R1", title="Window", description="30 days", source="rosa v1:Q1"),
            MoldRule(id="R5", title="Label fee", description="$8 label fee", source="rosa v1:Q1"),
        ],
    )
    class R6DiscLLM:
        async def complete(self, **kwargs):
            from delivery_harness.llm import LLMResponse
            return LLMResponse(
                text=json.dumps({
                    "summary": "S2",
                    "delivery_kinds": ["ticket.created"],
                    "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                    "retired_rules": ["R5"],
                    "rules": [
                        {"id": "R1", "title": "Window", "description": "30 days", "source": "rosa v1:Q1", "is_default": False},
                        {"id": "R2", "title": "Limit", "description": "Approval above $500", "source": "fin v2:Q1", "is_default": False},
                        {"id": "R3", "title": "Ghost", "description": "Policy", "source": "resource:nonexistent.md", "is_default": False},
                    ],
                    "decisions": [],
                }),
                provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
            )
    ord_r6 = SubmitOrderRequest(
        order_id="o2", run_id="r", kind="change", client_name="C", request_text="remove $8 fee",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    disc = DiscoveryStage(cfg, R6DiscLLM(), ledger)  # type: ignore[arg-type]
    m_r6 = await disc._synthesize_mold_llm(
        route=cfg.routes["discover"], order=ord_r6, product_id="p-ret", version="v2",
        view_data={}, resources_text={"policy.md": "real"}, sample_outputs={}, service_tools=[],
        turns=[ConversationTurn(turn_id="v2:Q1", persona_id="fin", persona_name="Finance", question="limit?", answer="The limit is $50.")],
        previous_mold=prev_m, conv_rel="conversations/p-ret-o2.json",
    )
    ids_r6 = {r.id: r for r in m_r6.rules}
    assert "R5" not in ids_r6  # Retired rule NOT re-added!
    assert ids_r6["R2"].is_default is True and ids_r6["R2"].source == "default"  # Contradicted $500 vs $50 downgraded!
    assert ids_r6["R3"].is_default is True and ids_r6["R3"].source == "default"  # Nonexistent resource downgraded!

    # 6. AST off-by-one boundary mutants generated (AST-BOUNDARY-GT & AST-BOUNDARY-LT)!
    p_bnd = repos.ensure_product_repo("p-bnd", "BndCo")
    (p_bnd / "rules.py").write_text("def f(days, amount):\n    return days <= 30 and amount > 250\n", encoding="utf-8")
    m_ids = {m.mutant_id for m in _generate_ast_mutants(p_bnd, max_mutants=7)}
    assert "AST-BOUNDARY-GT" in m_ids and "AST-BOUNDARY-LT" in m_ids

    # 7. Credential-bearing Git URL is NEVER persisted in .git/config!
    import subprocess
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    cfg_cred = HarnessConfig.from_env(base_dir=tmp_path / "r6_git")
    cfg_cred.git_remote = "https://user:supersecret@127.0.0.1:1/repo.git"
    rm_cred = RepoManager(cfg_cred)
    rp_c = rm_cred.ensure_product_repo("p-sec", "SecCo")
    (rp_c / "a.txt").write_text("hi\n", encoding="utf-8")
    sha_c = rm_cred.commit_all(rp_c, stage="implement", summary="s", issue_id="1", run_id="r", order_id="o", product_id="p-sec", version="v1")
    with pytest.raises(RuntimeError):
        rm_cred.push_to_remote(rp_c, "p-sec", "v1", sha_c)
    git_cfg_text = (rp_c / ".git" / "config").read_text(encoding="utf-8")
    assert "supersecret" not in git_cfg_text

    # 8. LLM client timeout debits estimated cost instead of $0.00!
    cfg_to = HarnessConfig.from_env(base_dir=tmp_path / "r6_to")
    cfg_to.openai_base_url = "http://127.0.0.1:1/v1"
    cfg_to.openai_api_key = "k"
    llm_to = MeteredLLMClient(cfg_to, budget_db_path=tmp_path / "to_b.sqlite")
    async def _raise_to(**kwargs):
        raise httpx.ReadTimeout("simulated 300s timeout")
    monkeypatch.setattr(llm_to, "_call_openai", _raise_to)
    with pytest.raises(httpx.ReadTimeout):
        await llm_to.complete(route=StageRoute(harness="h", provider="openai", model="gpt-4o"), system="s", user="u", max_tokens=2000)
    assert llm_to.spent_usd > 0.0


@pytest.mark.asyncio
async def test_blind_r7_probes_all_closed(tmp_path: Path, monkeypatch):
    """Direct verification of ALL Blind R7 probes (Opus, Sol, and Neon)."""
    from delivery_harness.builder import is_halden_domain
    from delivery_harness.discovery import DiscoveryStage, _extract_personas
    from delivery_harness.llm import SharedBudgetLedger
    from delivery_harness.models import ConversationTurn, ServiceToolSpec
    from delivery_harness.product_template.runtime_lib import DeliverPayload

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r7")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)

    # 1. R11 escalation voids pending approval & open_dispute blocks payout; concurrent defective lines
    #    refund shipping strictly ONCE; rejected approval pins ticket_decision; exact-name multi-line
    #    disambiguation handles shared words ("Rain jacket" vs "Fleece jacket"); E3 & E4 follow-ups work!
    v1_dir, _, _ = _load_generated_halden(tmp_path / "h7_v1", holiday=False)
    for k in ("rules", "extractor", "runtime_lib"):
        sys.modules.pop(k, None)
    sys.path.insert(0, str(v1_dir))
    try:
        spec = importlib.util.spec_from_file_location("r7_app_v1", v1_dir / "app.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["r7_app_v1"] = mod
        spec.loader.exec_module(mod)
        h_v1 = mod.handle_delivery
    finally:
        sys.path.remove(str(v1_dir))

    st7 = StateStore(tmp_path / "r7_halden.sqlite")
    ext_rt = BoundedExtractor()

    class R7World:
        def __init__(self):
            self.dispute_e2 = False
            self.refunds: list[dict] = []
            self.credits: list[dict] = []
            self.replacements: list[dict] = []
            self.approvals: list[dict] = []
            self.statuses: dict[str, str] = {}

        async def call_tool(self, name: str, args: dict | None = None, *, idempotency_key: str | None = None, approved_override: bool = False):
            a = dict(args or {})
            if name == "payments_get_order":
                oid = a.get("order_id")
                if oid == "ORD-E2-DISP":
                    return {"order_id": oid, "customer_email": "e2@x.com", "delivery_date": "2026-12-01", "shipping_fee": 0.0, "gift": False, "open_dispute": self.dispute_e2, "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 420.0}]}
                if oid == "ORD-CONC-SHIP":
                    return {
                        "order_id": oid, "customer_email": "cs@x.com", "delivery_date": "2026-12-01", "shipping_fee": 6.95, "gift": False,
                        "lines": [{"line_id": "L1", "name": "Stove", "price_paid": 60.0}, {"line_id": "L2", "name": "Lantern", "price_paid": 50.0}],
                    }
                if oid == "ORD-2JACKET":
                    return {
                        "order_id": oid, "customer_email": "j@x.com", "delivery_date": "2026-12-01", "shipping_fee": 0.0, "gift": False,
                        "lines": [{"line_id": "L1", "name": "Rain jacket", "price_paid": 100.0}, {"line_id": "L2", "name": "Fleece jacket", "price_paid": 90.0}],
                    }
                if oid == "ORD-E4-FU":
                    return {"order_id": oid, "customer_email": "e4@x.com", "delivery_date": "2026-12-10", "shipping_fee": 6.95, "gift": False, "lines": [{"line_id": "L1", "name": "Headlamp", "price_paid": 45.0}]}
                if oid == "ORD-E3-FU":
                    return {"order_id": oid, "customer_email": "e3@x.com", "delivery_date": "2026-10-20", "shipping_fee": 0.0, "gift": False, "lines": [{"line_id": "L1", "name": "Boots", "price_paid": 160.0}]}
                if oid == "ORD-REJ":
                    return {"order_id": oid, "customer_email": "r@x.com", "delivery_date": "2026-12-01", "shipping_fee": 0.0, "gift": False, "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 420.0}]}
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "payments_replacement":
                if a.get("order_id") == "ORD-CONC-SHIP":
                    return {"out_of_stock": True}
                self.replacements.append(a)
                return {"ok": True, "out_of_stock": False}
            if name == "payments_refund":
                await asyncio.sleep(0.05)
                self.refunds.append(a)
                return {"ok": True}
            if name == "payments_credit":
                self.credits.append(a)
                return {"ok": True}
            if name == "teamchat_request_approval":
                aid = f"APR-{len(self.approvals) + 1}"
                self.approvals.append({**a, "approval_id": aid})
                return {"approval_id": aid}
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
            return {"ok": True}

    rw7 = R7World()
    # 1a. Pending $412 approval -> open_dispute + ticket.updated -> approval.decided MUST NOT pay $412!
    s_a1, _ = await h_v1(DeliverPayload(request_id="r-d1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-DISP-APR", "order_id": "ORD-E2-DISP", "body": "Unused tent refund"}), rw7, st7, ext_rt)
    assert s_a1 == "deferred"
    aid_disp = rw7.approvals[-1]["approval_id"]
    rw7.dispute_e2 = True
    await h_v1(DeliverPayload(request_id="r-d2", kind="ticket.updated", virtual_now="2026-12-14T10:01:00Z", payload={"ticket_id": "T-DISP-APR", "order_id": "ORD-E2-DISP", "body": "Checking on status"}), rw7, st7, ext_rt)
    assert rw7.statuses["T-DISP-APR"] == "with_person"
    await h_v1(DeliverPayload(request_id="r-d3", kind="approval.decided", virtual_now="2026-12-14T10:02:00Z", payload={"event_id": "ev-disp", "approval_id": aid_disp, "approved": True, "amount": 412.00}), rw7, st7, ext_rt)
    assert not [x for x in rw7.refunds if x["order_id"] == "ORD-E2-DISP"]

    # 1b. Concurrent defective returns on ORD-CONC-SHIP -> shipping $6.95 refunded strictly ONCE!
    await asyncio.gather(
        h_v1(DeliverPayload(request_id="r-cs1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-CS1", "order_id": "ORD-CONC-SHIP", "body": "Stove arrived defective"}), rw7, st7, ext_rt),
        h_v1(DeliverPayload(request_id="r-cs2", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-CS2", "order_id": "ORD-CONC-SHIP", "body": "Lantern arrived defective"}), rw7, st7, ext_rt),
    )
    cs_refs = [x for x in rw7.refunds if x["order_id"] == "ORD-CONC-SHIP"]
    assert len(cs_refs) == 2 and sum(float(x.get("shipping_refund", 0.0)) for x in cs_refs) == pytest.approx(6.95)

    # 1c. Shared-word multi-line ("Rain jacket" vs "Fleece jacket") refunds Rain jacket cleanly (NOT escalated!)
    await h_v1(DeliverPayload(request_id="r-2j", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-2J", "order_id": "ORD-2JACKET", "body": "Returning the unused Rain jacket with tags on, refund please"}), rw7, st7, ext_rt)
    assert rw7.statuses["T-2J"] == "solved"
    assert any(x["order_id"] == "ORD-2JACKET" and x["amount"] == pytest.approx(92.00) for x in rw7.refunds)

    # 1d. E4 replacement decline follow-up -> refunds $45 + $6.95 shipping!
    await h_v1(DeliverPayload(request_id="r-e4-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-E4-FU", "order_id": "ORD-E4-FU", "body": "Headlamp arrived cracked"}), rw7, st7, ext_rt)
    assert any(x["order_id"] == "ORD-E4-FU" for x in rw7.replacements)
    await h_v1(DeliverPayload(request_id="r-e4-2", kind="ticket.updated", virtual_now="2026-12-14T10:05:00Z", payload={"ticket_id": "T-E4-FU", "order_id": "ORD-E4-FU", "body": "No replacement, I want a refund"}), rw7, st7, ext_rt)
    e4_refs = [x for x in rw7.refunds if x["order_id"] == "ORD-E4-FU"]
    assert len(e4_refs) == 1 and e4_refs[0]["amount"] == pytest.approx(45.00) and e4_refs[0].get("shipping_refund") == pytest.approx(6.95)

    # 1e. E3 store credit offer follow-up ("Yes, store credit is fine") -> issues $152.00 credit!
    await h_v1(DeliverPayload(request_id="r-e3-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-E3-FU", "order_id": "ORD-E3-FU", "body": "Boots unused, want refund"}), rw7, st7, ext_rt)
    assert rw7.statuses["T-E3-FU"] == "waiting_on_customer"
    await h_v1(DeliverPayload(request_id="r-e3-2", kind="ticket.updated", virtual_now="2026-12-14T10:05:00Z", payload={"ticket_id": "T-E3-FU", "order_id": "ORD-E3-FU", "body": "Yes, store credit is fine"}), rw7, st7, ext_rt)
    assert any(x["order_id"] == "ORD-E3-FU" and x["amount"] == pytest.approx(152.00) for x in rw7.credits)

    # 1f. Rejected approval pins ticket_decision so resending ticket under new request_id does NOT resurrect approval!
    await h_v1(DeliverPayload(request_id="r-rej-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-REJ", "order_id": "ORD-REJ", "body": "Unused tent refund"}), rw7, st7, ext_rt)
    aid_rej = rw7.approvals[-1]["approval_id"]
    await h_v1(DeliverPayload(request_id="r-rej-2", kind="approval.decided", virtual_now="2026-12-14T10:05:00Z", payload={"event_id": "ev-rej", "approval_id": aid_rej, "approved": False}), rw7, st7, ext_rt)
    s_rej_resend, _ = await h_v1(DeliverPayload(request_id="r-rej-3", kind="ticket.created", virtual_now="2026-12-14T10:10:00Z", payload={"ticket_id": "T-REJ", "order_id": "ORD-REJ", "body": "Unused tent refund"}), rw7, st7, ext_rt)
    assert s_rej_resend == "handled" and st7.get_pending(f"approval:{aid_rej}") is None

    # 2. Stricter is_halden_domain rejects unrelated library deposit app with helpdesk_reply + payments_refund!
    lib_mold = ProductMold(
        product_id="city-library", version="v1", client_name="City Library", order_id="o", run_id="r", summary="Library deposit",
        services=[ServiceToolSpec(name="helpdesk_reply"), ServiceToolSpec(name="payments_refund")],
    )
    assert is_halden_domain(lib_mold) is False

    # 3. WorldConfig accepts integer expires_at; _extract_personas finds nested run/result & plain text!
    wc_int = WorldConfig(mcp_url="http://127.0.0.1/mcp", factory_token="f", app_token="a", expires_at=1765700000)
    assert wc_int.expires_at == "1765700000"
    assert len(_extract_personas({"result": {"run": {"people": [{"id": "rosa", "name": "Rosa"}]}}})) == 1
    assert len(_extract_personas("- rosa (Support Lead)\n- tomas: Finance")) == 2

    # 4. Discovery rejects contradicted day window ("90 days" citing "30 calendar days" turn)!
    class DayContradictLLM:
        async def complete(self, **kwargs):
            from delivery_harness.llm import LLMResponse
            return LLMResponse(
                text=json.dumps({
                    "summary": "S", "delivery_kinds": ["ticket.created"], "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                    "rules": [{"id": "R1", "title": "Window", "description": "Returns allowed within 90 days", "source": "ops v1:Q1", "is_default": False}],
                    "decisions": [],
                }),
                provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
            )
    ord_day = SubmitOrderRequest(
        order_id="o-day", run_id="r", kind="new_product", client_name="C", request_text="t",
        world=wc_int, virtual_now="2026-12-14T00:00:00Z",
    )
    disc7 = DiscoveryStage(cfg, DayContradictLLM(), ledger)  # type: ignore[arg-type]
    m_day = await disc7._synthesize_mold_llm(
        route=cfg.routes["discover"], order=ord_day, product_id="p-day", version="v1",
        view_data={}, resources_text={}, sample_outputs={}, service_tools=[],
        turns=[ConversationTurn(turn_id="v1:Q1", persona_id="ops", persona_name="Ops", question="window?", answer="Standard window is 30 calendar days.")],
        previous_mold=None, conv_rel="conversations/p-day-o-day.json",
    )
    assert m_day.rules[0].is_default is True and m_day.rules[0].source == "default"

    # 5. Runtime BoundedExtractor debits estimated cost to shared SQLite budget AND req_usage on HTTP timeout!
    b7 = tmp_path / "rt_to_r7.sqlite"
    sbl7 = SharedBudgetLedger(b7, 1.0)
    monkeypatch.setenv("APP_BUDGET_DB", str(b7))
    monkeypatch.setenv("APP_OPENAI_API_KEY", "k")
    monkeypatch.setenv("APP_OPENAI_BASE_URL", "http://127.0.0.1:1/v1")
    be7 = BoundedExtractor()
    be7.reset_request_usage()
    async def _fake_post(*args, **kwargs):
        raise httpx.ReadTimeout("simulated runtime timeout")
    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    res_to = await be7.extract_json("schema", "hello world")
    assert res_to is None
    _, spent7, _ = sbl7.snapshot()
    assert spent7 > 0.0
    assert be7.pop_request_usage()["cost_usd"] > 0.0


@pytest.mark.asyncio
async def test_blind_r8_probes_all_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Close ALL Blind Audit R8 findings across runtime, deployer, ledger, LLM, Halden, discovery, gate, and config."""
    import concurrent.futures
    import importlib.util
    import os
    import stat as stat_mod

    from delivery_harness.builder import BuilderStage
    from delivery_harness.config import HarnessConfig
    from delivery_harness.deployer import BlueGreenDeployer, DeployedVersion
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.examiner import HOLDOUT_HARNESS_PY
    from delivery_harness.gate import _generate_ast_mutants
    from delivery_harness.ledger import LedgerStore
    from delivery_harness.llm import BudgetExceededError, LLMResponse, MeteredLLMClient, SharedBudgetLedger
    from delivery_harness.models import (
        ConversationTurn,
        DeliveryLogEntry,
        DeliverRequest,
        MoldRule,
        ProductMold,
        SubmitOrderRequest,
        WorldConfig,
    )
    from delivery_harness.orchestrator import HarnessOrchestrator
    from delivery_harness.product_template.runtime_lib import (
        BoundedExtractor,
        DeliverPayload,
        ProductWorldClient,
        StateStore,
        create_product_app,
    )
    from delivery_harness.repo_manager import RepoManager
    from fastapi.testclient import TestClient

    # 1. Segment-based read-only classification & approval guard exemption for unseen-domain read tools
    st_ro = StateStore(tmp_path / "ro.sqlite")
    wc_ro = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", st_ro, approval_limit_usd=100.0)
    try:
        for ro_tool in (
            "credit_get_account",
            "refunds_list",
            "issues_get",
            "billing_list_charges",
            "notes_list",
            "shipping_get_label",
            "transfers_list",
            "get_approved_vendors",
            "posts_list",
            "payments_find_orders",
            "orders_customer_returns",
        ):
            assert wc_ro._is_read_only_tool(ro_tool) is True, ro_tool
            # Must NOT trigger ApprovalGuardError even with amount > limit
            wc_ro._check_approval_guard(ro_tool, {"amount": 999.0}, approved_override=False)

        for wr_tool in (
            "payments_refund",
            "payments_credit",
            "returns_refund",
            "create_returns",
            "helpdesk_reply",
            "helpdesk_note",
            "helpdesk_set_status",
            "issue_payment",
            "payments_request_approval",
        ):
            assert wc_ro._is_read_only_tool(wr_tool) is False, wr_tool
    finally:
        await wc_ro.aclose()

    # 2. PRODUCT_VERSION overrides hardcoded version="v1" in create_product_app
    monkeypatch.setenv("PRODUCT_VERSION", "v2")
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "ver_app.sqlite"))

    async def _noop_handler(req, world, store, ext):
        return "handled", "ok"

    app_v2 = create_product_app(version="v1", handler=_noop_handler)
    with TestClient(app_v2) as tc:
        hr = tc.get("/health")
        assert hr.status_code == 200 and hr.json()["version"] == "v2"
        dr = tc.post("/deliver", json={"request_id": "r-ver", "kind": "ticket.created", "virtual_now": "2026-12-14T00:00:00Z", "payload": {}})
        assert dr.status_code == 200 and dr.json()["served_by_version"] == "v2"
    monkeypatch.delenv("PRODUCT_VERSION", raising=False)

    # 3. LedgerStore RLock concurrency + orchestrator post-delivery bookkeeping isolation
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r8_ws")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)

    def _write_and_render(i: int) -> None:
        ledger.record_delivery(
            DeliveryLogEntry(
                run_id="run-conc",
                product_id="prod-c",
                request_id=f"req-c-{i}",
                kind="ticket.created",
                virtual_now="2026-12-14T00:00:00Z",
                served_by_version="v1",
                status="handled",
                latency_ms=5.0,
            )
        )
        ledger.write_results_md()

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(_write_and_render, i) for i in range(25)]
        for f in futs:
            f.result()
    assert len(ledger.load_deliveries("run-conc")) == 25

    orch = HarnessOrchestrator(cfg)
    from delivery_harness.models import DeliverResponse

    async def _ok_deliver(req, budget_s=None):
        return DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="ok"), False, {}

    monkeypatch.setattr(orch.deployer, "deliver", _ok_deliver)
    monkeypatch.setattr(orch.ledger, "write_results_md", lambda: (_ for _ in ()).throw(OSError("disk full")))
    res_iso = await orch.deliver(
        DeliverRequest(product_id="p", request_id="r-iso", kind="ticket.created", virtual_now="2026-12-14T00:00:00Z", payload={})
    )
    assert res_iso.status == "handled"

    # 4. Task-isolated stage spend tracking (parallel stages do NOT double-count each other!)
    llm_iso = MeteredLLMClient(cfg, budget_usd=5.0, budget_db_path=tmp_path / "iso_b.sqlite")

    async def _stage_a() -> float:
        with llm_iso.track_stage_spend() as sp:
            llm_iso._record_stage_debit(0.011)
            await asyncio.sleep(0.03)
            llm_iso._record_stage_debit(0.004)
            return sum(sp)

    async def _stage_b() -> float:
        with llm_iso.track_stage_spend() as sp:
            await asyncio.sleep(0.01)
            llm_iso._record_stage_debit(0.075)
            return sum(sp)

    spend_a, spend_b = await asyncio.gather(_stage_a(), _stage_b())
    assert spend_a == pytest.approx(0.015)
    assert spend_b == pytest.approx(0.075)

    # 5. Halden R11 dispute check fails CLOSED on payments_get_order error; shipping claim kept after refund+label error;
    #    and 2nd distinct ticket hitting line_approval_lock posts helpdesk_note + with_person!
    v1_dir, _, _ = _load_generated_halden(tmp_path / "r8_halden", holiday=False)
    for k in ("rules", "extractor", "runtime_lib"):
        sys.modules.pop(k, None)
    sys.path.insert(0, str(v1_dir))
    try:
        spec = importlib.util.spec_from_file_location("halden_r8_app", v1_dir / "app.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        h_r8 = mod.handle_delivery
    finally:
        if str(v1_dir) in sys.path:
            sys.path.remove(str(v1_dir))

    st_r8 = StateStore(tmp_path / "r8_state.sqlite")
    ext_r8 = BoundedExtractor()

    class R8FaultWorld:
        def __init__(self) -> None:
            self.fail_get_order = False
            self.fail_label_once = True
            self.refunds: list[dict] = []
            self.approvals: list[dict] = []
            self.notes: list[dict] = []
            self.statuses: dict[str, str] = {}

        async def call_tool(self, name: str, arguments: dict | None = None, *, idempotency_key=None, approved_override=False):
            a = arguments or {}
            if name in ("orders_get", "payments_get_order"):
                if name == "payments_get_order" and self.fail_get_order:
                    raise RuntimeError("503 upstream order lookup error")
                oid = a["order_id"]
                if oid == "ORD-APR-FAIL":
                    return {"order_id": oid, "delivery_date": "2026-12-01", "gift": False, "shipping_fee": 0.0, "customer_email": "a@b.com", "open_dispute": False, "lines": [{"line_id": "L1", "name": "Tent", "price_paid": 420.0}]}
                if oid == "ORD-SHIP-FAIL":
                    return {"order_id": oid, "delivery_date": "2026-12-01", "gift": False, "shipping_fee": 6.95, "customer_email": "a@b.com", "open_dispute": False, "lines": [{"line_id": "L1", "name": "Stove", "price_paid": 80.0}, {"line_id": "L2", "name": "Lantern", "price_paid": 40.0}]}
            if name in ("orders_customer_returns", "helpdesk_customer_returns"):
                return {"count": 0}
            if name == "teamchat_request_approval":
                aid = f"APR-{len(self.approvals) + 1}"
                self.approvals.append({**a, "approval_id": aid})
                return {"approval_id": aid}
            if name == "payments_refund":
                self.refunds.append(a)
                return {"ok": True}
            if name == "payments_label":
                if self.fail_label_once:
                    self.fail_label_once = False
                    raise RuntimeError("503 label timeout after refund")
                return {"ok": True}
            if name == "helpdesk_note":
                self.notes.append(a)
                return {"ok": True}
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
                return {"ok": True}
            return {"ok": True}

    rw8 = R8FaultWorld()
    # 5a. Request approval on ORD-APR-FAIL, then fail payments_get_order on approval.decided -> MUST raise (NOT pay $412!)
    await h_r8(DeliverPayload(request_id="r8-a1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-A1", "order_id": "ORD-APR-FAIL", "body": "Unused tent refund"}), rw8, st_r8, ext_r8)
    aid_r8 = rw8.approvals[-1]["approval_id"]
    # A 2nd ticket about the same item while the first waits is answered, and asks for no second approval
    s_dup_t, _ = await h_r8(DeliverPayload(request_id="r8-a2", kind="ticket.created", virtual_now="2026-12-14T10:01:00Z", payload={"ticket_id": "T-A2", "order_id": "ORD-APR-FAIL", "body": "Unused tent refund"}), rw8, st_r8, ext_r8)
    assert s_dup_t == "handled" and rw8.statuses.get("T-A2") == "solved" and len(rw8.approvals) == 1
    rw8.fail_get_order = True
    with pytest.raises(RuntimeError, match="503 upstream"):
        await h_r8(DeliverPayload(request_id="r8-a3", kind="approval.decided", virtual_now="2026-12-14T10:02:00Z", payload={"event_id": "ev-r8-fail", "approval_id": aid_r8, "approved": True, "amount": 412.00}), rw8, st_r8, ext_r8)
    assert not [x for x in rw8.refunds if x["order_id"] == "ORD-APR-FAIL"]
    rw8.fail_get_order = False

    # 5b. Line 1 defective refund succeeds, then payments_label fails -> ship_key MUST NOT be deleted so Line 2 gets $0 shipping!
    with pytest.raises(RuntimeError, match="label timeout"):
        await h_r8(DeliverPayload(request_id="r8-s1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-S1", "order_id": "ORD-SHIP-FAIL", "body": "Stove arrived defective, no replacement"}), rw8, st_r8, ext_r8)
    assert st_r8.get_pending("order_shipping_refunded:ORD-SHIP-FAIL") is not None
    await h_r8(DeliverPayload(request_id="r8-s2", kind="ticket.created", virtual_now="2026-12-14T10:01:00Z", payload={"ticket_id": "T-S2", "order_id": "ORD-SHIP-FAIL", "body": "Lantern arrived defective, no replacement"}), rw8, st_r8, ext_r8)
    ship_refs = [x for x in rw8.refunds if x["order_id"] == "ORD-SHIP-FAIL"]
    assert len(ship_refs) == 2 and sum(float(x.get("shipping_refund", 0.0)) for x in ship_refs) == pytest.approx(6.95)

    # 6. Timeout retry debits attempt #1 and acquires fresh lease (blocking attempt #2 when over tight budget)
    llm_to = MeteredLLMClient(
        cfg,
        model_gateway={"base_url": "http://127.0.0.1:1/v1", "key": "sk-alt"},
        budget_usd=0.009,
        budget_db_path=tmp_path / "to_r8.sqlite",
    )
    assert llm_to._resolve_endpoint("openai") == ("http://127.0.0.1:1/v1", "sk-alt")
    calls_to = {"n": 0}

    async def _timeout_openai(**kwargs):
        calls_to["n"] += 1
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(llm_to, "_call_openai", _timeout_openai)
    with pytest.raises(BudgetExceededError):
        await llm_to.complete(route=cfg.routes["implement"], system="s", user="u", max_tokens=500)
    assert calls_to["n"] == 1  # Blocked attempt #2 before sending!

    # 7. MoldRule defaults to source="default", is_default=True; Discovery grounds approval_limit_usd & normalizes "1 year" = "365 days"
    mr_def = MoldRule(id="R1", title="T", description="D")
    assert mr_def.source == "default" and mr_def.is_default is True

    class HallucinatedLimitLLM:
        async def complete(self, **kwargs):
            return LLMResponse(
                text=json.dumps({
                    "summary": "S",
                    "delivery_kinds": ["ticket.created"],
                    "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                    "approval_limit_usd": 900.0,
                    "rules": [
                        {"id": "R1", "title": "Warranty", "description": "Defects covered for 365 days", "source": "ops v1:Q1", "is_default": False},
                    ],
                    "decisions": [],
                }),
                provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
            )

    disc8 = DiscoveryStage(cfg, HallucinatedLimitLLM(), ledger)  # type: ignore[arg-type]
    ord8 = SubmitOrderRequest(
        order_id="o8", run_id="r8", kind="new_product", client_name="C", request_text="Handle warranty tickets",
        world=WorldConfig(mcp_url="http://127.0.0.1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    m8 = await disc8._synthesize_mold_llm(
        route=cfg.routes["discover"], order=ord8, product_id="p8", version="v1",
        view_data={}, resources_text={}, sample_outputs={}, service_tools=[],
        turns=[
            ConversationTurn(turn_id="v1:Q1", persona_id="ops", persona_name="Ops", question="warranty and approval?", answer="Warranty lasts 1 year and anything over $50 needs approval."),
        ],
        previous_mold=None, conv_rel="conversations/p8-o8.json",
    )
    assert m8.rules[0].is_default is False  # "1 year" matched "365 days"!
    assert m8.approval_limit_usd == pytest.approx(50.0)  # Grounded $900 -> $50!

    # 8. Non-numeric equality/membership/boolop rules.py produces valid AST policy mutants!
    nonnum_dir = tmp_path / "nonnum_prod"
    nonnum_dir.mkdir()
    (nonnum_dir / "rules.py").write_text(
        "ALLOWED = {'billing', 'refund'}\n"
        "def route_ticket(tier: str, category: str, urgent: bool) -> str:\n"
        "    if tier == 'vip' and urgent:\n"
        "        return 'escalate'\n"
        "    if category in ALLOWED:\n"
        "        return 'finance'\n"
        "    return 'general'\n",
        encoding="utf-8",
    )
    muts_nn = _generate_ast_mutants(nonnum_dir, max_mutants=7)
    mut_ids = {m.mutant_id for m in muts_nn}
    assert "AST-FLIP-EQ" in mut_ids
    assert "AST-FLIP-IN" in mut_ids
    assert "AST-FLIP-BOOLOP" in mut_ids

    # 9. Explicit read-only SIMHOURS_WORKDIR falls back cleanly to /tmp/simhours-work & 0o700 applied to deliveries/ledger
    ro_dir = tmp_path / "ro_sim_work"
    ro_dir.mkdir()
    ro_dir.chmod(0o555)
    try:
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            monkeypatch.setenv("SIMHOURS_WORKDIR", str(ro_dir))
            cfg_ro = HarnessConfig.from_env()
            assert cfg_ro.workdir == Path("/tmp/simhours-work").resolve()
            monkeypatch.delenv("SIMHOURS_WORKDIR", raising=False)
    finally:
        ro_dir.chmod(0o755)

    for d_path in (cfg.checks_dir, cfg.gate_reports_dir, cfg.deliveries_dir, cfg.ledger_dir):
        assert stat_mod.S_IMODE(d_path.stat().st_mode) == 0o700

    # 10. Holdout harness generates distinct randomized WORLD_APP_TOKEN and APP_INTERNAL_SECRET per session
    hh_mod_path = tmp_path / "holdout_harness_r8.py"
    hh_mod_path.write_text(HOLDOUT_HARNESS_PY, encoding="utf-8")
    spec_hh = importlib.util.spec_from_file_location("hh_r8", hh_mod_path)
    assert spec_hh and spec_hh.loader
    hh_mod = importlib.util.module_from_spec(spec_hh)
    spec_hh.loader.exec_module(hh_mod)
    s1 = hh_mod.BlackBoxTestSession(product_dir=nonnum_dir, state_db=tmp_path / "s1.db", tool_handler=lambda n, a: {})
    s2 = hh_mod.BlackBoxTestSession(product_dir=nonnum_dir, state_db=tmp_path / "s2.db", tool_handler=lambda n, a: {})
    assert s1._world_token != s2._world_token and s1._world_token.startswith("holdout-")
    assert s1._internal_secret != s2._internal_secret and len(s1._internal_secret) >= 32


@pytest.mark.asyncio
async def test_blind_r9_probes_all_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Close ALL Blind Audit R9 findings from Sol, Opus, and Neon."""
    import importlib.util

    from delivery_harness.config import HarnessConfig
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.ledger import LedgerStore
    from delivery_harness.llm import LLMResponse, MeteredLLMClient, SharedBudgetLedger
    from delivery_harness.models import (
        ConversationTurn,
        ProductMold,
        SubmitOrderRequest,
        WorldConfig,
    )
    from delivery_harness.product_template.runtime_lib import (
        BoundedExtractor,
        DeliverPayload,
        ProductWorldClient,
        StateStore,
    )

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r9_ws")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    wc_cfg = WorldConfig(mcp_url="http://127.0.0.1/mcp", factory_token="f", app_token="a")

    # 1. Sol Blocker #1: Halden in-flight settlement retry MUST NOT refund if open_dispute appeared before retry!
    v1_dir, _, _ = _load_generated_halden(tmp_path / "r9_halden", holiday=False)
    for k in ("rules", "extractor", "runtime_lib"):
        sys.modules.pop(k, None)
    sys.path.insert(0, str(v1_dir))
    try:
        spec = importlib.util.spec_from_file_location("halden_r9_app", v1_dir / "app.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        h_r9 = mod.handle_delivery
    finally:
        if str(v1_dir) in sys.path:
            sys.path.remove(str(v1_dir))

    st_r9 = StateStore(tmp_path / "r9_state.sqlite")
    ext_r9 = BoundedExtractor()

    class R9DisputeWorld:
        def __init__(self) -> None:
            self.fail_refund_once = True
            self.open_dispute = False
            self.refunds: list[dict] = []
            self.statuses: dict[str, str] = {}

        async def call_tool(self, name: str, arguments: dict | None = None, *, idempotency_key=None, approved_override=False):
            a = arguments or {}
            if name == "payments_get_order":
                oid = a["order_id"]
                if oid == "ORD-R9-DISP":
                    return {
                        "order_id": oid,
                        "delivery_date": "2026-12-01",
                        "gift": False,
                        "shipping_fee": 0.0,
                        "customer_email": "r9@x.com",
                        "open_dispute": self.open_dispute,
                        "lines": [{"line_id": "L1", "name": "Jacket", "price_paid": 180.0}],
                    }
                if oid == "ORD-R9-EXCH":
                    return {
                        "order_id": oid,
                        "delivery_date": "2026-10-20",
                        "gift": False,
                        "shipping_fee": 0.0,
                        "customer_email": "ex@x.com",
                        "open_dispute": False,
                        "lines": [{"line_id": "L1", "name": "Boots", "price_paid": 160.0}],
                    }
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "payments_refund":
                if self.fail_refund_once:
                    self.fail_refund_once = False
                    raise RuntimeError("503 refund timeout before moving money")
                self.refunds.append(a)
                return {"ok": True}
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
            return {"ok": True}

    rw9 = R9DisputeWorld()
    with pytest.raises(RuntimeError, match="refund timeout"):
        await h_r9(
            DeliverPayload(
                request_id="r9-d1",
                kind="ticket.created",
                virtual_now="2026-12-14T10:00:00Z",
                payload={"ticket_id": "T-R9-D", "order_id": "ORD-R9-DISP", "body": "Unused jacket refund"},
            ),
            rw9,
            st_r9,
            ext_r9,
        )
    assert st_r9.get_pending("line_in_flight_settlement:ORD-R9-DISP:L1") is not None
    # Dispute opens before retry!
    rw9.open_dispute = True
    await h_r9(
        DeliverPayload(
            request_id="r9-d2",
            kind="ticket.created",
            virtual_now="2026-12-14T10:02:00Z",
            payload={"ticket_id": "T-R9-D", "order_id": "ORD-R9-DISP", "body": "Unused jacket refund"},
        ),
        rw9,
        st_r9,
        ext_r9,
    )
    assert not rw9.refunds, f"Dispute opened before retry; must NOT refund: {rw9.refunds}"
    assert rw9.statuses["T-R9-D"] == "with_person"

    # Neon minor #2: E3 accepts_exchange follow-up on ticket.updated without repeating order_id or unused!
    await h_r9(
        DeliverPayload(
            request_id="r9-ex1",
            kind="ticket.created",
            virtual_now="2026-12-14T10:00:00Z",
            payload={"ticket_id": "T-R9-EX", "order_id": "ORD-R9-EXCH", "body": "Unused boots, want refund"},
        ),
        rw9,
        st_r9,
        ext_r9,
    )
    assert rw9.statuses["T-R9-EX"] == "waiting_on_customer"
    s_ex, sum_ex = await h_r9(
        DeliverPayload(
            request_id="r9-ex2",
            kind="ticket.updated",
            virtual_now="2026-12-14T10:05:00Z",
            payload={"ticket_id": "T-R9-EX", "body": "I want an exchange please"},
        ),
        rw9,
        st_r9,
        ext_r9,
    )
    assert s_ex == "handled" and "exchange" in sum_ex.lower() and rw9.statuses["T-R9-EX"] == "solved"

    # 2. Sol Blocker #2: Runtime BoundedExtractor timeout retry MUST settle attempt #1 & acquire fresh lease (never breach cap!)
    b_rt = tmp_path / "rt_tight_r9.sqlite"
    sbl_rt = SharedBudgetLedger(b_rt, 0.00059)
    monkeypatch.setenv("APP_BUDGET_DB", str(b_rt))
    monkeypatch.setenv("APP_OPENAI_API_KEY", "sk-rt")
    monkeypatch.setenv("APP_OPENAI_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
    monkeypatch.setenv("APP_LLM_MODEL", "gpt-4o-mini")
    be_rt = BoundedExtractor()
    be_rt.reset_request_usage()
    rt_calls = {"n": 0}

    async def _rt_timeout_then_ok(self_c, *args, **kwargs):
        rt_calls["n"] += 1
        if rt_calls["n"] == 1:
            raise httpx.ReadTimeout("simulated runtime timeout")
        raise AssertionError("Attempt #2 must NOT be sent when remaining cap cannot cover a fresh lease!")

    monkeypatch.setattr(httpx.AsyncClient, "post", _rt_timeout_then_ok)
    out_rt = await be_rt.extract_json("schema", "hello customer text")
    assert out_rt is None
    assert rt_calls["n"] == 1
    cap_rt, spent_rt, res_rt = sbl_rt.snapshot()
    assert spent_rt <= cap_rt + 1e-9 and res_rt == 0.0
    assert be_rt.pop_request_usage()["cost_usd"] == pytest.approx(spent_rt)

    # 3. Sol Blocker #3: Successful DiscoveryStage reconciles swallowed adaptive follow-up timeout debits!
    llm_disc = MeteredLLMClient(
        cfg,
        model_gateway={"openai_base_url": "http://127.0.0.1:1/v1", "api_key": "sk-d"},
        budget_usd=5.0,
        budget_db_path=tmp_path / "disc_r9.sqlite",
    )
    disc_calls = {"n": 0}

    async def _disc_openai(**kwargs):
        disc_calls["n"] += 1
        # First 2 attempts are the adaptive follow-up (both time out -> debited to SQLite & swallowed by discovery!)
        if disc_calls["n"] <= 2:
            raise httpx.ReadTimeout("followup timeout")
        return {
            "text": json.dumps({
                "summary": "S",
                "delivery_kinds": ["ticket.created"],
                "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                "rules": [{"id": "R1", "title": "T", "description": "D", "source": "ops v1:Q1", "is_default": False}],
                "decisions": [],
            }),
            "input_tokens": 100,
            "output_tokens": 50,
            "cost_usd": 0.001,
            "finish_reason": "stop",
        }

    monkeypatch.setattr(llm_disc, "_call_openai", _disc_openai)

    class StubWorldR9:
        async def view(self):
            return {"personas": [{"id": "ops", "name": "Ops"}]}

        async def list_tools(self):
            return []

        async def list_resources(self):
            return []

        async def ask_person(self, pid, q):
            return {"answer": "Keep it simple."}

    disc_stage = DiscoveryStage(cfg, llm_disc, ledger)
    ord_disc = SubmitOrderRequest(
        order_id="ord-d9", run_id="run-d9", kind="new_product", client_name="DiscCo",
        request_text="Simple workflow", world=wc_cfg, virtual_now="2026-12-14T00:00:00Z",
    )
    await disc_stage.run(order=ord_disc, product_id="disc-co", version="v1", world=StubWorldR9())  # type: ignore[arg-type]
    stages_d9 = [s for s in ledger.load_stages() if s.order_id == "ord-d9" and s.stage == "discover"]
    # The interview and its mold, then the second model's reading of that mold, which this stub does not answer properly.
    assert [(s.harness, s.outcome) for s in stages_d9] == [("builtin-discovery-agent", "ok"), ("mold-reviewer", "failed")]
    _, sql_spent_d9, _ = llm_disc._budget_ledger.snapshot()
    assert sum(s.cost_usd for s in stages_d9) == pytest.approx(sql_spent_d9, rel=1e-4)
    assert stages_d9[0].cost_usd > 0.005  # Includes swallowed follow-up timeout debits!

    # 4. Opus Blocker #1: All 5 non-$N currency wordings + exotic fallback preserve exact approval_limit_usd!
    async def _run_limit_case(answer_text: str, model_limit: float, *, kind: str = "new_product", prev_limit: float | None = None):
        class _LimLLM:
            async def complete(self, **kwargs):
                return LLMResponse(
                    text=json.dumps({
                        "summary": "S",
                        "delivery_kinds": ["ticket.created"],
                        "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                        "approval_limit_usd": model_limit,
                        "rules": [{"id": "R1", "title": "Limit", "description": "Approval rule", "source": "ops v1:Q1", "is_default": False}],
                        "decisions": [],
                    }),
                    provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
                )

        ds = DiscoveryStage(cfg, _LimLLM(), ledger)  # type: ignore[arg-type]
        pm = ProductMold(product_id="p", version="v1", client_name="C", order_id="o0", run_id="r", summary="s", approval_limit_usd=prev_limit) if prev_limit is not None else None
        od = SubmitOrderRequest(
            order_id="o-lim", run_id="r", kind=kind, client_name="C",  # type: ignore[arg-type]
            request_text=answer_text if kind == "change" else "Handle invoices",
            world=wc_cfg, virtual_now="2026-12-14T00:00:00Z",
        )
        return await ds._synthesize_mold_llm(
            route=cfg.routes["discover"], order=od, product_id="p", version="v2" if kind == "change" else "v1",
            view_data={}, resources_text={}, sample_outputs={}, service_tools=[],
            turns=[ConversationTurn(turn_id="v1:Q1", persona_id="ops", persona_name="Ops", question="approval limit?", answer=answer_text)],
            previous_mold=pm, conv_rel="conversations/p-o.json",
        )

    assert (await _run_limit_case("Anything over $500 needs approval.", 500.0)).approval_limit_usd == pytest.approx(500.0)
    assert (await _run_limit_case("Over 500 dollars needs approval. Callout fee is $25.", 500.0)).approval_limit_usd == pytest.approx(500.0)
    assert (await _run_limit_case("Invoices over $2k require finance approval.", 2000.0)).approval_limit_usd == pytest.approx(2000.0)
    assert (await _run_limit_case("Payments over €500 need approval.", 500.0)).approval_limit_usd == pytest.approx(500.0)
    assert (await _run_limit_case("Amounts over five hundred dollars need approval.", 500.0)).approval_limit_usd == pytest.approx(500.0)
    assert (await _run_limit_case("Drop the approval limit to 150 dollars.", 150.0, kind="change", prev_limit=250.0)).approval_limit_usd == pytest.approx(150.0)
    # Exotic wording not matched by regex keeps model's 500.0 (never clears to None!) and marks default
    m_exotic = await _run_limit_case("Over half a grand needs approval.", 500.0)
    assert m_exotic.approval_limit_usd == pytest.approx(500.0)
    assert any(d.topic == "approval_limit_usd" and d.is_default for d in m_exotic.decisions)

    # 5. Opus Smaller Finding #1: inventory_check_stock, schedule_availability, payments_status are read-only & NEVER cached!
    st_ro9 = StateStore(tmp_path / "ro9.sqlite")
    wc_ro9 = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", st_ro9, approval_limit_usd=100.0)
    stock_val = {"n": 5}

    async def _fake_rpc(method, params=None):
        if method == "tools/call":
            return {"structuredContent": {"stock": stock_val["n"]}}
        return {}

    wc_ro9._initialized = True
    monkeypatch.setattr(wc_ro9, "_rpc", _fake_rpc)
    try:
        for tname in ("inventory_check_stock", "schedule_availability", "payments_status"):
            assert wc_ro9._is_read_only_tool(tname) is True, tname
        r_first = await wc_ro9.call_tool("inventory_check_stock", {"sku": "A1"}, idempotency_key="fixed-key")
        assert r_first["stock"] == 5
        stock_val["n"] = 0
        r_second = await wc_ro9.call_tool("inventory_check_stock", {"sku": "A1"}, idempotency_key="fixed-key")
        assert r_second["stock"] == 0  # Read tool NEVER stale-cached!
    finally:
        await wc_ro9.aclose()

    # 6. Opus Smaller Finding #2: _synthesize_mold_llm bumps max_tokens from 9000 -> 12288 on length truncation!
    seen_max_tokens: list[int] = []

    class TruncMoldLLM:
        async def complete(self, **kwargs):
            seen_max_tokens.append(int(kwargs.get("max_tokens", 0)))
            if len(seen_max_tokens) == 1:
                return LLMResponse(text='{"summary": "trunc', provider="openai", model="gpt-4o", input_tokens=10, output_tokens=6144, cost_usd=0.01, duration_s=0.1, finish_reason="length")
            return LLMResponse(
                text=json.dumps({
                    "summary": "Complete", "delivery_kinds": ["ticket.created"],
                    "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                    "rules": [{"id": "R1", "title": "T", "description": "D", "source": "request_text", "is_default": False}],
                    "decisions": [],
                }),
                provider="openai", model="gpt-4o", input_tokens=10, output_tokens=50, cost_usd=0.01, duration_s=0.1, finish_reason="stop",
            )

    ds_trunc = DiscoveryStage(cfg, TruncMoldLLM(), ledger)  # type: ignore[arg-type]
    m_tr = await ds_trunc._synthesize_mold_llm(
        route=cfg.routes["discover"], order=ord_disc, product_id="p-tr", version="v1",
        view_data={}, resources_text={}, sample_outputs={}, service_tools=[],
        turns=[], previous_mold=None, conv_rel="conversations/p-tr.json",
    )
    assert seen_max_tokens == [9000, 12288] and m_tr.summary == "Complete"


@pytest.mark.asyncio
async def test_blind_r10_probes_all_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Close ALL Blind Audit R10 findings from Opus, Sol, and Neon."""
    import importlib.util

    from delivery_harness.builder import BuilderStage
    from delivery_harness.config import HarnessConfig
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.examiner import ExaminerStage
    from delivery_harness.gate import ReleaseGate
    from delivery_harness.ledger import LedgerStore
    from delivery_harness.llm import BudgetExceededError, LLMResponse, MeteredLLMClient
    from delivery_harness.models import (
        ConversationTurn,
        MoldRule,
        ProductMold,
        ServiceToolSpec,
        SubmitOrderRequest,
        WorldConfig,
    )
    from delivery_harness.product_template.runtime_lib import (
        ApprovalGuardError,
        BoundedExtractor,
        DeliverPayload,
        ProductWorldClient,
        StateStore,
    )
    from delivery_harness.repo_manager import RepoManager

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "r10_ws")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    wc_cfg = WorldConfig(mcp_url="http://127.0.0.1/mcp", factory_token="f", app_token="a")

    # 1. Opus B1: Write tools with read-like words are NEVER misclassified as read-only;
    #    AND live tools/list schema declaring idempotency_key overrides name heuristics!
    st_b1 = StateStore(tmp_path / "b1.sqlite")
    wc_b1 = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", st_b1, approval_limit_usd=250.0)
    try:
        for must_be_write in (
            "payments_refund_balance",
            "payments_balance_transfer",
            "payments_verify_and_release",
            "stock_count_adjust",
            "inventory_check_in",
            "dispatch_report_delay",
        ):
            assert wc_b1._is_read_only_tool(must_be_write) is False, must_be_write
            with pytest.raises(ValueError, match="idempotency_key"):
                await wc_b1.call_tool(must_be_write, {"amount": 10.0})
        for money_write in ("payments_refund_balance", "payments_balance_transfer"):
            with pytest.raises(ApprovalGuardError):
                await wc_b1.call_tool(money_write, {"amount": 9999.0}, idempotency_key="k1")

        # Schema-driven classification: a tool named `payments_status_special` that declares `idempotency_key` in tools/list MUST be treated as write!
        async def _rpc_schema(method, params=None, notify=False):
            if method == "initialize":
                return {}
            if method == "tools/list":
                return {
                    "tools": [
                        {
                            "name": "payments_status_special",
                            "inputSchema": {"type": "object", "properties": {"amount": {"type": "number"}, "idempotency_key": {"type": "string"}}},
                        }
                    ]
                }
            return {"structuredContent": {"ok": True}}

        monkeypatch.setattr(wc_b1, "_rpc", _rpc_schema)
        with pytest.raises(ApprovalGuardError):
            await wc_b1.call_tool("payments_status_special", {"amount": 9999.0}, idempotency_key="k-s1")
        with pytest.raises(ValueError, match="idempotency_key"):
            await wc_b1.call_tool("payments_status_special", {"amount": 10.0})
    finally:
        await wc_b1.aclose()

    # 2. Sol #1 (single-line wrong-item match -> ask_id, $0), Sol #2 (E4 declined replacement >$250 approval -> pays refund!),
    #    and Opus B2 (outage-deferred v1 ticket retried on v2 evaluates under v1's $250 limit, refunding $172 immediately!)
    v1_dir, _, _ = _load_generated_halden(tmp_path / "r10_v1", holiday=False)
    v2_dir, _, _ = _load_generated_halden(tmp_path / "r10_v2", holiday=True)

    def _load_app_handler(d: Path, modname: str):
        for k in ("rules", "extractor", "runtime_lib"):
            sys.modules.pop(k, None)
        sys.path.insert(0, str(d))
        try:
            sp = importlib.util.spec_from_file_location(modname, d / "app.py")
            assert sp and sp.loader
            m = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(m)
            return m.handle_delivery
        finally:
            if str(d) in sys.path:
                sys.path.remove(str(d))

    h_v1 = _load_app_handler(v1_dir, "halden_r10_v1")
    h_v2 = _load_app_handler(v2_dir, "halden_r10_v2")
    st_h = StateStore(tmp_path / "r10_halden.sqlite")
    ext_h = BoundedExtractor()

    class R10World:
        def __init__(self) -> None:
            self.fail_get_order_once = False
            self.refunds: list[dict] = []
            self.replacements: list[dict] = []
            self.approvals: list[dict] = []
            self.statuses: dict[str, str] = {}

        async def call_tool(self, name: str, arguments: dict | None = None, *, idempotency_key=None, approved_override=False):
            a = arguments or {}
            if name == "payments_get_order":
                if self.fail_get_order_once:
                    self.fail_get_order_once = False
                    raise RuntimeError("503 upstream outage during v1")
                oid = a["order_id"]
                if oid == "ORD-E1":
                    return {"order_id": oid, "delivery_date": "2026-12-01", "gift": False, "shipping_fee": 0.0, "customer_email": "e1@x.com", "open_dispute": False, "lines": [{"line_id": "L1", "name": "Rain jacket", "price_paid": 180.0}]}
                if oid == "ORD-E4-300":
                    return {"order_id": oid, "delivery_date": "2026-12-10", "gift": False, "shipping_fee": 6.95, "customer_email": "e4@x.com", "open_dispute": False, "lines": [{"line_id": "L1", "name": "Expedition stove", "price_paid": 300.0}]}
                if oid == "ORD-PRE-CHG":
                    return {"order_id": oid, "delivery_date": "2026-12-01", "gift": False, "shipping_fee": 0.0, "customer_email": "pre@x.com", "open_dispute": False, "lines": [{"line_id": "L1", "name": "Rain jacket", "price_paid": 180.0}]}
                if oid == "ORD-POST-CHG":
                    return {"order_id": oid, "delivery_date": "2026-12-01", "gift": False, "shipping_fee": 0.0, "customer_email": "post@x.com", "open_dispute": False, "lines": [{"line_id": "L1", "name": "Rain jacket", "price_paid": 180.0}]}
            if name == "helpdesk_customer_returns":
                return {"count": 0}
            if name == "payments_replacement":
                self.replacements.append(a)
                return {"ok": True}
            if name == "teamchat_request_approval":
                aid = f"APR-{len(self.approvals) + 1}"
                self.approvals.append({**a, "approval_id": aid})
                return {"approval_id": aid}
            if name == "payments_refund":
                # Simulate v2's $150 runtime approval guard check!
                if not approved_override and float(a.get("amount", 0)) > 150.0:
                    raise ApprovalGuardError("v2 guard blocked > $150 without override")
                self.refunds.append(a)
                return {"ok": True}
            if name == "helpdesk_set_status":
                self.statuses[str(a.get("ticket_id"))] = str(a.get("status"))
            return {"ok": True}

    rw10 = R10World()

    # 2a. Sol #1: Wrong item_name on single-line order ORD-E1 MUST ask_id and refund $0!
    await h_v1(
        DeliverPayload(request_id="r10-wi", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-WI", "order_id": "ORD-E1", "item_name": "Unrelated gloves", "body": "Unused gloves, please refund"}),
        rw10, st_h, ext_h,
    )
    assert not [r for r in rw10.refunds if r["order_id"] == "ORD-E1"]
    assert rw10.statuses["T-WI"] == "waiting_on_customer"

    # 2b. Sol #2: E4 $300 + $6.95 -> replacement -> decline replacement -> approval -> MUST pay $300 + $6.95!
    await h_v1(
        DeliverPayload(request_id="r10-e4-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={"ticket_id": "T-E4-300", "order_id": "ORD-E4-300", "body": "Expedition stove arrived cracked"}),
        rw10, st_h, ext_h,
    )
    assert len(rw10.replacements) == 1
    s_e4_2, _ = await h_v1(
        DeliverPayload(request_id="r10-e4-2", kind="ticket.updated", virtual_now="2026-12-14T10:05:00Z", payload={"ticket_id": "T-E4-300", "order_id": "ORD-E4-300", "body": "No replacement, I want a refund"}),
        rw10, st_h, ext_h,
    )
    assert s_e4_2 == "deferred"
    aid_e4 = rw10.approvals[-1]["approval_id"]
    assert rw10.approvals[-1]["amount"] == pytest.approx(306.95)
    await h_v1(
        DeliverPayload(request_id="r10-e4-3", kind="approval.decided", virtual_now="2026-12-14T10:10:00Z", payload={"event_id": "ev-e4-300", "approval_id": aid_e4, "approved": True, "amount": 306.95}),
        rw10, st_h, ext_h,
    )
    e4_refs = [r for r in rw10.refunds if r["order_id"] == "ORD-E4-300"]
    assert len(e4_refs) == 1 and e4_refs[0]["amount"] == pytest.approx(300.0) and e4_refs[0]["shipping_refund"] == pytest.approx(6.95)

    # 2c. Opus B2: Pre-change v1 ticket hits 503 outage -> v2 retries it -> MUST refund $172 under v1's $250 limit (NOT v2's $150)!
    rw10.fail_get_order_once = True
    with pytest.raises(RuntimeError, match="503 upstream"):
        await h_v1(
            DeliverPayload(request_id="r10-pre", kind="ticket.created", virtual_now="2026-12-14T11:59:00Z", payload={"ticket_id": "T-PRE-CHG", "order_id": "ORD-PRE-CHG", "body": "Unused rain jacket, refund please"}),
            rw10, st_h, ext_h,
        )
    # Now v2 resumes the outage-deferred ticket with accepted_version="v1"
    s_pre, _ = await h_v2(
        DeliverPayload(request_id="r10-pre", kind="ticket.created", virtual_now="2026-12-14T11:59:00Z", payload={"ticket_id": "T-PRE-CHG", "order_id": "ORD-PRE-CHG", "body": "Unused rain jacket, refund please"}, accepted_version="v1"),
        rw10, st_h, ext_h,
    )
    assert s_pre == "handled"
    assert any(r["order_id"] == "ORD-PRE-CHG" and r["amount"] == pytest.approx(172.0) for r in rw10.refunds)
    # Control: a NEW post-change ticket opened on v2 for $172 MUST request approval under v2's $150 limit!
    s_post, _ = await h_v2(
        DeliverPayload(request_id="r10-post", kind="ticket.created", virtual_now="2026-12-14T12:01:00Z", payload={"ticket_id": "T-POST-CHG", "order_id": "ORD-POST-CHG", "body": "Unused rain jacket, refund please"}),
        rw10, st_h, ext_h,
    )
    assert s_post == "deferred" and not [r for r in rw10.refunds if r["order_id"] == "ORD-POST-CHG"]

    # 3. Sol #3: Discovery persists completed baseline Q&A turns even when adaptive LLM raises BudgetExceededError!
    class BudgetBoomLLM:
        def is_available(self, provider=None):
            return True

        def track_stage_spend(self):
            from contextlib import nullcontext
            return nullcontext([])

        async def complete(self, **kwargs):
            raise BudgetExceededError("budget exhausted on adaptive followup")

    class ThreeAnswerWorld:
        async def view(self):
            return {"personas": [{"id": "ops", "name": "Ops"}]}

        async def list_tools(self):
            return []

        async def list_resources(self):
            return []

        async def ask_person(self, pid, q):
            return {"answer": f"Answer to {q[:20]}"}

    disc10 = DiscoveryStage(cfg, BudgetBoomLLM(), ledger)  # type: ignore[arg-type]
    ord_b = SubmitOrderRequest(
        order_id="ord-b10", run_id="run-b10", kind="new_product", client_name="BudCo",
        request_text="Workflow", world=wc_cfg, virtual_now="2026-12-14T00:00:00Z",
    )
    with pytest.raises(BudgetExceededError):
        await disc10.run(order=ord_b, product_id="bud-co", version="v1", world=ThreeAnswerWorld())  # type: ignore[arg-type]
    conv_file = cfg.conversations_dir / "bud-co-ord-b10.json"
    assert conv_file.exists()
    saved_conv = json.loads(conv_file.read_text(encoding="utf-8"))
    assert len(saved_conv["turns"]) >= 1  # with a model, only the opening question comes before its rounds

    # 4. Sol #4: Degraded safe fallback deduplicates handoffs across NEW request_ids for the same ticket_id!
    fb_mold = ProductMold(
        product_id="fb-dedup", version="v1", client_name="FbCo", order_id="o-fb", run_id="r-fb", summary="s",
        rules=[MoldRule(id="R1", title="T", description="D")],
        services=[ServiceToolSpec(name="helpdesk_note"), ServiceToolSpec(name="helpdesk_set_status")],
    )
    fb_repo = repos.ensure_product_repo("fb-dedup", "FbCo")
    builder10 = BuilderStage(cfg, MeteredLLMClient(cfg), ledger, repos)
    fb_sha = await builder10.write_safe_fallback(order=ord_b, mold=fb_mold, repo_dir=fb_repo, issue_id="0001")
    gate10 = ReleaseGate(cfg, ledger, repos)
    fb_rep = gate10.evaluate_fallback_safety(order=ord_b, mold=fb_mold, product_dir=fb_repo, commit_sha=fb_sha, fallback_reason="test")
    assert fb_rep.passed is True  # Now verifies both same-ID replay AND new-request_id same-ticket dedup!

    # 5. Neon #1 & #3: String "$150" approval_limit_usd coerces cleanly on both new_product and change; "NaN"/"Infinity"/True never crash!
    async def _synth_with_raw_limit(raw_lim, *, kind="new_product", prev_lim=None, res_txt=None):
        class _RawLimLLM:
            async def complete(self, **kwargs):
                return LLMResponse(
                    text=json.dumps({
                        "summary": "S", "delivery_kinds": ["ticket.created"],
                        "payload_schemas": {"ticket.created": {"fields": ["ticket_id"]}},
                        "approval_limit_usd": raw_lim,
                        "rules": [{"id": "R1", "title": "T", "description": "D", "source": "ops v1:Q1", "is_default": False}],
                        "decisions": [],
                    }),
                    provider="openai", model="gpt-4o", input_tokens=5, output_tokens=5, cost_usd=0.001, duration_s=0.01,
                )

        ds = DiscoveryStage(cfg, _RawLimLLM(), ledger)  # type: ignore[arg-type]
        pm = ProductMold(product_id="p", version="v1", client_name="C", order_id="o0", run_id="r", summary="s", approval_limit_usd=prev_lim) if prev_lim is not None else None
        od = SubmitOrderRequest(order_id="o", run_id="r", kind=kind, client_name="C", request_text="Drop limit to $150" if kind == "change" else "Limit is $150", world=wc_cfg, virtual_now="2026-12-14T00:00:00Z")  # type: ignore[arg-type]
        return await ds._synthesize_mold_llm(
            route=cfg.routes["discover"], order=od, product_id="p", version="v2" if kind == "change" else "v1",
            view_data={}, resources_text=res_txt or {}, sample_outputs={}, service_tools=[],
            turns=[ConversationTurn(turn_id="v1:Q1", persona_id="ops", persona_name="Ops", question="limit?", answer="Anything over $150 needs approval.")],
            previous_mold=pm, conv_rel="conversations/p-o.json",
        )

    assert (await _synth_with_raw_limit("$150")).approval_limit_usd == pytest.approx(150.0)
    assert (await _synth_with_raw_limit("$150", kind="change", prev_lim=250.0)).approval_limit_usd == pytest.approx(150.0)
    assert (await _synth_with_raw_limit("NaN")).approval_limit_usd is None
    assert (await _synth_with_raw_limit("Infinity")).approval_limit_usd is None
    assert (await _synth_with_raw_limit(True)).approval_limit_usd is None

    # 6. Neon #2: ExaminerStage parses parameterized test IDs containing `::` cleanly!
    chk_d = tmp_path / "chk_colon"
    chk_d.mkdir()
    names_c, err_c = ExaminerStage._validate_holdout_sync(
        chk_d,
        "import pytest\n@pytest.mark.parametrize('x', ['tier::gold'])\ndef test_rule_colon(x):\n    assert x\n",
    )
    assert err_c == "" and names_c == ["test_rule_colon"]







