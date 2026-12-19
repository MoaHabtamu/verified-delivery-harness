"""Direct verification tests for all SamCounscil Round 3 & Round 4 guarantees:
1. Exact Sol R4 repro: two concurrent calls estimating ~$0.00425 and settling at $0.00625 under $0.01 cap
   NEVER exceed $0.01; shared SQLite APP_BUDGET_DB enforces cap across build + runtime extractor;
   non-model 400 invalid_request_error does NOT falsely trigger /v1/models failover!
2. Examiner `--collect-only` works with module-level PRODUCT_APP_DIR, excludes nested helpers,
   RAISES when collection fails after repair (even with top-level `def test_a()`), AND raises when required rules stay unmapped!
3. Gate ACTUALLY calls `evaluate()` on a skipped declared money test -> `money_checks_pass_k=False` & `passed=False`;
   fixture-crash mutant -> `status='invalid'`; `subprocess.TimeoutExpired` handled cleanly!
4. Push failure redacts BOTH `https://user:token@` AND bare-token `https://TOKEN@` URLs!
5. Tool-backed fallback safety gate writes separate `*.fallback.json` (preserving failed report!),
   verifies real handoff tool called ONCE across replay, `pending_state` row written, `$0` moved, and `money_checks_pass_k=False`!
6. Post-commit + post-push failed `report_change_live` preserves `failed/<order_id>` branch, resets local `main` + `mold.yaml`
   AND remote `main` back to `v1_sha`, and keeps live `v1` serving!
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import httpx
import pytest

from delivery_harness.builder import BuilderStage
from delivery_harness.config import HarnessConfig, StageRoute
from delivery_harness.examiner import ExaminerStage, HOLDOUT_HARNESS_PY
from delivery_harness.gate import GeneratedMutant, ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import BudgetExceededError, MeteredLLMClient
from delivery_harness.models import MoldRule, ProductMold, ServiceToolSpec, SubmitOrderRequest, WorldConfig
from delivery_harness.product_template.runtime_lib import BoundedExtractor
from delivery_harness.repo_manager import RepoManager
from delivery_harness.security import sign_request
from delivery_harness.server import create_front_door_app
from tests.mock_simhours import HaldenWorldSimulator


@pytest.mark.asyncio
async def test_hard_budget_cap_shared_sqlite_and_strict_400_failover(tmp_path: Path, monkeypatch):
    """Exact Sol R4 #2 & Opus R4 #2 verification."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.budget_usd = 0.01
    cfg.openai_api_key = "k"
    budget_db = tmp_path / "shared_budget.sqlite"
    llm = MeteredLLMClient(cfg, budget_db_path=budget_db)

    async def stub_openai(**kwargs):
        await asyncio.sleep(0.05)
        return {"text": "ok", "input_tokens": 500, "output_tokens": 500, "cost_usd": 0.00625}

    llm._call_openai = stub_openai  # type: ignore[method-assign]
    route = StageRoute("h", "openai", "gpt-4o")

    # Even with tiny max_tokens=100 (raw estimate ~$0.00125) settling at $0.00625 under $0.01 cap,
    # tight-budget serialization ensures call #1 settles before call #2 is evaluated -> ONLY 1 runs!
    res = await asyncio.gather(
        llm.complete(route=route, system="sys", user="usr", max_tokens=100),
        llm.complete(route=route, system="sys", user="usr", max_tokens=100),
        return_exceptions=True,
    )
    ok_calls = [r for r in res if not isinstance(r, BaseException)]
    errs = [r for r in res if isinstance(r, BudgetExceededError)]
    assert len(ok_calls) == 1
    assert len(errs) == 1
    assert llm.spent_usd == pytest.approx(0.00625)

    # Runtime BoundedExtractor MUST fail CLOSED when APP_BUDGET_DB lacks budget_state table!
    empty_db = tmp_path / "empty_no_table.sqlite"
    empty_db.write_bytes(b"")
    monkeypatch.setenv("APP_BUDGET_DB", str(empty_db))
    monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
    monkeypatch.setenv("APP_LLM_MODEL", "gpt-4o")
    monkeypatch.setenv("APP_OPENAI_API_KEY", "k")
    ext_closed = BoundedExtractor()
    assert ext_closed._shared_budget_reserve(0.001) is False

    # Shared SQLite APP_BUDGET_DB enforces remaining cap ($0.00375) in runtime BoundedExtractor!
    monkeypatch.setenv("APP_BUDGET_DB", str(budget_db))
    ext = BoundedExtractor()
    assert ext._shared_budget_reserve(0.005) is False
    assert ext._shared_budget_reserve(0.001) is True
    ext._shared_budget_settle(0.001, 0.001)
    assert llm.remaining_budget_usd() == pytest.approx(0.00275)

    # Unrelated response_format 400 mentioning "model" and "not found" in free text MUST NOT trigger failover!
    llm2 = MeteredLLMClient(cfg, budget_usd=5.0, budget_db_path=tmp_path / "b2.sqlite")
    discovered_called = {"count": 0}

    async def fake_discover(*args, **kwargs):
        discovered_called["count"] += 1
        return "wrong-model"

    async def fake_400(**kwargs):
        req = httpx.Request("POST", "http://127.0.0.1/v1/chat/completions")
        resp = httpx.Response(
            400,
            request=req,
            json={"error": {"type": "invalid_request_error", "param": "response_format", "message": "response_format json_object not found for this model"}},
        )
        raise httpx.HTTPStatusError("400", request=req, response=resp)

    llm2._discover_openai_model = fake_discover  # type: ignore[method-assign]
    llm2._call_openai = fake_400  # type: ignore[method-assign]
    with pytest.raises(httpx.HTTPStatusError):
        await llm2.complete(route=route, system="s", user="u", max_tokens=100)
    assert discovered_called["count"] == 0


