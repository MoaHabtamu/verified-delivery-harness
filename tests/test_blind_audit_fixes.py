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
    rt_src = Path(__file__).resolve().parents[1] / "src/delivery_harness/product_template/runtime_lib.py"
    (out_dir / "runtime_lib.py").write_text(rt_src.read_text(encoding="utf-8"), encoding="utf-8")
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

    # 4. ANY unmapped rule (even moves_money=False, e.g. safety escalation) MUST fail validation strictly!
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
    with pytest.raises(RuntimeError, match="SAFE1"):
        await examiner.run(order=order, mold=mold_soft)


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
    rt_src = Path(__file__).resolve().parents[1] / "src/delivery_harness/product_template/runtime_lib.py"
    (prod_dir / "runtime_lib.py").write_text(rt_src.read_text(encoding="utf-8"), encoding="utf-8")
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

    # 1. Non-ASCII bearer token returns clean AuthResult(ok=False) (401, never 500)
    auth = verify_simhours_request(
        secret="ascii-secret",
        authorization_header="Bearer tok-émoji-🔑",
        signature_header="t=1,v1=abc",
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
    assert (cfg.gate_reports_dir / "p-xpass-v1.attempt-2.json").exists()

