"""What rehearsal 13 showed: a product that passed all 45 checks three times was thrown away, because the checks caught 3 of 7 planted bugs."""

from __future__ import annotations

import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.gate import ReleaseGate
from tests.test_round15_fixes import _build


def _planted(monkeypatch, caught):
    """Let the checks catch the planted bugs `caught(n, target_rule)` says, n counting the bugs of one gate run."""
    real, seen = ReleaseGate._run_mutant, []

    def run(self, *, mutant, **kw):
        seen.append(mutant.target_rule)
        result = real(self, mutant=mutant, **kw)
        return result.model_copy(update={"status": "killed" if caught(len(seen), mutant.target_rule) else "survived"})

    monkeypatch.setattr(ReleaseGate, "_run_mutant", run)
    return seen


async def test_the_repeat_memory_alone_does_not_fail_checks_that_catch_half_the_rule_bugs(tmp_path, monkeypatch):
    reports, real = [], ReleaseGate.evaluate

    def evaluate(self, **kw):
        reports.append(real(self, **kw))
        return reports[-1]

    monkeypatch.setattr(ReleaseGate, "evaluate", evaluate)
    _planted(monkeypatch, lambda n, rule: rule != "idempotency" and n % 2 == 1)
    _cfg, tracker, world = await _build(tmp_path, monkeypatch, max_build_retries=1)
    policy = [m for m in reports[0].mutations if m.target_rule != "idempotency"]
    caught = sum(m.status == "killed" for m in policy)
    assert reports[0].passed is (caught * 2 >= len(policy)), reports[0].failure_summary
    assert any(m.target_rule == "idempotency" and m.status == "survived" for m in reports[0].mutations)  # still reported
    assert "DEGRADED" not in str(world.build_complete), tracker.note


@pytest.mark.parametrize("mended_by,builds,released", [(3, 1, True), (9, 2, False)])
async def test_weak_checks_are_mended_without_another_build(tmp_path, monkeypatch, mended_by, builds, released):
    built, examined = [], []
    implement, run = orchestrator_module.BuilderStage.implement, orchestrator_module.ExaminerStage.run

    async def watched_build(self, **kw):
        built.append(kw.get("attempt"))
        return await implement(self, **kw)

    async def watched_examiner(self, **kw):
        examined.append(kw.get("repair_feedback"))
        return await run(self, **kw)

    monkeypatch.setattr(orchestrator_module.BuilderStage, "implement", watched_build)
    monkeypatch.setattr(orchestrator_module.ExaminerStage, "run", watched_examiner)
    _planted(monkeypatch, lambda n, rule: len(examined) > mended_by)
    _cfg, tracker, world = await _build(tmp_path, monkeypatch, max_build_retries=2)
    assert len(built) == builds, tracker.note
    assert ("DEGRADED" not in str(world.build_complete)) is released
    assert len(examined) == 1 + min(mended_by, 4)
    assert all(any("bug was planted" in line for line in feedback) for feedback in examined[1:])  # told which bugs got through