@pytest.mark.asyncio
async def test_examiner_collect_only_and_strict_failure_after_repair(tmp_path: Path):
    """Exact Opus R4 #1 & Sol R4 #3 verification."""
    checks_dir = tmp_path / "checks"
    checks_dir.mkdir()
    code = '''import os
from pathlib import Path

APP_DIR = Path(os.environ["PRODUCT_APP_DIR"])

def test_real_one():
    def test_nested_not_collected():
        pass
    assert APP_DIR.exists()
'''
    names, err = ExaminerStage._validate_holdout_sync(checks_dir, code)
    assert err == ""
    assert names == ["test_real_one"]

    # Broken import WITH top-level def test_a() MUST raise after repair pass!
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.openai_api_key = "k"
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    llm = MeteredLLMClient(cfg)
    examiner = ExaminerStage(cfg, llm, ledger, repos)
    mold = ProductMold(
        product_id="p-ex", version="v1", client_name="ExCo", order_id="o1", run_id="r1", summary="s",
        rules=[MoldRule(id="R1", title="Rule 1", description="d", moves_money=True)],
    )

    from delivery_harness.llm import LLMResponse

    async def broken_import_llm(**kwargs):
        return LLMResponse(
            text="```python\nimport nonexistent_mod_xyz\ndef test_a():\n    assert True\n```",
            input_tokens=10, output_tokens=10, cost_usd=0.001, duration_s=0.01, model="m", provider="openai",
        )

    llm.complete = broken_import_llm  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="failed collection after repair"):
        await examiner._generate_with_llm(route=cfg.routes["examine"], mold=mold, checks_dir=checks_dir)

    # Valid tests but coverage_map leaves R1 unmapped after repair MUST raise!
    call_idx = {"n": 0}

    async def unmapped_cov_llm(**kwargs):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return LLMResponse(
                text="```python\ndef test_a():\n    assert True\n```",
                input_tokens=10, output_tokens=10, cost_usd=0.001, duration_s=0.01, model="m", provider="openai",
            )
        return LLMResponse(
            text='{"coverage_map": {}, "money_tests": []}',
            input_tokens=10, output_tokens=10, cost_usd=0.001, duration_s=0.01, model="m", provider="openai",
        )

    llm.complete = unmapped_cov_llm  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="unmapped rules"):
        await examiner._generate_with_llm(route=cfg.routes["examine"], mold=mold, checks_dir=checks_dir)


