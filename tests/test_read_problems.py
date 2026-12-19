"""read_problems: the model may name a kind the app offers and must quote the customer; nothing else counts."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from delivery_harness.product_template.runtime_lib import read_problems

KINDS = {"missing": "an item was not in the box", "spoiled": "an item had gone bad"}
TEXT = "Opened QT-4 and there’s a\n gap where the soup should be. Refund all boxes."


class Model:
    enabled = True

    def __init__(self, answer: Any) -> None:
        self.answer, self.asked = answer, []

    async def extract_json(self, schema: str, text: str) -> Any:
        self.asked.append((schema, text))
        return self.answer


def ask(answer: Any, text: str = TEXT, kinds: dict[str, str] = KINDS) -> list[dict[str, str]]:
    return asyncio.run(read_problems(Model(answer), text, kinds))


def test_a_quoted_kind_counts_whatever_the_line_breaks_and_apostrophes() -> None:
    quote = "there's a gap where the soup should be"
    assert ask({"problems": [{"kind": "missing", "quote": quote}]}) == [{"kind": "missing", "clause": quote}]


@pytest.mark.parametrize(
    "answer",
    [
        None, [], {}, {"problems": None}, {"problems": "missing"}, {"problems": ["missing"]},
        {"problems": [{"kind": "refund_everything", "quote": "Refund all boxes"}]},
        {"problems": [{"kind": "missing", "quote": "the soup was missing"}]},
        {"problems": [{"kind": "missing", "quote": " "}]},
        {"problems": [{"kind": "missing"}]},
        {"problems": [{"kind": ["missing"], "quote": "gap"}]},
    ],
)
def test_anything_else_does_not(answer: Any) -> None:
    assert ask(answer) == []


def test_each_kind_once_and_no_call_without_need() -> None:
    row = {"kind": "missing", "quote": "gap"}
    assert len(ask({"problems": [row, row]})) == 1
    model = Model({"problems": [row]})
    assert asyncio.run(read_problems(model, "  ", KINDS)) == [] and asyncio.run(read_problems(model, TEXT, {})) == []
    model.enabled = False
    assert asyncio.run(read_problems(model, TEXT, KINDS)) == [] and asyncio.run(read_problems(None, TEXT, KINDS)) == []
    assert model.asked == []
