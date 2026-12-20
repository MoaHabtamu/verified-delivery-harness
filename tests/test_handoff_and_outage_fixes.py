"""The waiting deliveries of a stopped version are handed over even if the first try fails; the mock passes an outage on."""

import asyncio
import importlib.util
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from delivery_harness import deployer as deployer_module
from delivery_harness.deployer import BlueGreenDeployer
from delivery_harness.config import HarnessConfig
from delivery_harness.examiner import HOLDOUT_HARNESS_PY
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.models import ProductMold

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("answers,calls,lost", [
    ([httpx.ReadTimeout("slow"), 503, 200], 3, False),
    ([500] * 9, deployer_module.RESUME_TRIES, True),
])
async def test_the_new_version_is_asked_again_to_take_over(monkeypatch, caplog, answers, calls, lost):
    asked = []

    async def post(url, **kw):
        asked.append(url)
        answer = answers[len(asked) - 1]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, request=httpx.Request("POST", url))

    real_sleep = asyncio.sleep
    monkeypatch.setattr(deployer_module.asyncio, "sleep", lambda s: real_sleep(0))
    deployer = BlueGreenDeployer.__new__(BlueGreenDeployer)
    deployer._http = SimpleNamespace(post=post)
    dep = SimpleNamespace(product_id="p", version="v2", base_url="http://v2", internal_secret="s", pending_world_token="",
                          pending_extra_env=None, process=SimpleNamespace(poll=lambda: None))
    with caplog.at_level(logging.ERROR):
        await deployer._trigger_resume_retries(dep)
    assert asked == ["http://v2/_resume_retries"] * calls
    assert ("did not take over the waiting deliveries" in caplog.text) is lost


def test_an_outage_of_a_learned_read_tool_reaches_the_app_as_written(tmp_path, monkeypatch):
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY, encoding="utf-8")
    (tmp_path / "mock_dialect.py").write_text((ROOT / "src/delivery_harness/mock_dialect.py").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "record_fields.json").write_text(json.dumps({"payments_get": {"order_id": None, "paid": None}}), encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/health')\ndef health():\n    return {'ok': True}\n", encoding="utf-8")
    answers = [{"error": "service_unavailable", "status": 503}, {"order_id": "O", "paid": 5, "invented": 1}, {"invented": 1}]
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "mock_dialect", raising=False)
    spec = importlib.util.spec_from_file_location("holdout_harness_outage", tmp_path / "holdout_harness.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def call(session):
        r = httpx.post(f"http://127.0.0.1:{session.world_port}/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "payments_get", "arguments": {}}})
        return r.json()["result"]

    with module.BlackBoxTestSession(product_dir=tmp_path, state_db=tmp_path / "s.sqlite", tool_handler=lambda n, a: answers.pop(0)) as session:
        outage, record, made_up = call(session), call(session), call(session)
    assert json.loads(outage["content"][0]["text"])["data"]["response"] == {"error": "service_unavailable", "status": 503}
    assert json.loads(record["content"][0]["text"])["data"]["response"] == {"order_id": "O", "paid": 5}
    assert made_up["isError"] and "must answer with the fields" in made_up["content"][0]["text"]


@pytest.mark.parametrize("runs,passed,reason", [
    ([(False, True), (True, False)], True, ""),  # the app did not start, then it did
    ([(False, True), (False, True)], False, "could not run"),
    ([(False, False)], False, "check failed"),  # a check that failed is not run again
])
def test_the_fallbacks_safety_check_is_repeated_only_if_it_could_not_run(tmp_path, monkeypatch, runs, passed, reason):
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s")
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    gate = ReleaseGate(cfg, LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, tmp_path), SimpleNamespace(export_commit_snapshot=lambda *a: None))
    left = list(runs)

    def run_pytest(**_kw):
        ok, not_run = left.pop(0)
        return ok, int(ok), int(not ok), [], [], [], not_run

    monkeypatch.setattr(gate, "_run_pytest", run_pytest)
    order = SimpleNamespace(run_id="r", order_id="o")
    report = gate.evaluate_fallback_safety(order=order, mold=mold, product_dir=tmp_path, commit_sha="c" * 40, fallback_reason="r")
    assert not left and report.passed is passed
    assert reason in " ".join(report.failure_summary)