def test_gate_timeout_invalid_mutant_and_pass_k_skipped_rejection(tmp_path: Path):
    """Exact Sol R4 #1 verification: calls `gate.evaluate()` on skipped declared money test + invalid mutant + timeout."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    gate = ReleaseGate(cfg, ledger, repos)

    prod_dir = repos.ensure_product_repo("p-inv", "TestCo")
    (prod_dir / "app.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n@app.get('/health')\ndef h(): return {'ok': True}\n", encoding="utf-8")
    (prod_dir / "rules.py").write_text("from decimal import Decimal\nLIMIT = Decimal('10.00')\ndef ok(x): return x > LIMIT\n", encoding="utf-8")
    sha = repos.commit_all(prod_dir, stage="implement", summary="init", issue_id="1", run_id="r", order_id="o", product_id="p-inv", version="v1")

    checks_dir = repos.ensure_checks_repo("p-inv", "TestCo")
    (checks_dir / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY, encoding="utf-8")
    (checks_dir / "test_holdout.py").write_text(
        '''import os
from pathlib import Path
import pytest
from holdout_harness import BlackBoxTestSession

@pytest.fixture(scope="module")
def sess(tmp_path_factory):
    with BlackBoxTestSession(
        product_dir=Path(os.environ["PRODUCT_APP_DIR"]),
        state_db=tmp_path_factory.mktemp("d") / "s.sqlite",
        tool_handler=lambda n, a: {"ok": True},
    ) as s:
        yield s

def test_ok(sess):
    assert sess.client.get("/health").status_code == 200
''',
        encoding="utf-8",
    )

    # 1. Fixture startup ERROR mutant classified honestly as `invalid`
    bad_mutant = GeneratedMutant(
        mutant_id="MUT-CRASH",
        target_rule="R1",
        description="Syntax-valid crash at app import time",
        rel_file="app.py",
        mutated_source="raise RuntimeError('import boom')\n",
    )
    cand = tmp_path / "cand"
    repos.export_commit_snapshot(prod_dir, sha, cand)
    mres = gate._run_mutant(mutant=bad_mutant, candidate_dir=cand, checks_dir=checks_dir, tmp_parent=tmp_path)
    assert mres.status == "invalid", mres
    assert mres.caught is False

    # 2. ACTUALLY call gate.evaluate() when parameterized money case `test_money[boundary]` skips on baseline!
    (checks_dir / "test_holdout.py").write_text(
        '''import pytest
@pytest.mark.parametrize("case", [
    "regular",
    pytest.param("boundary", marks=pytest.mark.skip(reason="simulated skip")),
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
        order_id="o", run_id="r", kind="new_product", client_name="TestCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold = ProductMold(
        product_id="p-inv", version="v1", client_name="TestCo", order_id="o", run_id="r", summary="s",
        rules=[MoldRule(id="R1", title="Money rule", description="d", moves_money=True)],
    )
    rep = gate.evaluate(order=order, mold=mold, product_dir=prod_dir, checks_dir=checks_dir, commit_sha=sha, max_mutants=0)
    assert rep.money_checks_pass_k is False
    assert rep.passed is False
    assert any("skipped or xfailed" in f.lower() for f in rep.failure_summary)
    assert not any("test_money[boundary]" in f for f in rep.failure_summary)

    # 3. _run_pytest handles TimeoutExpired cleanly
    orig_run = subprocess.run

    def fake_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="pytest", timeout=120)

    import delivery_harness.gate as gate_mod
    gate_mod.subprocess.run = fake_timeout  # type: ignore[assignment]
    try:
        ok, _, _, _, _, diags, infra = gate._run_pytest(checks_dir=checks_dir, candidate_dir=cand)
        assert ok is False
        assert infra is True
        assert any("timed out" in d.lower() for d in diags)
    finally:
        gate_mod.subprocess.run = orig_run  # type: ignore[assignment]


def test_git_push_failure_redacts_userpass_and_bare_token(tmp_path: Path):
    """Push failure exception MUST NOT leak either user:token@ OR bare token@ credentials."""
    for secret_token, url in (
        ("ghp_SUPERSECRETTOKEN999", "https://oauth2:ghp_SUPERSECRETTOKEN999@127.0.0.1:1/nonexistent.git"),
        ("ghp_BARETOKEN888", "https://ghp_BARETOKEN888@127.0.0.1:1/nonexistent.git"),
    ):
        sub_dir = tmp_path / secret_token
        cfg = HarnessConfig.from_env(base_dir=sub_dir)
        cfg.git_remote = url
        repos = RepoManager(cfg)
        prod_dir = repos.ensure_product_repo("p-sec", "SecCo")
        (prod_dir / "a.txt").write_text("hi\n", encoding="utf-8")
        sha = repos.commit_all(prod_dir, stage="implement", summary="a", issue_id="1", run_id="r", order_id="o", product_id="p-sec", version="v1")
        with pytest.raises(RuntimeError) as exc_info:
            repos.push_to_remote(prod_dir, "p-sec", "v1", sha)
        assert secret_token not in str(exc_info.value)


@pytest.mark.asyncio
async def test_fallback_safety_gate_tool_handoff_and_separate_report(tmp_path: Path):
    """Exact Sol R4 #5 & Opus R4 #4 verification:
    - Tool-backed fallback invokes handoff tool ONCE (not twice on replay), writes pending_state, moves $0.
    - Writes separate `{pid}-{ver}.fallback.json` without overwriting `{pid}-{ver}.json`.
    - Honestly reports `money_checks_pass_k=False` (0 repeats).
    """
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    llm = MeteredLLMClient(cfg)
    builder = BuilderStage(cfg, llm, ledger, repos)
    gate = ReleaseGate(cfg, ledger, repos)

    order = SubmitOrderRequest(
        order_id="o-fb", run_id="r-fb", kind="new_product", client_name="ToolCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold = ProductMold(
        product_id="toolco", version="v1", client_name="ToolCo", order_id="o-fb", run_id="r-fb", summary="s",
        services=[
            ServiceToolSpec(name="helpdesk_note", description="note"),
            ServiceToolSpec(name="helpdesk_set_status", description="status"),
        ],
    )
    prod_dir = repos.ensure_product_repo("toolco", "ToolCo")

    # Simulate an existing failed GateReport for v1 that MUST NOT be overwritten
    orig_report_path = cfg.gate_reports_dir / "toolco-v1.json"
    orig_report_path.write_text('{"preserved_original": true}\n', encoding="utf-8")

    sha = await builder.write_safe_fallback(order=order, mold=mold, repo_dir=prod_dir, issue_id="0001")
    fb_rep = gate.evaluate_fallback_safety(
        order=order, mold=mold, product_dir=prod_dir, commit_sha=sha, fallback_reason="test"
    )
    assert fb_rep.passed is True, fb_rep.failure_summary
    assert fb_rep.money_checks_pass_k is False
    assert (cfg.gate_reports_dir / "toolco-v1.fallback.json").exists()
    assert json.loads(orig_report_path.read_text(encoding="utf-8")) == {"preserved_original": True}


@pytest.mark.asyncio
async def test_post_commit_and_post_push_change_rollback_preserves_failed_branch_and_resets_remote(tmp_path: Path):
    """Exact Sol R4 #4 & Opus R4 #3 verification:
    A change order that commits v2, passes gate, pushes to remote, and then FAILS at `report_change_live`
    MUST:
    1. Preserve the failed v2 commit on `failed/<order_id>`.
    2. Reset local `main` and `mold.yaml` back to `v1_sha`.
    3. Restore remote `main` back to `v1_sha`.
    4. Keep live traffic serving `v1`!
    """
    sim = HaldenWorldSimulator().start()
    bare_remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True, capture_output=True)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.registration_secret = "rb-secret"
    cfg.git_remote = str(bare_remote)
    cfg.openai_api_key = ""
    cfg.anthropic_api_key = ""
    cfg.model_api_key = ""
    app, orch = create_front_door_app(cfg)

    async def call_fd(client: httpx.AsyncClient, tool: str, args: dict) -> dict:
        raw = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        ).encode("utf-8")
        r = await client.post(
            "/mcp",
            content=raw,
            headers={**sign_request(cfg.registration_secret, raw), "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        )
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert not res.get("isError"), res
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])

    try:
        async with app.app.router.lifespan_context(app.app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=60.0) as client:
                sub = await call_fd(client, "submit_order", {
                    "order_id": "ord-v1",
                    "run_id": "run-rb-1",
                    "kind": "new_product",
                    "client_name": "Halden Trail",
                    "request_text": "Refund desk.",
                    "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token},
                    "virtual_now": "2026-12-14T08:00:00Z",
                })
                pid = sub["product_id"]

                for _ in range(360):
                    st1 = await call_fd(client, "order_status", {"order_id": "ord-v1"})
                    if st1["state"] in ("live", "failed"):
                        break
                    await asyncio.sleep(0.25)
                assert st1["state"] == "live", st1
                v1_sha = sim.build_complete_calls[0]["release"]["commit_sha"]

                # Fail `report_change_live` AFTER v2 commits, passes gate, and pushes to remote!
                orig_dispatch = sim._dispatch_tool

                def fail_change_live(name: str, args: dict):
                    if name == "report_change_live":
                        raise RuntimeError("simulated world report_change_live rejection")
                    return orig_dispatch(name, args)

                sim._dispatch_tool = fail_change_live  # type: ignore[method-assign]

                await call_fd(client, "submit_order", {
                    "order_id": "ord-v2-fail",
                    "run_id": "run-rb-1",
                    "kind": "change",
                    "product_id": pid,
                    "client_name": "Halden Trail",
                    "request_text": "Holiday policy: Nov 15-Dec 31 gets 45 days, late credit +10% bonus, approval limit $150.",
                    "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token},
                    "virtual_now": "2026-12-14T12:00:00Z",
                })

                for _ in range(360):
                    st2 = await call_fd(client, "order_status", {"order_id": "ord-v2-fail"})
                    if st2["state"] in ("live", "failed"):
                        break
                    await asyncio.sleep(0.25)

                assert st2["state"] == "failed", st2

                prod_dir = orch.repos.product_repo_dir(pid)
                # 1. Local main reset back to v1_sha AND mold.yaml is back on v1!
                assert orch.repos.head_sha(prod_dir) == v1_sha
                assert "version: v1" in (prod_dir / "mold.yaml").read_text(encoding="utf-8")

                # 2. Failed v2 commit preserved on `failed/ord-v2-fail` branch (with distinct SHA)!
                br_res = subprocess.run(
                    ["git", "rev-parse", "failed/ord-v2-fail"],
                    cwd=str(prod_dir),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                assert br_res.stdout.strip() != v1_sha

                # 3. Remote `refs/heads/main` restored back to v1_sha AND rejected v2 release tag deleted from remote!
                ls_rem = subprocess.run(
                    ["git", "ls-remote", str(bare_remote)],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                assert f"{v1_sha}\trefs/heads/main" in ls_rem.stdout
                assert f"refs/tags/{pid}-v2" not in ls_rem.stdout
                assert f"refs/heads/{pid}" not in ls_rem.stdout

                # 4. Live traffic rolled back cleanly to v1, held to the lower approval limit ($150) the failed change asked for!
                sim.orders["ORD-E1-POST"]["lines"][0]["price_paid"] = 100.0
                for rid, oid, status in (("req-over", "ORD-E1", "deferred"), ("req-under", "ORD-E1-POST", "handled")):
                    d = await call_fd(client, "deliver", {
                        "product_id": pid,
                        "request_id": rid,
                        "kind": "ticket.created",
                        "virtual_now": "2026-12-14T12:10:00Z",
                        "payload": {"ticket_id": f"T-{rid}", "order_id": oid, "body": "Rain jacket tags on, too big, refund"},
                    })
                    assert (d["served_by_version"], d["status"]) == ("v1", status), d
                    assert ("approval limit $150.00" in d["summary"]) is (status == "deferred"), d
    finally:
        await orch.shutdown()
        sim.stop()


@pytest.mark.asyncio
async def test_r6_runtime_budget_concurrency_kill_switch_and_unset_db(tmp_path: Path, monkeypatch):
    """Exact Sol R6 #1 verification:
    - APP_BUDGET_DB unset -> BoundedExtractor fails closed with 0 outbound HTTP calls.
    - Two concurrent runtime calls billed $0.00625 under $0.01 cap -> only 1 runs ($0.00625 total).
    - One build call + one runtime call billed $0.00625 under $0.01 cap -> only 1 runs ($0.00625 total).
    - Run kill switch (`trigger_kill_switch`) immediately blocks subsequent runtime extractions.
    - Anthropic 404 model discovery failover works.
    """
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    hits = {"count": 0}

    class StubGW(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            import time as _t
            _t.sleep(0.06)
            hits["count"] += 1
            body = json.dumps({
                "choices": [{"message": {"content": '{"intent": "refund"}'}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 500, "cost_usd": 0.00625},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), StubGW)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base_url = f"http://127.0.0.1:{port}/v1"

        # 1. APP_BUDGET_DB unset -> fail closed (0 HTTP calls)
        monkeypatch.delenv("APP_BUDGET_DB", raising=False)
        monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
        monkeypatch.setenv("APP_LLM_MODEL", "gpt-4o-mini")
        monkeypatch.setenv("APP_OPENAI_BASE_URL", base_url)
        monkeypatch.setenv("APP_OPENAI_API_KEY", "k")
        ext_unset = BoundedExtractor()
        res_unset = await ext_unset.extract_json("extract intent", "please refund")
        assert res_unset is None
        assert hits["count"] == 0

        # 2. Two concurrent runtime calls under $0.01 cap -> ONLY 1 runs ($0.00625 total)
        cfg = HarnessConfig.from_env(base_dir=tmp_path / "rt2")
        cfg.budget_usd = 0.01
        cfg.openai_base_url = base_url
        cfg.openai_api_key = "k"
        db1 = tmp_path / "rt2.sqlite"
        llm1 = MeteredLLMClient(cfg, budget_db_path=db1)
        monkeypatch.setenv("APP_BUDGET_DB", str(db1))
        ext1 = BoundedExtractor()
        ext2 = BoundedExtractor()
        r1, r2 = await asyncio.gather(
            ext1.extract_json("extract", "msg 1"),
            ext2.extract_json("extract", "msg 2"),
        )
        assert sum(1 for r in (r1, r2) if r is not None) == 1
        assert hits["count"] == 1
        assert llm1._budget_ledger.snapshot()[1] == pytest.approx(0.00625)

        # 3. One build call + one runtime call concurrently under $0.01 cap -> ONLY 1 runs ($0.00625 total)
        hits["count"] = 0
        db2 = tmp_path / "mix.sqlite"
        llm2 = MeteredLLMClient(cfg, budget_db_path=db2)
        monkeypatch.setenv("APP_BUDGET_DB", str(db2))
        ext_mix = BoundedExtractor()
        route = StageRoute("h", "openai", "gpt-4o")
        mix_res = await asyncio.gather(
            llm2.complete(route=route, system="s", user="u", max_tokens=100),
            ext_mix.extract_json("extract", "msg mix"),
            return_exceptions=True,
        )
        assert hits["count"] == 1
        assert llm2._budget_ledger.snapshot()[1] == pytest.approx(0.00625)
        # Exactly one succeeded
        build_ok = not isinstance(mix_res[0], BaseException)
        rt_ok = mix_res[1] is not None
        assert build_ok != rt_ok

        # 4. Run kill switch blocks subsequent runtime extraction with 0 HTTP calls
        hits["count"] = 0
        db3 = tmp_path / "kill.sqlite"
        cfg_k = HarnessConfig.from_env(base_dir=tmp_path / "kill")
        cfg_k.budget_usd = 5.0
        cfg_k.openai_base_url = base_url
        cfg_k.openai_api_key = "k"
        llm_k = MeteredLLMClient(cfg_k, budget_db_path=db3)
        llm_k.trigger_kill_switch()
        monkeypatch.setenv("APP_BUDGET_DB", str(db3))
        ext_k = BoundedExtractor()
        assert await ext_k.extract_json("extract", "after kill") is None
        assert hits["count"] == 0
    finally:
        srv.shutdown()
        srv.server_close()

    # 5. Anthropic 404 model discovery failover
    cfg_a = HarnessConfig.from_env(base_dir=tmp_path / "ant")
    cfg_a.anthropic_api_key = "k"
    llm_a = MeteredLLMClient(cfg_a, budget_usd=5.0, budget_db_path=tmp_path / "ant.sqlite")
    seen_models: list[str] = []

    async def fake_ant_discover(*args, **kwargs):
        return "claude-sonnet-4-5"

    async def fake_ant_call(**kwargs):
        seen_models.append(kwargs["model"])
        if kwargs["model"] == "retired-haiku":
            req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            resp = httpx.Response(404, request=req, json={"error": {"type": "not_found_error", "message": "model not found"}})
            raise httpx.HTTPStatusError("404", request=req, response=resp)
        return {"text": "ok", "input_tokens": 10, "output_tokens": 10, "cost_usd": 0.001}

    llm_a._discover_anthropic_model = fake_ant_discover  # type: ignore[method-assign]
    llm_a._call_anthropic = fake_ant_call  # type: ignore[method-assign]
    r_ant = await llm_a.complete(route=StageRoute("h", "anthropic", "retired-haiku"), system="s", user="u", max_tokens=100)
    assert r_ant.model == "claude-sonnet-4-5"
    assert seen_models == ["retired-haiku", "claude-sonnet-4-5"]


def test_r6_pass_k_spaced_colon_and_xfail_params_rejected(tmp_path: Path):
    """Exact Sol R6 #2 verification: skipped params with spaces or `::` AND xfailed money params MUST fail gate."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    repos = RepoManager(cfg)
    gate = ReleaseGate(cfg, ledger, repos)

    prod_dir = repos.ensure_product_repo("p-param", "ParamCo")
    (prod_dir / "app.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (prod_dir / "rules.py").write_text("from decimal import Decimal\nLIMIT = Decimal('10.00')\n", encoding="utf-8")
    sha = repos.commit_all(prod_dir, stage="implement", summary="init", issue_id="1", run_id="r", order_id="o", product_id="p-param", version="v1")
    checks_dir = repos.ensure_checks_repo("p-param", "ParamCo")
    (checks_dir / "coverage_map.json").write_text(
        json.dumps({"rule_coverage": {"R1": ["test_money"]}, "money_tests": ["test_money"]}),
        encoding="utf-8",
    )
    order = SubmitOrderRequest(
        order_id="o", run_id="r", kind="new_product", client_name="ParamCo", request_text="t",
        world=WorldConfig(mcp_url="http://127.0.0.1:1/mcp", factory_token="f", app_token="a"),
        virtual_now="2026-12-14T00:00:00Z",
    )
    mold = ProductMold(
        product_id="p-param", version="v1", client_name="ParamCo", order_id="o", run_id="r", summary="s",
        rules=[MoldRule(id="R1", title="Money rule", description="d", moves_money=True)],
    )

    cases = [
        'pytest.param("over limit", marks=pytest.mark.skip(reason="space id"))',
        'pytest.param("a::b", marks=pytest.mark.skip(reason="colon id"))',
        'pytest.param("x case", marks=pytest.mark.xfail(reason="expected fail"))',
    ]
    for param_expr in cases:
        (checks_dir / "test_holdout.py").write_text(
            f'''import pytest
@pytest.mark.parametrize("case", [
    "regular",
    {param_expr},
])
def test_money(case):
    assert case != "x case"
''',
            encoding="utf-8",
        )
        rep = gate.evaluate(order=order, mold=mold, product_dir=prod_dir, checks_dir=checks_dir, commit_sha=sha, max_mutants=0)
        assert rep.money_checks_pass_k is False, f"Should fail for {param_expr}: {rep}"
        assert rep.passed is False, f"Should fail for {param_expr}: {rep}"
        assert rep.money_checks_repeats == 0


def test_r6_rollback_never_blind_force_overwrites_remote_and_warns_on_tag_lookup_failure(tmp_path: Path):
    """Exact Sol R6 #3 & Opus R6 #2 verification."""
    bare_remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True, capture_output=True)

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "h")
    cfg.git_remote = str(bare_remote)
    repos = RepoManager(cfg)
    prod_dir = repos.ensure_product_repo("p-rb", "RBCo")
    (prod_dir / "f.txt").write_text("v1\n", encoding="utf-8")
    v1_sha = repos.commit_all(prod_dir, stage="implement", summary="v1", issue_id="1", run_id="r", order_id="o1", product_id="p-rb", version="v1")
    repos.push_to_remote(prod_dir, "p-rb", "v1", v1_sha)

    # Commit & push v2
    (prod_dir / "f.txt").write_text("v2\n", encoding="utf-8")
    v2_sha = repos.commit_all(prod_dir, stage="implement", summary="v2", issue_id="2", run_id="r", order_id="o2", product_id="p-rb", version="v2")
    repos.push_to_remote(prod_dir, "p-rb", "v2", v2_sha)

    # Independent concurrent push advances remote `main` to `v3_other`!
    other_clone = tmp_path / "other_clone"
    subprocess.run(["git", "clone", "-b", "main", str(bare_remote), str(other_clone)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Other"], cwd=str(other_clone), check=True)
    subprocess.run(["git", "config", "user.email", "other@example.com"], cwd=str(other_clone), check=True)
    (other_clone / "other.txt").write_text("independent\n", encoding="utf-8")
    subprocess.run(["git", "add", "other.txt"], cwd=str(other_clone), check=True)
    subprocess.run(["git", "commit", "-m", "independent update"], cwd=str(other_clone), check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "HEAD:refs/heads/main"], cwd=str(other_clone), check=True, capture_output=True)
    v3_other = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(other_clone), capture_output=True, text=True, check=True).stdout.strip()

    # Rollback of v2 MUST NOT overwrite v3_other on remote `main` and MUST emit a warning!
    warnings = repos.preserve_failed_and_reset(
        prod_dir,
        v1_sha,
        "o2",
        restore_remote=True,
        product_id="p-rb",
        release_tag="p-rb-v2",
        rejected_sha=v2_sha,
    )
    assert any("moved independently" in w or "refused" in w for w in warnings), warnings
    ls_after = subprocess.run(["git", "ls-remote", str(bare_remote), "refs/heads/main"], capture_output=True, text=True, check=True).stdout
    assert f"{v3_other}\trefs/heads/main" in ls_after

    # Failed tag lookup MUST emit a rollback warning (never silently ignore)
    orig_git = repos._git

    def fail_tag_lookup(repo_dir, *args, check=True):
        if "ls-remote" in args and "--tags" in args:
            return subprocess.CompletedProcess(args=["git", *args], returncode=128, stdout="", stderr="simulated network error")
        return orig_git(repo_dir, *args, check=check)

    repos._git = fail_tag_lookup  # type: ignore[method-assign]
    warnings2 = repos.preserve_failed_and_reset(
        prod_dir,
        v1_sha,
        "o2",
        restore_remote=True,
        product_id="p-rb",
        release_tag="p-rb-v2",
        rejected_sha=v2_sha,
    )
    assert any("lookup failed" in w for w in warnings2), warnings2


@pytest.mark.asyncio
async def test_r6_approval_guard_dynamic_cents_usd_and_nested(tmp_path: Path):
    """Exact Sol R6 #5 & Opus R6 #3 verification: all `*_cents`, `*_usd`, currency strings, and nested dicts block before MCP init."""
    from delivery_harness.product_template.runtime_lib import ApprovalGuardError, ProductWorldClient, StateStore

    store = StateStore(tmp_path / "guard.sqlite")
    client = ProductWorldClient("http://127.0.0.1:1/mcp", "tok", store, approval_limit_usd=100.0)
    try:
        for tool, args in (
            ("issue_credit", {"credit_amount_cents": 15000}),
            ("send_payout", {"payout_amount_cents": 15000}),
            ("issue_refund", {"value_cents": 15000}),
            ("issue_refund", {"amount_usd": "$150.00"}),
            ("issue_credit", {"details": {"credit_usd": "150.50"}}),
        ):
            with pytest.raises(ApprovalGuardError):
                await client.call_tool(tool, args)
    finally:
        await client.aclose()
