"""Attempt 2 on Friday passed 45 checks on record fields that do not exist: the app and the checks shared the same guess.
Records an earlier run really saw now go into the next build, and the checks' mock service cannot send any other field."""

from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path

from delivery_harness import records
from delivery_harness.cli import main
from delivery_harness.config import HarnessConfig
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.examiner import HOLDOUT_HARNESS_PY, record_fields
from delivery_harness.ledger import LedgerStore
from delivery_harness.models import ProductMold, SubmitOrderRequest

FULL = {"order": {"id": "O-1", "customer": "c1", "total": 2500, "lines": [{"item": "pie", "price": "12.50"}]}}
THIN = {"order": {"customer": "c2", "total": 900}}


def _row(tool: str, answer: object, **more: object) -> str:
    wrapped = {"structuredContent": {"ok": True, "data": {"status": "ok", "response": answer, "tool": tool}}, **more}
    return json.dumps({"t": 1.0, "tool": tool, "args": {}, "result": json.dumps(wrapped)})


def _run_folder(tmp_path: Path) -> Path:
    state = tmp_path / "run" / "state" / "sandbox_live" / "product_state"
    for name, rows in {
        "box-1": [_row("orders_get", THIN), _row("orders_get", FULL), _row("orders_get", FULL), _row("payments_refund", {"refund_id": "R"}),
                  _row("orders_get", {"error": "order_unknown"}), _row("policy_read", {"page": 1}, isError=True), '{"tool": "orders_get", "result": "{cut'],
        "box-1-practice-9": [_row("orders_search", {"order_ids": ["practice"]})],
    }.items():
        (state / name).mkdir(parents=True)
        (state / name / f"app_calls-{name}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return tmp_path / "run"


def test_a_run_teaches_each_form_of_a_record_once_fullest_first(tmp_path: Path) -> None:
    assert records.collect(_run_folder(tmp_path)) == {"orders_get": [FULL, THIN]}  # no write, refusal, error or practice answer


def test_a_debrief_teaches_the_same_and_one_ticket_per_wording(tmp_path: Path) -> None:
    def step(tool: str, result: object, component: str = "live.orders", status: str = "ok") -> dict:
        return {"type": "service.called", "tool": {"tool": tool, "result": result, "component": component, "status": status}}

    late = [{"ticket_id": f"T-{i}", "text": f"It never came, AB-{i + 1}."} for i in range(3)]
    path = tmp_path / "debrief.json"
    path.write_text(json.dumps({"steps": [
        {"type": "person.asked", "tool": None}, step("orders_get", THIN), step("orders_get", FULL), step("orders_get", {}, status="refused"),
        step("orders_get", {"order": {"id": "practice"}}, component="practice.orders"), *(step("helpdesk_get_ticket", t) for t in late)]}))
    assert records.collect(path) == {"orders_get": [FULL, THIN], "helpdesk_get_ticket": [{"ticket_id": "T-0", "text": "It never came, AB-901."}]}


def test_learning_again_keeps_the_notes_and_other_tools(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HARNESS_KNOWN_RECORDS_DIR", str(tmp_path / "known"))
    path = tmp_path / "known" / "the-box-co.json"
    path.parent.mkdir()
    note = {"text": "Some orders have no lines.", "source": "staff"}
    path.write_text(json.dumps({"client_name": "The Box Co", "sources": ["run 1"], "notes": [note], "answers": {"orders_search": [{"order_ids": ["O-9"]}]}}))
    assert main(["learn-records", str(_run_folder(tmp_path)), "--client", "The Box Co", "--source", "run 2"]) == 0
    known = records.load(tmp_path / "known", "the box co")
    assert known["sources"] == ["run 1", "run 2"] and known["notes"] == [note]
    assert known["answers"] == {"orders_search": [{"order_ids": ["O-9"]}], "orders_get": [FULL, THIN]}
    assert records.load(tmp_path / "known", "Another Co") == {}


def test_the_checks_mock_sends_only_fields_the_real_service_has(tmp_path: Path) -> None:
    mold = ProductMold(product_id="p", version="v1", client_name="c", order_id="o", run_id="r", summary="s",
                       sample_tool_outputs={"orders_get": THIN, "policy_list": {"pages": []}}, more_tool_outputs={"orders_get": [FULL]})
    (tmp_path / "record_fields.json").write_text(record_fields(mold), encoding="utf-8")
    space: dict = {"__file__": str(tmp_path / "holdout_harness.py"), "__name__": "holdout_harness"}
    exec(compile(HOLDOUT_HARNESS_PY, "holdout_harness.py", "exec"), space)
    fields = space["_real_fields"]()
    assert list(fields) == ["orders_get"]  # what only practice showed is not held to its few fields
    made_up = {"order": {"id": "O-2", "customer": "c", "subscription_id": "S-1", "lines": [{"item": "pie", "price": "9.00", "unit_price": 900}]}}
    assert space["_only_real"](made_up, fields["orders_get"]) == {"order": {"id": "O-2", "customer": "c", "lines": [{"item": "pie", "price": "9.00"}]}}
    assert space["_only_real"]({"order_id": "O-2", "items": []}, fields["orders_get"]) == {}


async def test_the_next_order_starts_from_the_records_seen(tmp_path: Path) -> None:
    cfg = HarnessConfig.from_env(base_dir=tmp_path / "ws")
    cfg.known_records_dir.mkdir(parents=True, exist_ok=True)
    records.client_file(cfg.known_records_dir, "Box Co").write_text(json.dumps({
        "client_name": "Box Co", "sources": ["run 1"], "notes": [{"text": "Some orders have no lines.", "source": "staff"}],
        "answers": {"orders_get": [FULL, THIN], "gone_tool": [{"a": 1}]}}))
    asked: list[dict] = []

    class Model:
        def is_available(self, provider=None):
            return True

        def track_stage_spend(self):
            return nullcontext([])

        async def complete(self, **kwargs):
            asked.append(kwargs)
            raise RuntimeError("no answer")

    class World:
        async def view(self):
            return {"personas": [{"id": "ops", "name": "Ops"}]}

        async def list_tools(self):
            return [{"name": "orders_get", "description": "One order", "inputSchema": {"required": ["order_id"], "properties": {"order_id": {}}}}]

        async def list_resources(self):
            return []

        async def call_tool(self, name, args):
            raise RuntimeError("order_unknown")

        async def ask_person(self, pid, q):
            return {"answer": "We refund a missing meal at its price, and a person looks at anything we cannot price."}

    order = SubmitOrderRequest(order_id="o1", run_id="r1", kind="new_product", client_name="Box Co", request_text="Work",
                               world={"mcp_url": "http://x", "factory_token": "t", "app_token": "a"}, virtual_now="2026-12-14T00:00:00Z")
    stage = DiscoveryStage(cfg, Model(), LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir))  # type: ignore[arg-type]
    try:
        await stage.run(order=order, product_id="c", version="v1", world=World())  # type: ignore[arg-type]
    except RuntimeError:
        pass  # this model never answers; what it was shown is what counts
    shown = [json.loads(a["user"].split("\n\nPrevious JSON")[0]) for a in asked]
    assert shown and all(s["sample_tool_outputs"] == {"orders_get": FULL} and s["more_tool_outputs"] == {"orders_get": [THIN]} for s in shown)
    assert all(s["record_notes"] == ["Some orders have no lines. (source: staff)"] for s in shown)

    Model.is_available = lambda self, provider=None: False  # type: ignore[method-assign]
    mold, _, _ = await stage.run(order=order, product_id="c", version="v1", world=World())  # type: ignore[arg-type]
    assert mold.more_tool_outputs == {"orders_get": [THIN]} and mold.record_notes and mold.sample_tool_outputs["orders_get"] == FULL
