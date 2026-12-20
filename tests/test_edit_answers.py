"""What replay 2 of rehearsal 13 showed: a change that passed 49 of 49 checks was thrown away 6 s after its time limit,
after the models had spent 450 s writing whole files again to change a few lines."""

from __future__ import annotations

import json
import time

import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.builder import BuilderStage
from delivery_harness.examiner import ExaminerStage
from delivery_harness.llm import LLMResponse, apply_edits, edits_by_file
from delivery_harness.models import MoldRule, ProductMold
from tests.test_round15_fixes import _build
from tests.test_round26_fixes import _order, _stage

FILE = "def test_a():\n    assert 1\n\n\ndef test_b():\n    assert 1\n"


ALL_FILES = "The product below exists."


def edit(find: str, replacement: str) -> str:
    return f"<<<<<<< FIND\n{find}=======\n{replacement}>>>>>>> REPLACE\n"


def test_edits_change_only_what_they_name():
    answer = "```\n" + edit("def test_a():\n    assert 1\n", "def test_a():\n    assert 2\n") + "```\n" + edit("def test_b():\n    assert 1\n", "")
    assert apply_edits(FILE, answer) == "def test_a():\n    assert 2\n\n\n"


@pytest.mark.parametrize("answer", [
    edit("    assert 1\n", "    assert 2\n"),  # fits two places
    edit("def test_c():\n", ""),  # fits none
    edit("test_a():\n", "test_z():\n"),  # not a whole line
    edit("\n", "x\n"),
    edit("def test_a():\n", "def test_z():\n") + "<<<<<<< FIND\ndef test_b():\n=======\ndef te",  # cut off
    "```python\nx = 1\n```",
    edit("def test_a():\n", "def test_z():\n=======\ndef test_y():\n"),  # a second divider would end up in the file
])
def test_edits_that_do_not_fit_exactly_are_not_applied(answer):
    assert apply_edits(FILE, answer) is None


def _answers(monkeypatch, stage, answers):
    asked: list[dict] = []

    async def complete(**kw):
        if kw.get("json_mode"):
            text = json.dumps({"coverage_map": {"R1": ["test_a"]}, "money_tests": ["test_a"]})
        else:
            asked.append(kw)
            text = answers.pop(0)
        return LLMResponse(text=text, provider="openai", model="m", input_tokens=1, output_tokens=1, cost_usd=0.0, duration_s=0.0)

    monkeypatch.setattr(stage.llm, "is_available", lambda: True)
    monkeypatch.setattr(stage.llm, "complete", complete)
    return asked


@pytest.mark.parametrize("answers,calls", [
    ([edit("def test_a():\n    assert 1\n", "def test_a():\n    assert 2\n")], 2),
    ([edit("    assert 1\n", "    assert 2\n"), "```python\n" + FILE.replace("assert 1", "assert 2", 1) + "```"], 3),  # falls back to the whole file
])
async def test_the_examiner_mends_its_checks_with_edits(tmp_path, monkeypatch, answers, calls):
    stage = _stage(tmp_path, ExaminerStage)
    asked = _answers(monkeypatch, stage, [f"```python\n{FILE}```", *answers, '{"loosened": []}'])
    mold = ProductMold(product_id="p", version="v1", client_name="C", order_id="o", run_id="r", summary="s", rules=[MoldRule(id="R1", title="A", description="d", moves_money=True)])
    await stage.run(order=_order("r", kind="new_product"), mold=mold)
    checks, _ = await stage.run(order=_order("r", kind="new_product"), mold=mold, repair_feedback=["test_a is wrong"])
    assert (checks / "test_holdout.py").read_text() == FILE.replace("assert 1", "assert 2", 1)
    assert len(asked) == calls + 1 and "LOOSENS" in asked.pop()["system"]  # the changed check is reviewed by the other model
    assert [s.harness for s in stage.ledger.load_stages()][-1] == "check-reviewer"
    assert "Answer with edits" not in asked[0]["system"] and "Answer with edits" in asked[1]["system"]
    assert "Output ONLY valid Python" not in asked[1]["system"]
    assert calls == 2 or "Answer with edits" not in asked[2]["system"]


