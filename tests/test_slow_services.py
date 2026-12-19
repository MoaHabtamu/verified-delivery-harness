"""When the client's services answer slowly, few calls wait at once and unfinished work goes on instead of starting again."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from delivery_harness.product_template import runtime_lib
from delivery_harness.product_template.runtime_lib import StateStore
from tests.test_round15_fixes import NOW


def _client(tmp_path, answer):
    """A world client whose service is `answer(tool, args)`, a coroutine."""
    async def serve(request: httpx.Request) -> httpx.Response:
        call = json.loads(request.content)["params"]
        return httpx.Response(200, json={"result": {"structuredContent": await answer(call["name"], call["arguments"])}})

    world = runtime_lib.ProductWorldClient("http://w", "t", StateStore(str(tmp_path / "s.sqlite")))
    world._initialized = True
    world._http = httpx.AsyncClient(transport=httpx.MockTransport(serve))
    return world


async def test_few_calls_wait_at_the_service_at_once_and_each_is_sent_once(tmp_path):
    waiting, peak, sent = 0, 0, 0
    one_at_a_time = asyncio.Lock()

    async def answer(_tool, args):
        nonlocal waiting, peak, sent
        waiting, sent = waiting + 1, sent + 1
        peak = max(peak, waiting)
        async with one_at_a_time:
            await asyncio.sleep(0.01)
        waiting -= 1
        return {"order_id": args["order_id"]}

    world = _client(tmp_path, answer)
    # Served one by one, 40 at once take 0.4 s, so most would pass this limit if it ran while they wait for a turn.
    world.timeout_seconds = world.overall_timeout_seconds = 0.3
    got = await asyncio.gather(*(world.call_tool("orders_get", {"order_id": f"O-{i}"}) for i in range(40)))
    assert [g["order_id"] for g in got] == [f"O-{i}" for i in range(40)]
    assert peak <= runtime_lib.WORLD_CALLS_AT_ONCE and sent == 40


async def test_one_delivery_reads_an_order_once_until_it_writes(tmp_path):
    calls: list[str] = []

    async def answer(tool, _args):
        calls.append(tool)
        return {"n": len(calls)}

    world = _client(tmp_path, answer)
    order = {"order_id": "O-1"}
    await world.call_tool("orders_get", order)
    await world.call_tool("orders_get", order)
    assert calls == ["orders_get"] * 2  # outside a delivery nothing is kept

    world.begin_request(runtime_lib.DeliverPayload(request_id="r1", kind="ticket.created", virtual_now=NOW, payload={"ticket_id": "T1"}))
    calls.clear()
    first = await world.call_tool("orders_get", order)
    first["n"] = "changed by the app"
    assert (await world.call_tool("orders_get", order))["n"] == 1 and calls == ["orders_get"]
    await world.call_tool("helpdesk_reply", {"ticket_id": "T1", "text": "Hi"}, idempotency_key="k1")
    await world.call_tool("orders_get", order)
    assert calls == ["orders_get", "helpdesk_reply", "orders_get"]
    for _ in range(2):  # the answer to these can change by itself
        await world.call_tool("teamchat_get_approval", {"approval_id": "A1"})
    assert calls[3:] == ["teamchat_get_approval"] * 2


@pytest.mark.parametrize("stopped", [False, True])
async def test_work_still_going_at_the_deadline_is_finished_not_started_again(tmp_path, monkeypatch, stopped):
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "http://w")
    monkeypatch.setenv("WORLD_APP_TOKEN", "t")
    started, finished = [], []

    async def handler(req, _world, _store, extractor):
        started.append(req.request_id)
        extractor._req_usage_var.get()["input_tokens"] += 5
        await asyncio.sleep(1.5)
        extractor._req_usage_var.get()["input_tokens"] += 7
        finished.append(req.request_id)
        return "handled", "Recorded"

    app = runtime_lib.create_product_app(version="v1", handler=handler)
    body = {"request_id": "r1", "kind": "ticket.created", "virtual_now": NOW, "payload": {"ticket_id": "T1"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as client:
        answer = (await client.post("/deliver", json=body, headers={"X-Deliver-Budget-S": "1"})).json()
        assert answer["status"] == "deferred" and answer["usage"]["input_tokens"] == 5
        if stopped:  # the change-over stops it, and the next version takes it from the store
            await client.post("/_stop_retries")
        await asyncio.sleep(1.6)
        after = (await client.post("/_retry_reports", json={})).json()
    assert started == ["r1"]
    if stopped:
        assert finished == [] and after == {"reports": [], "pending": 1}
    else:
        assert finished == ["r1"] and after["pending"] == 0
        assert (after["reports"][0]["status"], after["reports"][0]["usage"]["input_tokens"]) == ("handled", 7)


@pytest.mark.parametrize("down,tries", [(True, 2), (False, 1)])
async def test_a_ticket_whose_outage_the_app_caught_itself_is_tried_again(tmp_path, monkeypatch, down, tries):
    """Friday's third attempt: the app answered `deferred, retrying` to a 503, so the runtime saw no failure and nothing retried it."""
    monkeypatch.setenv("PRODUCT_STATE_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "http://w")
    monkeypatch.setenv("WORLD_APP_TOKEN", "t")
    started: list[str] = []

    async def failing(_self, _name, _arguments, **_kw):
        raise RuntimeError("World HTTP 503: busy" if down else "Tool orders_get error: order_unknown")

    async def working(_self, _name, _arguments, **_kw):
        return {"ok": True}

    async def handler(req, world, _store, _extractor):
        started.append(req.request_id)
        monkeypatch.setattr(runtime_lib.ProductWorldClient, "_call_tool", failing if len(started) == 1 else working)
        try:
            await world.call_tool("orders_get", {"order_id": "O-1"})
        except RuntimeError:
            return "deferred", "Please bear with us."
        return "handled", "Done"

    app = runtime_lib.create_product_app(version="v1", handler=handler)
    body = {"request_id": "r1", "kind": "ticket.created", "virtual_now": NOW, "payload": {"ticket_id": "T1"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as client:
        assert (await client.post("/deliver", json=body)).json()["status"] == "deferred"
        await asyncio.sleep(1.4)
        after = (await client.post("/_retry_reports", json={})).json()
    assert started == ["r1"] * tries and after["pending"] == 0
    assert [r["status"] for r in after["reports"]] == (["handled"] if down else [])
