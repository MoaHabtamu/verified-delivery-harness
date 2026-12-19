"""What Friday's first run showed: with no sample record to copy, the app and its checks each guessed the records' fields,
and the builder was told that checks failed but not what its own app had done in them."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from delivery_harness.discovery import _shows_record
from delivery_harness.examiner import HOLDOUT_HARNESS_PY
from delivery_harness.gate import _trace_rows, app_behaviour, trace_for_examiner
from delivery_harness.models import ProductMold

ROWS = [
    {"test": "test_holdout.py::test_a[x::y]", "deliver": "ticket.created", "virtual_now": "2026-01-02T10:00:00Z", "payload": {"ticket_id": "T-secret"}},
    {"test": "test_holdout.py::test_a[x::y]", "tool": "orders_get", "args": {"order_id": "ORD-777001"}, "result": {"order_id": "ORD-777001", "items": [{"name": "Stew", "price": 1250}]}},
    {"test": "test_holdout.py::test_a[x::y]", "tool": "payments_refund", "args": {"amount": 1250}, "error": "exceeds_remaining"},
    {"test": "test_holdout.py::test_a[x::y]", "tool": "helpdesk_reply", "args": {"ticket_id": "T-secret", "text": "Please confirm when the box 98765 arrived."}, "result": {"ok": True}},
    {"test": "test_holdout.py::test_a[x::y]", "answer": json.dumps({"status": "handled", "summary": "asked"})},
    {"test": "test_holdout.py::test_b", "deliver": "ticket.created", "virtual_now": "", "payload": {}},
    {"test": "test_holdout.py::test_b", "answer": json.dumps({"status": "deferred"})},
]


def _rows(tmp_path: Path) -> dict:
    path = tmp_path / "t.trace"
    path.write_text("\n".join(json.dumps(r) for r in ROWS) + "\nnot json\n", encoding="utf-8")
    return _trace_rows(path)


def test_builder_is_told_what_its_app_did_but_nothing_of_the_check(tmp_path: Path) -> None:
    told = "\n".join(app_behaviour(_rows(tmp_path), ["test_a[x::y]"]))
    assert "orders_get, then payments_refund refused: exceeds_remaining, then helpdesk_reply" in told
    assert "Please confirm when the box N arrived." in told and "answered `handled`" in told
    assert '"price": "int"' in told  # the field's name and type
    for hidden in ("1250", "Stew", "T-secret", "777001", "98765", "test_a", "deferred"):
        assert hidden not in told


def test_nothing_is_said_when_no_check_failed(tmp_path: Path) -> None:
    assert app_behaviour(_rows(tmp_path), []) == []
    assert _trace_rows(tmp_path / "absent") == {}


def test_examiner_sees_the_whole_exchange(tmp_path: Path) -> None:
    seen = trace_for_examiner(_rows(tmp_path)["test_a[x::y]"])
    assert "T-secret" in seen and "1250" in seen and "error exceeds_remaining" in seen and "handled" in seen


def test_an_empty_search_shows_no_record() -> None:
    assert not _shows_record({"ticket_ids": []}) and not _shows_record(None)
    assert _shows_record({"ticket_ids": ["T1"]}) and _shows_record({"remaining": 0})


def test_assumed_answers_are_kept_apart_from_real_ones() -> None:
    mold = ProductMold(product_id="p", version="v1", client_name="c", order_id="o", run_id="r", summary="s", rules=[],
                       sample_tool_outputs={"a": 1}, assumed_tool_outputs={"b": 2})
    again = ProductMold.model_validate(mold.model_dump(mode="json"))
    assert again.sample_tool_outputs == {"a": 1} and again.assumed_tool_outputs == {"b": 2}
    assert ProductMold(product_id="p", version="v1", client_name="c", order_id="o", run_id="r", summary="s").assumed_tool_outputs == {}


def test_check_runner_writes_the_trace() -> None:
    ast.parse(HOLDOUT_HARNESS_PY)
    assert "HARNESS_APP_TRACE" in HOLDOUT_HARNESS_PY


async def test_standard_questions_are_asked_when_the_model_rounds_fail(tmp_path: Path) -> None:
    from contextlib import nullcontext

    import pytest

    from delivery_harness.config import HarnessConfig
    from delivery_harness.discovery import DiscoveryStage
    from delivery_harness.ledger import LedgerStore
    from delivery_harness.models import SubmitOrderRequest

    class NoPlan:
        def is_available(self, provider=None):
            return True

        def track_stage_spend(self):
            return nullcontext([])

        async def complete(self, **kwargs):
            raise RuntimeError("unreadable")

    class World:
        async def view(self):
            return {"personas": [{"id": "ops", "name": "Ops"}]}

        async def list_tools(self):
            return []

        async def list_resources(self):
            return []

        async def ask_person(self, pid, q):
            return {"answer": "An answer long enough to say something concrete about the work we do here."}

    cfg = HarnessConfig.from_env(base_dir=tmp_path / "ws")
    ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
    order = SubmitOrderRequest(order_id="o1", run_id="r1", kind="new_product", client_name="C", request_text="Work",
                               world={"mcp_url": "http://x", "factory_token": "t", "app_token": "a"}, virtual_now="2026-12-14T00:00:00Z")
    with pytest.raises(RuntimeError):
        await DiscoveryStage(cfg, NoPlan(), ledger).run(order=order, product_id="c", version="v1", world=World())  # type: ignore[arg-type]
    asked = [t["question"] for t in json.loads((cfg.conversations_dir / "c-o1.json").read_text())["turns"]]
    assert len(asked) == 3 and "Which cases must always go to a person?" in asked
