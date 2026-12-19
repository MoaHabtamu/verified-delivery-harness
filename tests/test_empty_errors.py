"""An error without a reason says nothing about the request: it is tried again, with the same key, and never taken for a refusal."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

import delivery_harness.product_template.runtime_lib as rt
import delivery_harness.world_client as wc
from delivery_harness.config import HarnessConfig
from delivery_harness.deployer import NOTIFY_TRIES, BlueGreenDeployer

EMPTY = {"code": 0, "message": ""}
AS_TEXT = lambda d: {"result": {"content": [{"type": "text", "text": json.dumps(d)}]}}  # noqa: E731
BUSY = {
    "rpc error": {"error": EMPTY},
    "refused result": AS_TEXT({"ok": False, "error": EMPTY}),
    "no error given": AS_TEXT({"ok": False, "error": None}),
    "inside the response": AS_TEXT({"ok": True, "data": {"status": "error", "response": {"error": EMPTY}}}),
    "isError with the error as text": {"result": {"isError": True, "content": [{"type": "text", "text": json.dumps(EMPTY)}]}},
    "isError without text": {"result": {"isError": True, "content": [{"type": "text", "text": ""}]}},
    "relay failed": AS_TEXT({"ok": False, "error": {"code": "internal", "message": "the relay failed; try again"}}),
}
TOOLS = [{"name": "payments_refund", "inputSchema": {"type": "object", "properties": {"order_id": {}, "idempotency_key": {}}}}]


def world(answers: list[dict], calls: list[dict]):
    """A service that gives `answers` to tools/call in turn, and the last one from then on."""

    def handle(request: httpx.Request) -> httpx.Response:
        msg = json.loads(request.content)
        if msg["method"] == "tools/list":
            return httpx.Response(200, json={"id": 1, "result": {"tools": TOOLS}})
        if msg["method"] != "tools/call":
            return httpx.Response(200, json={"id": 1, "result": {}})
        calls.append(msg["params"])
        return httpx.Response(200, json={"id": 1, **answers[min(len(calls), len(answers)) - 1]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real(0))


def app_client(tmp_path, answers, calls):
    client = rt.ProductWorldClient("http://world.test/mcp", "t", rt.StateStore(str(tmp_path / "s.sqlite")))
    client._http = world(answers, calls)
    return client


@pytest.mark.parametrize("busy", BUSY.values(), ids=BUSY.keys())
def test_the_app_sends_the_same_write_again(tmp_path, busy):
    calls: list[dict] = []
    client = app_client(tmp_path, [busy, busy, AS_TEXT({"ok": True, "data": {"refund_id": "R1"}})], calls)
    got = asyncio.run(client.call_tool("payments_refund", {"order_id": "A1"}, idempotency_key="k1"))
    assert got == {"refund_id": "R1"} and len(calls) == 3
    assert len({c["arguments"]["idempotency_key"] for c in calls}) == 1


@pytest.mark.parametrize("busy", BUSY.values(), ids=BUSY.keys())
def test_an_empty_error_that_stays_is_an_outage_not_a_refusal(tmp_path, busy):
    with pytest.raises(RuntimeError) as failed:
        asyncio.run(app_client(tmp_path, [busy], []).call_tool("payments_refund", {"order_id": "A1"}, idempotency_key="k1"))
    assert rt.ProductWorldClient._is_transient_message(str(failed.value))


def test_a_refusal_with_a_reason_is_not_sent_again(tmp_path):
    for refusal in ({"code": "order_unknown", "message": ""}, {"code": 0, "message": "amount is too high"}, {"code": -32602, "message": ""}):
        calls: list[dict] = []
        with pytest.raises(RuntimeError):
            asyncio.run(app_client(tmp_path, [AS_TEXT({"ok": False, "error": refusal})], calls).call_tool("payments_refund", {"order_id": "A1"}, idempotency_key="k"))
        assert len(calls) == 1, refusal


@pytest.mark.parametrize("busy", BUSY.values(), ids=BUSY.keys())
def test_the_harness_asks_again_too(busy):
    calls: list[dict] = []

    async def go():
        client = wc.WorldMCPClient("http://world.test/mcp", "t")
        client._http = world([busy, busy, AS_TEXT({"ok": True, "data": {"persona": "p"}})], calls)
        return await client.call_tool("ask_person", {"persona_id": "p"})

    assert asyncio.run(go()) == {"persona": "p"} and len(calls) == 3


def test_the_tool_list_survives_a_minute_of_bad_gateways():
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["method"] != "tools/list":
            return httpx.Response(200, json={"id": 1, "result": {}})
        seen.append(1)
        return httpx.Response(502) if len(seen) < 12 else httpx.Response(200, json={"id": 1, "result": {"tools": TOOLS}})

    async def go():
        client = wc.WorldMCPClient("http://world.test/mcp", "t")
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        return await client.list_tools()

    assert asyncio.run(go()) == TOOLS


@pytest.mark.parametrize("error,tries", [
    (wc.WorldToolError("report_change_live", "HTTP 502", 502, transient=True), NOTIFY_TRIES),
    (wc.WorldToolError("report_change_live", "order_unknown"), 1),
])
def test_a_change_is_reported_again_after_an_outage_only(tmp_path, monkeypatch, error, tries):
    deployer = BlueGreenDeployer(HarnessConfig(base_dir=tmp_path), None)  # type: ignore[arg-type]
    calls, stopped = [], []

    async def activate(candidate):
        return None

    async def notify():
        calls.append(1)
        raise error

    monkeypatch.setattr(deployer, "_trigger_activate", activate)
    monkeypatch.setattr(deployer, "_terminate_process", stopped.append)
    with pytest.raises(wc.WorldToolError):
        asyncio.run(deployer.atomic_switch_with_notify(SimpleNamespace(product_id="p"), notify))
    assert len(calls) == tries and stopped and "p" not in deployer._active

    calls.clear()

    async def second_time_lucky():
        calls.append(1)
        if len(calls) < 3:
            raise wc.WorldToolError("report_change_live", "", transient=True)

    asyncio.run(deployer.atomic_switch_with_notify(SimpleNamespace(product_id="p"), second_time_lucky))
    assert len(calls) == 3 and "p" in deployer._active
