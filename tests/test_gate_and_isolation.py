"""Tests proving builder filesystem jail isolation, process-isolated gate, honest coverage, and AST mutation catching."""

from __future__ import annotations

from pathlib import Path

import pytest

from delivery_harness.builder import BuilderStage, JailedWorkspace, JailViolationError
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.examiner import ExaminerStage
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MeteredLLMClient
from delivery_harness.models import SubmitOrderRequest, WorldConfig
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldMCPClient
from tests.mock_simhours import HaldenWorldSimulator


def test_jailed_workspace_blocks_escape_to_checks(tmp_path: Path):
    product_dir = tmp_path / "products" / "halden"
    checks_dir = tmp_path / "checks" / "halden"
    product_dir.mkdir(parents=True)
    checks_dir.mkdir(parents=True)
    secret_check = checks_dir / "test_holdout.py"
    secret_check.write_text("# secret holdout", encoding="utf-8")

    jail = JailedWorkspace(product_dir)
    jail.write_text("rules.py", "x = 1\n")
    assert jail.read_text("rules.py") == "x = 1\n"

    with pytest.raises(JailViolationError):
        jail.read_text("../../checks/halden/test_holdout.py")

    with pytest.raises(JailViolationError):
        jail.read_text(str(secret_check))

    escape_link = product_dir / "sneaky_link"
    escape_link.symlink_to(secret_check)
    with pytest.raises(JailViolationError):
        jail.read_text("sneaky_link")


@pytest.mark.asyncio
async def test_isolated_gate_passes_and_catches_ast_mutants(tmp_path: Path):
    sim = HaldenWorldSimulator().start()
    try:
        cfg = HarnessConfig.from_env(base_dir=tmp_path)
        cfg.openai_api_key = ""
        cfg.anthropic_api_key = ""
        cfg.model_api_key = ""
        ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
        repos = RepoManager(cfg)
        llm = MeteredLLMClient(cfg)

        order = SubmitOrderRequest(
            order_id="ord-gate-1",
            run_id="run-gate-1",
            kind="new_product",
            client_name="Halden Trail",
            request_text="Build our outdoor gear refund desk.",
            world=WorldConfig(
                mcp_url=sim.mcp_url,
                factory_token=sim.factory_token,
                app_token=sim.app_token,
            ),
            virtual_now="2026-12-14T08:00:00Z",
        )
        world = WorldMCPClient(sim.mcp_url, sim.factory_token)
        product_id = "halden-trail"
        product_dir = repos.ensure_product_repo(product_id, order.client_name)

        discovery = DiscoveryStage(cfg, llm, ledger)
        mold, turns, _ = await discovery.run(
            order=order, product_id=product_id, version="v1", world=world
        )
        assert len(turns) >= 4
        assert any(d.is_default for d in mold.decisions)
        discovery.write_mold(product_dir, mold)

        builder = BuilderStage(cfg, llm, ledger, repos)
        issue_id, _ = await builder.analyse(order=order, mold=mold, repo_dir=product_dir)
        commit_sha = await builder.implement(order=order, mold=mold, repo_dir=product_dir, issue_id=issue_id)

        examiner = ExaminerStage(cfg, llm, ledger, repos)
        checks_dir, _ = await examiner.run(order=order, mold=mold)
        assert not checks_dir.is_relative_to(product_dir)
        assert (checks_dir / ".git").exists()
        assert (checks_dir / "holdout_harness.py").exists()

        gate = ReleaseGate(cfg, ledger, repos)
        report = gate.evaluate(
            order=order,
            mold=mold,
            product_dir=product_dir,
            checks_dir=checks_dir,
            commit_sha=commit_sha,
        )
        assert report.passed is True, report.failure_summary
        assert report.uncovered_rules == []
        assert report.money_checks_pass_k is True
        assert report.money_checks_repeats == 3
        assert len(report.mutations) >= 4
        assert report.invalid_mutants == 0
        assert report.mutation_kill_rate is not None
        assert report.mutation_kill_rate >= 0.8
    finally:
        sim.stop()