@pytest.mark.parametrize("fits", [True, False])
async def test_the_builder_changes_a_file_with_edits(tmp_path, monkeypatch, fits):
    from tests.test_llm_pipeline import StubOpenAIServer

    real, whole, edited = StubOpenAIServer._respond, [], []

    def respond(self, sys_msg, usr_msg):
        if ALL_FILES in sys_msg:
            return "nothing usable"  # then each file is asked for by itself
        name = sys_msg.split("Write ONLY `")[1].split("`")[0] if "Write ONLY `" in sys_msg else ""
        if "Answer with edits" in sys_msg and name:
            if name != "rules.py":
                return "UNCHANGED"
            first = usr_msg.split("Current rules.py:\n```python\n")[1].split("\n")[0]
            edited.append(first)
            return edit(first + "\n" if fits else "no such line\n", first + "\nEDITED = True\n")
        if name == "rules.py":
            whole.append(name)
        if name == "test_unit.py":
            return "```python\ndef test_wrong():\n    assert False\n```"  # sends the build back once
        return real(self, sys_msg, usr_msg)

    monkeypatch.setattr(StubOpenAIServer, "_respond", respond)
    seen = []
    implement = BuilderStage.implement

    async def watched(self, **kw):
        sha = await implement(self, **kw)
        seen.append((kw["repo_dir"] / "rules.py").read_text())
        return sha

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", watched)
    await _build(tmp_path, monkeypatch, max_build_retries=2)
    assert edited and ("EDITED = True" in seen[-1]) is fits
    assert len(whole) == 1 + (0 if fits else len(edited))


@pytest.mark.parametrize("passes", [True, False])
async def test_a_gate_run_the_limit_interrupts_is_finished_and_counts(tmp_path, monkeypatch, passes):
    limit, start, real = 15.0, time.monotonic(), orchestrator_module.ReleaseGate.evaluate

    def evaluate(self, **kw):
        report = real(self, **{**kw, "max_mutants": 0})
        report.passed = passes
        time.sleep(max(0.0, start + limit + 2 - time.monotonic()))
        return report

    async def no_check(*_a, **_k):
        return "skipped", []

    monkeypatch.setattr(orchestrator_module.ReleaseGate, "evaluate", evaluate)
    monkeypatch.setattr(orchestrator_module, "run_practice_check", no_check)
    _cfg, tracker, world = await _build(tmp_path, monkeypatch, build_limit_s=limit)
    assert tracker.state == "live", tracker.note
    assert ("DEGRADED" in str(world.build_complete)) is not passes, world.build_complete


def test_edits_are_told_apart_by_file():
    one, two = edit("a\n", "b\n"), edit("c\n", "")
    found = edits_by_file(f"### FILE rules.py\n{one}\n## FILE: `app.py`\n{two}### FILE test_unit.py\n\n")
    assert {name: body.strip() for name, body in found.items()} == {"rules.py": one.strip(), "app.py": two.strip()}
    assert edits_by_file(one) == {} == edits_by_file("UNCHANGED")


@pytest.mark.parametrize("second,alone", [
    ("### FILE rules.py\n{0}### FILE test_unit.py\n{1}", []),
    ("### FILE rules.py\n{0}### FILE test_unit.py\n<<<<<<< FIND\nno such line\n=======\n>>>>>>> REPLACE\n", ["test_unit.py"]),
    ("### FILE rules.py\n{0}### FILE runtime_lib.py\n{1}", ["rules.py", "extractor.py", "app.py", "test_unit.py"]),
])
async def test_a_repair_edits_every_file_in_one_call(tmp_path, monkeypatch, second, alone):
    """A change of rehearsal 15 took 382 s: four calls, and four more for a failing unit test."""
    from tests.test_llm_pipeline import StubOpenAIServer

    real, apart, seen = StubOpenAIServer._respond, [], []

    def respond(self, sys_msg, usr_msg):
        if ALL_FILES in sys_msg:
            first = usr_msg.split("Current rules.py:\n```python\n")[1].split("\n")[0]
            return second.replace("{0}", edit(first + "\n", first + "\n# EDITED\n")).replace("{1}", edit("    assert False\n", "    assert True\n"))
        if "reply with the single word UNCHANGED" in sys_msg:
            apart.append(sys_msg.split("Write ONLY `")[1].split("`")[0])
            return edit("    assert False\n", "    assert True\n") if apart[-1] == "test_unit.py" else "UNCHANGED"
        if "Write ONLY `test_unit.py`" in sys_msg:
            return "```python\ndef test_wrong():\n    assert False\n```"
        return real(self, sys_msg, usr_msg)

    monkeypatch.setattr(StubOpenAIServer, "_respond", respond)
    implement = BuilderStage.implement

    async def watched(self, **kw):
        sha = await implement(self, **kw)
        seen.append(((kw["repo_dir"] / "rules.py").read_text(), list(self.last_verify_errors)))
        return sha

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", watched)
    _cfg, tracker, _world = await _build(tmp_path, monkeypatch, max_build_retries=1)
    assert tracker.state == "live", tracker.note
    assert apart == alone and seen[0][1] == []
    assert ("# EDITED" in seen[0][0]) is (len(alone) < 2)
