"""Fixes after three independent reviews of the repository: payment limits, changed checks, recorded times."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from delivery_harness.builder import BuilderStage
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import DiscoveryStage, _approval_figures, approval_limit_in
from delivery_harness.examiner import HOLDOUT_HARNESS_PY, ExaminerStage, put_back, test_functions as functions_of
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import MeteredLLMClient
from delivery_harness.models import ConversationTurn, DeliverRequest, MoldRule, ProductMold, ReleaseRecord, SubmitOrderRequest
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.product_template.runtime_lib import ApprovalGuardError, ProductWorldClient, StateStore
from delivery_harness.repo_manager import RepoManager

ROOT = Path(__file__).resolve().parents[1]


def test_the_limit_is_read_past_a_bracket_and_in_euros():
    mold = yaml.safe_load((ROOT / "molds" / "larkspur-pantry-063a36-v1.yaml").read_text(encoding="utf-8"))
    rule = next(r["description"] for r in mold["rules"] if r["id"] == "R15")
    assert [f.strip() for f in _approval_figures(rule)] == ["€300.00"]  # attempt 4's v1 went live without this limit
    assert approval_limit_in("refunds for missing items over €20 need Aoife's approval") == 20.0
    assert approval_limit_in("anything above £1,200.50 needs sign-off") == 1200.5


def client(tmp_path, monkeypatch, limit=20.0, others="300.0"):
    monkeypatch.setenv("APP_OTHER_APPROVAL_LIMITS", others)
    c = ProductWorldClient("http://x", "", StateStore(str(tmp_path / "s.sqlite")), approval_limit_usd=limit)
    c.amounts_in_cents = True
    return c


def guard(c, args, approved=False, **kw):
    return c._check_approval_guard("payments_refund", args, approved, idempotency_key="k", **kw)


def test_a_payment_may_fall_under_a_higher_limit_the_client_named_and_no_other(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    with pytest.raises(ApprovalGuardError, match="limit_usd"):
        guard(c, {"amount": 5900})
    assert guard(c, {"amount": 5900}, limit_usd=300.0) is None
    assert guard(c, {"amount": 30000}, limit_usd=300) is None
    with pytest.raises(ApprovalGuardError):
        guard(c, {"amount": 30001}, limit_usd=300.0)
    with pytest.raises(ApprovalGuardError):
        guard(c, {"amount": 5900}, limit_usd=1000.0)  # the app cannot make one up


def test_without_a_second_limit_the_app_cannot_raise_the_first(tmp_path, monkeypatch):
    with pytest.raises(ApprovalGuardError):
        guard(client(tmp_path, monkeypatch, others=""), {"amount": 5900}, limit_usd=300.0)


@pytest.mark.parametrize("field", ["amount_eur", "refund_gbp", "payout_euros", "amount_usd"])
def test_an_amount_named_by_its_currency_is_seen(tmp_path, monkeypatch, field):
    with pytest.raises(ApprovalGuardError):
        guard(client(tmp_path, monkeypatch), {field: 59.0})


def test_an_approval_keeps_the_unit_its_field_names(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    c.store.note_approval({"approval_id": "a1", "decision": "approved", "amount_eur": 59.0})
    assert guard(c, {"amount": 5900}, approved=True)[0] == "a1"
    with pytest.raises(ApprovalGuardError):
        guard(c, {"amount": 5901}, approved=True)


def test_the_checks_run_with_the_limits_of_the_mold_whatever_the_test_file_says(tmp_path):
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY, encoding="utf-8")
    (tmp_path / "mock_dialect.py").write_text((ROOT / "src/delivery_harness/mock_dialect.py").read_text(encoding="utf-8"), encoding="utf-8")

    def session():
        spec = importlib.util.spec_from_file_location("holdout_harness_under_test", tmp_path / "holdout_harness.py")
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(tmp_path))
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(str(tmp_path))
        return module.BlackBoxTestSession(product_dir=tmp_path, state_db=tmp_path / "s", tool_handler=lambda n, a: {}, approval_limit_usd=None)

    assert session().approval_limit_usd is None
    (tmp_path / "limits.json").write_text(json.dumps({"approval_limit_usd": 20.0, "other_approval_limits": [300.0]}), encoding="utf-8")
    assert (session().approval_limit_usd, session().other_approval_limits) == (20.0, [300.0])


BEFORE = "X = 1\n\n\ndef test_sum():\n    assert X == 1\n\n\n@mark\n@other\ndef test_gone():\n    pass\n\n\ndef test_same():\n    pass\n"
AFTER = "X = 1\n\n\ndef test_sum():\n    assert X\n\n\ndef test_same():\n    pass\n"


def review(answer):
    asked = []

    async def complete(**kw):
        asked.append(json.loads(kw["user"]))
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer, model="m")

    stage = ExaminerStage.__new__(ExaminerStage)
    stage.llm = SimpleNamespace(complete=complete)
    stage.config = SimpleNamespace(routes={"implement": SimpleNamespace(model="m")})
    mold = ProductMold.model_validate(yaml.safe_load((ROOT / "molds" / "larkspur-pantry-063a36-v2.yaml").read_text(encoding="utf-8")))
    spent = []
    code, note = asyncio.run(stage._review_revision(mold, BEFORE, AFTER, ["R15 failed"], spent))
    return code, note, asked, spent


def test_a_loosened_check_is_put_back_and_the_others_keep_their_change():
    code, note, asked, spent = review('{"loosened": [{"check": "test_gone", "rule": "R1", "why": "w"}, {"check": "test_unknown"}]}')
    assert {c["check"] for c in asked[0]["changed_checks"]} == {"test_sum", "test_gone"}
    found = functions_of(code)
    assert found["test_gone"] == "@mark\n@other\ndef test_gone():\n    pass\n"
    assert found["test_sum"] == functions_of(AFTER)["test_sum"]
    assert "put back test_gone" in note and len(spent) == 1
    assert functions_of(put_back(AFTER, BEFORE, ["test_sum", "test_gone"])) == functions_of(BEFORE)


def test_a_sound_revision_stays_and_a_failed_review_is_named():
    code, note, _, _ = review('{"loosened": []}')
    assert code == AFTER and "none loosened" in note
    code, note, _, spent = review(RuntimeError("down"))
    assert code == AFTER and note.startswith("REVISION NOT REVIEWED") and not spent


def test_the_review_found_the_check_that_let_a_mistake_into_attempt_4():
    """What the real model answered, recorded in checks_record/second_review.json."""
    rows = [r for r in json.loads((ROOT / "checks_record" / "second_review.json").read_text(encoding="utf-8")) if r["version"] == "v2"]
    assert len(rows) == 3 and all("put back test_missing_combined_over_20_needs_aoife" in r["result"] for r in rows)


def test_the_review_sees_what_is_changed_outside_the_tests(monkeypatch):
    """An expected amount in a table, or a helper that finds nothing, loosens a check whose own text stays the same."""
    monkeypatch.setitem(review.__globals__, "AFTER", BEFORE.replace("X = 1", "X = 100"))
    code, note, asked, _ = review('{"loosened": [{"check": "(shared code)", "rule": "R1", "why": "w"}]}')
    assert [c["check"] for c in asked[0]["changed_checks"]] == ["(shared code)"]
    assert "-X = 1" in asked[0]["changed_checks"][0]["diff"] and "+X = 100" in asked[0]["changed_checks"][0]["diff"]
    assert code == BEFORE and "put back (shared code)" in note


def test_tools_the_client_marks_for_review_become_a_marked_default():
    mold = ProductMold.model_validate(yaml.safe_load((ROOT / "molds" / "larkspur-pantry-063a36-v1.yaml").read_text(encoding="utf-8")))
    assert not any("review" in d.topic for d in mold.decisions)  # the submitted mold did not say it
    DiscoveryStage._ensure_standard_defaults(mold)
    said = next(d for d in mold.decisions if d.topic == "tools_marked_needs_review")
    assert said.is_default and "payments_issue_credit" in said.decision and "subscription_cancel" in said.decision
    assert "payments_refund" not in said.decision


@pytest.mark.asyncio
async def test_a_fallback_after_failed_builds_reopens_the_issue(tmp_path):
    cfg = HarnessConfig.from_env(tmp_path)
    ledger, repos = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir), RepoManager(cfg)
    order = SubmitOrderRequest(
        order_id="o1", run_id="r1", kind="new_product", client_name="C", request_text="Build it", virtual_now="2026-12-14T00:00:00Z",
        world={"mcp_url": "http://127.0.0.1:1/mcp", "factory_token": "f", "app_token": "a"},
    )
    mold = ProductMold(product_id="p1", version="v1", client_name="C", order_id="o1", run_id="r1", summary="s", rules=[MoldRule(id="R1", title="T", description="D")])
    repo = repos.ensure_product_repo("p1", "C")
    issue = repos.create_issue(repo, title="t", body="b", labels=["v1"], run_id="r1", order_id="o1")
    path = repo / ".harness" / "issues" / f"ISSUE-{issue.issue_id}.json"
    repos.mark_issue_implemented(repo, issue.issue_id)  # as a build does that then fails its checks
    await BuilderStage(cfg, MeteredLLMClient(cfg), ledger, repos).write_safe_fallback(order=order, mold=mold, repo_dir=repo, issue_id=issue.issue_id)
    assert json.loads(path.read_text())["status"] == "open"


def _guessing(tmp_path, answer):
    async def complete(**kw):
        seen.append(kw)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=json.dumps({"unsaid": answer}), provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.01)

    seen: list[dict] = []
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    stage = DiscoveryStage(cfg, SimpleNamespace(complete=complete), None)  # type: ignore[arg-type]
    order = SubmitOrderRequest.model_validate({"order_id": "o", "run_id": "r", "kind": "new_product", "client_name": "C", "request_text": "t", "virtual_now": "2026-03-09T10:00:00Z",
                                               "world": {"mcp_url": "https://w.example.org/mcp", "factory_token": "f", "app_token": "a"}})
    turns = [ConversationTurn(turn_id="v1:Q1", persona_id="a", persona_name="A", question="And a whole box?", answer="Ask me about refunds.")]
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", rules=[
        MoldRule(id="R1", title="Refund", description="Refund a missing meal at its price. A whole box\n  is refunded with delivery.", source="a:v1:Q1"),
        MoldRule(id="R2", title="Guess", description="All of it is a guess.", source="default"),
    ])
    return stage, order, turns, mold, seen


async def test_a_detail_nobody_stated_is_marked_inside_a_rule_that_cites_a_source(tmp_path):
    stage, order, turns, mold, seen = _guessing(tmp_path, [
        {"rule": "R1", "detail": "A whole box is refunded with delivery.", "why": "Nobody said what a whole box pays back.", "asked": "v1:Q1"},
        {"rule": "R1", "detail": "Words that are not in the rule", "why": "made up", "asked": None},
        {"rule": "R2", "detail": "All of it is a guess", "why": "already a default", "asked": None},
    ])
    text = mold.rules[0].description
    row = await stage._mark_unsaid(mold, order, turns, {})
    (marked,) = mold.decisions
    assert (marked.topic, marked.decision, marked.source, marked.is_default) == ("detail_nobody_stated:R1:1", "A whole box is refunded with delivery.", "default", True)
    assert marked.reason == "Nobody said what a whole box pays back. We asked (v1:Q1) and got no answer to it."
    assert mold.rules[0].description == text and not mold.rules[0].is_default
    assert [r["id"] for r in json.loads(seen[0]["user"])["rules"]] == ["R1"]  # a rule marked as a whole needs no second mark
    assert seen[0]["route"] == stage.config.routes["examine"]  # not the model that wrote the mold
    assert (row.harness, row.cost_usd, row.outcome) == ("mold-reviewer", 0.01, "ok") and "1 details nobody stated" in row.notes

    # A change that rewrites R1 drops the marks of its old text; a rule it leaves alone keeps them and is not read again.
    changed = mold.model_copy(deep=True)
    assert await stage._mark_unsaid(changed, order, turns, {}, mold) is None and len(changed.decisions) == 1
    changed.rules[0].description = "Refund a meal and the delivery. A whole box is refunded with delivery."
    await stage._mark_unsaid(changed, order, turns, {}, mold)
    assert [d.topic for d in changed.decisions] == ["detail_nobody_stated:R1:1", "detail_nobody_stated:R1:2"]  # the old mark, and one for the new text
    assert json.loads(seen[-1]["user"])["rules"][0]["earlier"] == text
    del changed.decisions[0]  # the first mark is gone, the second stays: a new one must not take the second's name
    await stage._mark_unsaid(changed, order, turns, {}, mold)
    assert [d.topic for d in changed.decisions] == ["detail_nobody_stated:R1:2", "detail_nobody_stated:R1:3"]
    changed.rules[0].description = "Refund nothing."
    await stage._mark_unsaid(changed, order, turns, {}, mold)
    assert changed.decisions == []
    assert json.loads(seen[-1]["user"])["rules"][0]["marked_before"] == ["A whole box is refunded with delivery."] * 2  # so a reworded guess is marked again


async def test_a_mold_whose_details_could_not_be_checked_says_so(tmp_path):
    stage, order, turns, mold, _ = _guessing(tmp_path, ValueError("no"))
    row = await stage._mark_unsaid(mold, order, turns, {})
    assert row.outcome == "failed" and row.notes.startswith("DETAILS NOT CHECKED AGAINST THE INTERVIEW")
    (warning,) = mold.decisions  # in the mold itself, where the client looks for defaults
    assert warning.is_default and warning.topic == f"details_not_checked:{mold.version}" and "R1" in warning.decision


async def test_a_live_version_is_written_down_even_if_its_issue_cannot_be_closed(tmp_path):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))
    release = ReleaseRecord(product_id="p1", version="v2", repo_url="", commit_sha="a" * 40, run_id="r", order_id="c", notes="n")

    def refuse(*_):
        raise OSError("GitHub is away")

    orch.repos.close_issue = refuse
    (warning,) = await orch._record_live(release, tmp_path, "0002", 1.5)
    assert warning == "NOT WRITTEN DOWN: closing the issue: GitHub is away"
    rows = [json.loads(line) for line in (orch.ledger.ledger_dir / "releases.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["version"], r["commit_sha"]) for r in rows] == [("v2", "a" * 40)]
    (stage,) = [json.loads(line) for line in (orch.ledger.ledger_dir / "stages.jsonl").read_text(encoding="utf-8").splitlines()]
    assert (stage["stage"], stage["issue_id"], stage["outcome"], stage["duration_s"]) == ("deploy", "0002", "ok", 1.5)
    await orch.shutdown()


async def test_a_delivery_that_fails_after_the_switch_is_logged_under_the_version_it_was_sent_to(tmp_path):
    orch = HarnessOrchestrator(HarnessConfig.from_env(base_dir=tmp_path))

    def version(name):
        return SimpleNamespace(version=name, process=SimpleNamespace(poll=lambda: None), pending_world_token=None, pending_extra_env=None,
                               in_flight=0, internal_secret="", base_url="http://127.0.0.1:9")

    orch.deployer._active["p1"] = version("v1")
    lock = orch.deployer._lock_for("p1")
    await lock.acquire()  # a switch is under way
    req = DeliverRequest(product_id="p1", request_id="T-1", kind="ticket.created", virtual_now="2026-12-14T10:00:00Z", payload={})
    sent = asyncio.create_task(orch._deliver_now(req, budget_s=2.0))
    await asyncio.sleep(0.05)
    orch.deployer._active["p1"] = version("v2")
    lock.release()
    with pytest.raises(Exception):
        await sent
    orch.deployer._active.clear()
    (row,) = [json.loads(line) for path in orch.ledger.deliveries_dir.glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
    assert (row["status"], row["served_by_version"]) == ("error", "v2")
    await orch.shutdown()


def test_a_link_left_in_the_test_folder_is_not_followed(tmp_path):
    (tmp_path / "holdout_harness.py").write_text(HOLDOUT_HARNESS_PY, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("holdout_harness_links", tmp_path / "holdout_harness.py")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    (tmp_path / "secret").write_text("the checks", encoding="utf-8")
    (tmp_path / "box").mkdir()
    (tmp_path / "box" / "s.sqlite").symlink_to(tmp_path / "secret")
    (tmp_path / "box" / "s.sqlite-wal").write_text("state", encoding="utf-8")
    session = harness.BlackBoxTestSession.__new__(harness.BlackBoxTestSession)
    session.client = session._proc = session._error_log = session._world_srv = session._sandbox_dir = None
    session._sandbox_state_db, session.state_db = tmp_path / "box" / "s.sqlite", tmp_path / "kept" / "s.sqlite"
    session.__exit__(None, None, None)
    assert [p.name for p in (tmp_path / "kept").iterdir()] == ["s.sqlite-wal"]


def test_checks_of_an_approval_rule_run_as_often_as_those_of_a_payment():
    mold = yaml.safe_load((ROOT / "molds" / "larkspur-pantry-063a36-v2.yaml").read_text(encoding="utf-8"))
    rules = [MoldRule.model_validate(r) for r in mold["rules"]]
    assert {r.id for r in rules if r.guards_money and not r.moves_money} == {"R14", "R15", "R16"}  # the gate of attempt 4 did not add these by itself


async def test_cases_no_check_tries_are_named_by_the_other_model_and_get_a_check(tmp_path):
    checks = "import pytest\n\n\ndef test_a():\n    assert True\n"
    answers = [json.dumps({"untested": [{"rule": "R1", "case": "a box that never came"}, {"rule": "R9", "case": "no such rule"}]}),
               "```python\ndef _two():\n    return 2\n\n\ndef test_a():\n    assert 'changed'\n\n\n"
               "@pytest.mark.parametrize('n', [2])\ndef test_b(n):\n    assert _two() == n\n\n\ndef test_d():\n    assert nobody_wrote_this()\n```"]
    seen: list[dict] = []

    async def complete(**kw):
        seen.append(kw)
        return SimpleNamespace(text=answers[len(seen) - 1], provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.01)

    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    stage = ExaminerStage(cfg, SimpleNamespace(complete=complete), None, None)  # type: ignore[arg-type]
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", rules=[MoldRule(id="R1", title="t", description="d")])
    spent: list = []
    cases, note = await stage._untested(mold, checks, spent)
    assert cases == ["R1: a box that never came"] and note.startswith("1 cases without a check")
    assert seen[0]["route"] == cfg.routes["implement"]  # not the model that wrote the checks
    (tmp_path / "holdout_harness.py").write_text("", encoding="utf-8")
    longer, added, note = await stage._add_checks(cfg.routes["examine"], "", "{}", tmp_path, checks, cases, spent)
    assert note == "1 checks added for them" and added == ["test_b"] and longer.startswith(checks) and "changed" not in longer  # an existing check is never replaced here
    assert "def _two" in longer and "nobody_wrote_this" not in longer  # a helper comes along; a check that could only crash does not
    assert len(spent) == 2

    answers.append("```python\ndef test_c(no_such_fixture):\n    pass\n```")
    assert await stage._add_checks(cfg.routes["examine"], "", "{}", tmp_path, checks, cases, spent) == (checks, [], "NO CHECK ADDED for them (they do not load)")
    assert (tmp_path / "test_holdout.py").read_text(encoding="utf-8") == checks
