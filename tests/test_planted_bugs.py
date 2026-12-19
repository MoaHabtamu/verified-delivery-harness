"""Where the gate plants its bugs. In rehearsal 13's replays two of six went into `number < 0`, which no rule states and no check can see."""

from __future__ import annotations

import pytest

from delivery_harness.gate import _generate_ast_mutants

RULES = '''
LIMIT = 6000

def exact_cents(refund):
    if type(refund) is int:
        return refund if refund >= 0 else None
    if refund < 0:
        return None
    return int(refund)

def decide(record, refund_credit_limit, cents):
    if not isinstance(record, dict) or record.get("refund") is None or record.get("credit") is None:
        return None
    if record["kind"] == "spoiled" and cents:
        return "refund"
    return "credit"

def needs_approval(cents):
    return cents > LIMIT
'''


def _planted(tmp_path, source):
    (tmp_path / "rules.py").write_text(source)
    return {m.mutant_id: m for m in _generate_ast_mutants(tmp_path, max_mutants=12)}


def test_bugs_go_into_rules_and_not_into_checks_on_the_data(tmp_path):
    planted = _planted(tmp_path, RULES)
    assert "return cents < LIMIT" in planted["AST-FLIP-GT"].mutated_source
    assert "return cents >= LIMIT" in planted["AST-BOUNDARY-GT"].mutated_source
    assert "AST-FLIP-LTE" not in planted and "AST-BOUNDARY-LT" not in planted
    guard = next(m for name, m in planted.items() if name.startswith("AST-BYPASS-"))
    assert "spoiled" in guard.description
    assert "record['kind'] == 'spoiled' or cents" in planted["AST-FLIP-BOOLOP"].mutated_source


@pytest.mark.parametrize("rule", ["days < 0.5", "days <= 0", "days < 1", "days < WINDOW"])
def test_a_rule_with_a_limit_still_gets_its_bugs(tmp_path, rule):
    planted = _planted(tmp_path, f"WINDOW = 30\n\ndef late(days):\n    return {rule}\n")
    assert "AST-FLIP-LTE" in planted and "AST-BOUNDARY-LT" in planted


def test_a_type_check_is_still_used_when_there_is_no_other_guard(tmp_path):
    assert any(name.startswith("AST-BYPASS-") for name in _planted(tmp_path, "def f(x):\n    if not isinstance(x, str):\n        return 1\n"))
