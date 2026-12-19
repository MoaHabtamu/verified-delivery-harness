"""Connections to Sim Hours that never open, as measured on 19 December 2026: one in ten, while the next one opened at once."""

from __future__ import annotations

import json

import httpx
import pytest

from delivery_harness.product_template import runtime_lib
from delivery_harness.world_client import WorldMCPClient, WorldToolError


def _service(monkeypatch, dead: int, reads_time_out: bool = False):
    """A service whose first `dead` connections never open; gives the calls that reached it and the connect limits asked for."""
    reached, limits = [], []

    def answer(request):
        limits.append(request.extensions["timeout"]["connect"])
        if len(limits) <= dead:
            raise httpx.ConnectTimeout("", request=request)
        body = json.loads(request.content)
        reached.append(body["method"])
        if reads_time_out:
            raise httpx.ReadTimeout("", request=request)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": {"structuredContent": {"acked": True}}})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**{k: v for k, v in kw.items() if k != "limits"}, transport=httpx.MockTransport(answer)))
    return reached, limits


async def test_a_call_that_is_never_retried_still_gets_another_connection(monkeypatch):
    reached, limits = _service(monkeypatch, dead=2)
    client = WorldMCPClient("http://relay", "t", keep_alive=True)
    client._initialized = True
    assert await client.call_tool("endpoint_inbox_ack", {"message_id": "m"}, retries=0, timeout_override=4.0) == {"acked": True}
    assert reached == ["tools/call"] and max(limits) <= 2.0


async def test_a_call_that_was_sent_is_not_sent_again(monkeypatch):
    reached, _ = _service(monkeypatch, dead=1, reads_time_out=True)
    client = WorldMCPClient("http://relay", "t", keep_alive=True)
    client._initialized = True
    with pytest.raises(WorldToolError):
        await client.call_tool("endpoint_inbox_ack", {"message_id": "m"}, retries=0, timeout_override=4.0)
    assert reached == ["tools/call"]


async def test_the_live_app_does_not_wait_long_for_a_connection(tmp_path, monkeypatch):
    reached, limits = _service(monkeypatch, dead=1)
    world = runtime_lib.ProductWorldClient("http://world", "t", runtime_lib.StateStore(tmp_path / "s.sqlite"))
    world._initialized, world._tool_fields = True, {"helpdesk_get_ticket": {"ticket_id"}}
    assert await world.call_tool("helpdesk_get_ticket", {"ticket_id": "T-1"}) == {"acked": True}
    assert reached == ["tools/call"] and max(limits) <= 2.0
