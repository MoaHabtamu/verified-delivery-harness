"""Factory contract v1 as updated on Dec 15: message deduplication, product webhooks, and the relay transport."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from delivery_harness import orchestrator as orchestrator_module
from delivery_harness.config import HarnessConfig, normalize_public_url
from delivery_harness.models import DeliverResponse
from delivery_harness.orchestrator import HarnessOrchestrator, event_key
from delivery_harness.product_template.runtime_lib import ApprovalGuardError, ProductWorldClient, StateStore
from delivery_harness.relay import RelayAuthError, RelayRunner, normalize_relay_url, parse_inbox
from delivery_harness.security import sign_request, verify_simhours_request
from delivery_harness.server import create_front_door_app
from delivery_harness.world_client import contract_release
from tests.mock_relay import MockRelay
from tests.mock_simhours import HaldenWorldSimulator

SECRET = "whsec_ZnJvbnQtZG9vci1zZWNyZXQ="
HOOK_SECRET = "whsec_d29ybGQtd2ViaG9vay1zZWNyZXQ="
NOW = "2026-12-14T10:00:00Z"
APPROVED = {
    "type": "approval.decided",
    "timestamp": "2027-01-01T00:00:00Z",
    "data": {"approval_id": "ap_1", "subject": "TK-102", "amount": 41200, "decision": "approved", "by": "tomas"},
}


class FakeProduct:
    """Stands in for the deployer: records what reaches the live version and caches by request_id, as it does."""

    def __init__(self, orch) -> None:
        self.calls = []
        self.cache = {}
        self.failures = 0
        self.hold: asyncio.Event | None = None
        orch.deployer.deliver = self.deliver
        orch._product_runs["p1"] = "run-1"
        orch._webhook_secrets["p1"] = [HOOK_SECRET]
        orch._virtual_now["p1"] = NOW
        orch.latest_product_id = "p1"

    async def deliver(self, req, budget_s=None):
        if req.request_id in self.cache:
            return self.cache[req.request_id], True, {}
        self.calls.append(req)
        if self.hold:
            await self.hold.wait()
        if self.failures:
            self.failures -= 1
            raise RuntimeError("live version unreachable")
        res = DeliverResponse(request_id=req.request_id, status="handled", served_by_version="v1", summary="x" * 3000)
        self.cache[req.request_id] = res
        return res, False, {}


@asynccontextmanager
async def front_door(tmp_path, **overrides):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.registration_secret = SECRET
    for key, value in overrides.items():
        setattr(cfg, key, value)
    app, orch = create_front_door_app(cfg)
    async with app.app.router.lifespan_context(app.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            yield client, orch


def rpc(tool: str, args: dict) -> bytes:
    return json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    ).encode()


async def call(client, raw: bytes, message_id: str | None = None, **headers):
    return await client.post(
        "/mcp",
        content=raw,
        headers={
            **sign_request(SECRET, raw, message_id=message_id),
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **headers,
        },
    )


async def hook(client, event: dict, message_id: str, secret: str = HOOK_SECRET, product: str = "p1"):
    raw = json.dumps(event).encode()
    return await client.post(
        f"/webhooks/{product}", content=raw, headers=sign_request(secret, raw, message_id=message_id)
    )


DELIVER = {"product_id": "p1", "request_id": "r1", "kind": "ticket.created", "virtual_now": NOW, "payload": {}}


# --- Front door -------------------------------------------------------------------------------------


async def test_repeated_webhook_id_gets_the_first_answer_once(tmp_path):
    async with front_door(tmp_path) as (client, orch):
        product = FakeProduct(orch)
        product.hold = asyncio.Event()
        raw = rpc("deliver", DELIVER)
        # A repeat that arrives while the first is running must join it.
        first, second = asyncio.create_task(call(client, raw, "msg-1")), asyncio.create_task(call(client, raw, "msg-1"))
        await asyncio.sleep(0.1)
        product.hold.set()
        answers = [await first, await second, await call(client, raw, "msg-1")]
        assert len({a.content for a in answers}) == 1 and answers[0].status_code == 200
        assert len(product.calls) == 1
        assert len(orch.ledger.load_deliveries()) == 1, "a repeated message must not be logged as another delivery"
        result = answers[0].json()["result"]["structuredContent"]
        assert len(result["summary"]) == 2000


async def test_a_failed_message_is_not_replayed(tmp_path):
    async with front_door(tmp_path) as (client, orch):
        product = FakeProduct(orch)
        product.failures = 1
        raw = rpc("deliver", DELIVER)
        assert (await call(client, raw, "msg-1")).json()["result"]["isError"] is True
        assert not (await call(client, raw, "msg-1")).json()["result"].get("isError")


async def test_order_status_release_is_a_string_or_absent_and_change_needs_a_product(tmp_path):
    async with front_door(tmp_path) as (client, orch):
        status = (await call(client, rpc("order_status", {"order_id": "nope"}))).json()["result"]["structuredContent"]
        assert status["state"] == "failed" and "release" not in status
        order = {
            "order_id": "o2", "run_id": "r", "kind": "change", "client_name": "C", "request_text": "t",
            "virtual_now": NOW, "world": {"mcp_url": "http://127.0.0.1:1", "factory_token": "f", "app_token": "a"},
        }
        answer = (await call(client, rpc("submit_order", order))).json()["result"]["structuredContent"]
        assert answer["accepted"] is False and "product_id" not in answer


async def test_release_addresses(tmp_path):
    async with front_door(tmp_path) as (client, orch):
        assert orch.release_addresses("p1") == {}
        # Without HARNESS_PUBLIC_URL, the address of a verified https call is used. An unverified one is not.
        forged = await client.post("/mcp", content=b"{}", headers={"host": "evil.com", "x-forwarded-proto": "https"})
        assert forged.status_code == 401 and orch.release_addresses("p1") == {}
        await call(client, rpc("describe", {}), **{"host": "abc.trycloudflare.com", "x-forwarded-proto": "https"})
        assert orch.release_addresses("p1")["webhook_url"] == "https://abc.trycloudflare.com/webhooks/p1"
        orch.config.transport = "relay"
        assert orch.release_addresses("p1") == {}


def test_public_url_rules():
    assert normalize_public_url("https://h.example.com:8443/base/") == "https://h.example.com:8443/base"
    for bad in ("http://h.example.com", "https://10.0.0.1", "https://localhost", "https://h.example.com:9000", "", "x"):
        assert normalize_public_url(bad) == ""


def test_release_record_fits_the_live_schema():
    release = contract_release(
        {
            "version": "v1", "product_id": "p1", "repo_url": "file:///tmp/p1", "commit_sha": "a" * 40,
            "image_digest": None, "notes": "n" * 5000, "endpoints": {"health": "http://127.0.0.1/health"},
            "run_id": "not a contract field",
        }
    )
    assert release == {"version": "v1", "product_id": "p1", "commit_sha": "a" * 40, "notes": "n" * 1800}


# --- Product webhooks -------------------------------------------------------------------------------


async def test_webhook_reaches_the_live_version_once(tmp_path):
    async with front_door(tmp_path) as (client, orch):
        product = FakeProduct(orch)
        for message_id in ("wh-1", "wh-1", "wh-2"):
            r = await hook(client, APPROVED, message_id)
            assert r.status_code == 200 and r.json()["status"] == "handled"
        assert len(product.calls) == 1
        req = product.calls[0]
        assert req.kind == "approval.decided"
        assert req.virtual_now == NOW, "date rules use the scenario's clock, not the event's own timestamp"
        assert req.payload == {**APPROVED["data"], "event_id": "approval.decided:ap_1", "approved": True}


async def test_webhook_refusals(tmp_path):
    async with front_door(tmp_path) as (client, orch):
        product = FakeProduct(orch)
        raw = json.dumps(APPROVED).encode()
        assert (await client.post("/webhooks/p1", content=raw)).status_code == 401
        assert (await hook(client, APPROVED, "w1", secret=SECRET)).status_code == 401, "front-door secret"
        assert (await hook(client, APPROVED, "w2", product="other")).status_code == 401
        assert (await client.post("/webhooks/p1", content=b"x" * (1024 * 1024 + 1))).status_code == 413
        assert (await hook(client, {"type": "approval.decided"}, "w3")).status_code == 400
        assert product.calls == []


async def test_webhook_answers_in_time_and_finishes_later(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "EVENT_ANSWER_SECONDS", 0.1)
    monkeypatch.setattr(orchestrator_module, "EVENT_RETRY_DELAYS", (0.01, 0.01))
    async with front_door(tmp_path) as (client, orch):
        product = FakeProduct(orch)
        product.hold, product.failures = asyncio.Event(), 1
        assert (await hook(client, APPROVED, "wh-1")).status_code == 202
        product.hold.set()
        for _ in range(100):
            if product.cache:
                break
            await asyncio.sleep(0.02)
        assert len(product.calls) == 2, "the harness retries an event it has accepted"
        # An event that cannot be processed at all is refused, so that Sim Hours sends it again.
        product.failures = 3
        rejected = {**APPROVED, "data": {**APPROVED["data"], "approval_id": "ap_2", "decision": "rejected"}}
        assert (await hook(client, rejected, "wh-9")).status_code == 503
        assert (await hook(client, rejected, "wh-9")).status_code == 200
        assert product.calls[-1].payload["approved"] is False


def test_event_keys():
    settled = {"type": "refund.settled", "data": {"refund_id": "rf_1", "status": "pending"}}
    later = {"type": "refund.settled", "data": {"refund_id": "rf_1", "status": "settled"}}
    assert event_key("refund.settled", settled) != event_key("refund.settled", later)
    other = {"timestamp": "t1", "data": {"sku": "a", "n": 1}}
    assert event_key("stock.low", other) == event_key("stock.low", {"timestamp": "t1", "data": {"n": 1, "sku": "a"}})
    assert event_key("stock.low", other) != event_key("stock.low", {**other, "timestamp": "t2"})


# --- Relay ------------------------------------------------------------------------------------------


def test_relay_url_and_inbox_parsing():
    full = "https://simhours.example.com/api/mcp/relay"
    assert {normalize_relay_url(u) for u in (full, full + "/", "simhours.example.com")} == {full}
    assert parse_inbox(None) == parse_inbox({}) == parse_inbox({"item": None}) == parse_inbox({"items": []}) == []
    item = {"message_id": "m", "kind": "health"}
    for shape in (item, {"item": item}, {"items": [item]}, [item], {"result": {"message": item}}):
        assert [(i.message_id, i.kind) for i in parse_inbox(shape)] == [("m", "health")]


CALL_LAYOUTS = [
    lambda tool, args: {"tool": tool, "arguments": args},
    lambda tool, args: {"tool": tool, "input": args},
    lambda tool, args: {"payload": {"tool": tool, "args": args}},
    lambda tool, args: {"body": json.dumps({"method": "tools/call", "params": {"name": tool, "arguments": args}})},
]
EVENT_LAYOUTS = [
    lambda event: {"payload": event},
    lambda event: {"body": json.dumps(event), "headers": {"webhook-id": "wh-x"}},
    lambda event: dict(event),
    lambda event: {"type": "webhook", "data": event},
]


@asynccontextmanager
async def relay_harness(tmp_path, relay: MockRelay):
    async with front_door(tmp_path, transport="relay", relay_url=relay.url, relay_key=relay.key) as (client, orch):
        runner = RelayRunner(orch.config, orch)
        orch.event_sender = runner.send_event
        task = asyncio.create_task(runner.run())
        try:
            yield client, orch
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def ask(relay: MockRelay, item: dict, count: int = 1) -> dict:
    relay.put(item)
    return await asyncio.to_thread(relay.wait_reply, item["message_id"], count)


async def test_relay_answers_every_kind(tmp_path):
    relay = MockRelay().start()
    try:
        async with relay_harness(tmp_path, relay) as (_client, orch):
            product = FakeProduct(orch)
            health = await ask(relay, {"message_id": "h", "kind": "health"})
            assert health["output"]["contract_version"] == "1"
            for i, layout in enumerate(CALL_LAYOUTS):
                args = {**DELIVER, "request_id": f"r{i}", "payload": {"ticket_id": "T"}}
                reply = await ask(relay, {"message_id": f"c{i}", "kind": "call", **layout("deliver", args)})
                assert reply["output"]["request_id"] == f"r{i}", reply
                assert product.calls[-1].payload == {"ticket_id": "T"}
            for i, layout in enumerate(EVENT_LAYOUTS):
                event = {**APPROVED, "data": {**APPROVED["data"], "approval_id": f"ap_{i}"}}
                reply = await ask(relay, {"message_id": f"w{i}", "kind": "webhook", **layout(event)})
                assert reply["output"]["status"] == "handled", reply
                assert product.calls[-1].payload["approval_id"] == f"ap_{i}"
            probe = await ask(relay, {"message_id": "p", "kind": "probe"})
            assert probe["output"] == {"ok": False, "product_id": "p1"}  # nothing is deployed in this test
            for bad in ({"kind": "call", "tool": "rm"}, {"kind": "webhook"}, {"kind": "new"}):
                reply = await ask(relay, {"message_id": f"bad-{bad['kind']}", **bad})
                assert "error" in reply and "message_id" in reply["error"]["message"], "the error names the item's keys"
            assert relay.max_waiting <= 4
    finally:
        relay.stop()


async def test_relay_handles_a_reoffered_item_once(tmp_path):
    relay = MockRelay().start()
    try:
        async with relay_harness(tmp_path, relay) as (_client, orch):
            product = FakeProduct(orch)
            item = {"message_id": "m1", "kind": "call", "tool": "deliver", "arguments": DELIVER}
            first = await ask(relay, item)
            assert await ask(relay, item, count=2) == first
            assert len(product.calls) == 1
            # The ack worked but its answer was lost: the item is never offered again, so it must still be handled.
            relay.drop_next_ack_answer = True
            lost = {**item, "message_id": "m2", "arguments": {**DELIVER, "request_id": "r2"}}
            assert (await ask(relay, lost))["output"]["request_id"] == "r2"
    finally:
        relay.stop()


async def test_relay_burst_is_concurrent_and_a_bad_key_stops(tmp_path):
    relay = MockRelay().start()
    try:
        async with relay_harness(tmp_path, relay) as (_client, orch):
            product = FakeProduct(orch)
            product.hold = asyncio.Event()
            for i in range(30):
                args = {**DELIVER, "request_id": f"b{i}"}
                relay.put({"message_id": f"b{i}", "kind": "call", "tool": "deliver", "arguments": args})
            for _ in range(200):
                if len(product.calls) == 30:
                    break
                await asyncio.sleep(0.05)
            assert len(product.calls) == 30, "a slow delivery must not block the ones behind it"
            assert "output" in await ask(relay, {"message_id": "h", "kind": "health"})
            product.hold.set()
            await asyncio.gather(*(asyncio.to_thread(relay.wait_reply, f"b{i}") for i in range(30)))
            orch.config.relay_key = "swrelay.v1.agent.rotated"
            with pytest.raises(RelayAuthError):
                await asyncio.wait_for(RelayRunner(orch.config, orch).run(), timeout=10)
    finally:
        relay.stop()


async def test_product_event_goes_out_over_the_relay(tmp_path):
    relay = MockRelay().start()
    store = StateStore(tmp_path / "s.sqlite")
    world = ProductWorldClient("http://127.0.0.1:1", "t", store)
    try:
        async with relay_harness(tmp_path, relay) as (client, orch):
            FakeProduct(orch)
            await asyncio.sleep(0.3)
            await world._http.aclose()
            world._http = client
            with pytest.raises(RuntimeError, match="no inbound"):
                await world.send_event("order.shipped", {"id": 1}, idempotency_key="k1")
            world.set_inbound("http://testserver/internal/events/p1", orch.loopback_secret)
            for _ in range(2):
                await world.send_event("order.shipped", {"id": 1}, idempotency_key="k1")
            assert relay.sent_events == [{"run_id": "run-1", "type": "order.shipped", "data": {"id": 1}}]
            forged = await client.post("/internal/events/p1", content=b"{}", headers=sign_request(SECRET, b"{}"))
            assert forged.status_code == 401
    finally:
        relay.stop()


async def test_order_to_approved_refund_over_the_relay(tmp_path, monkeypatch):
    """The whole flow with no public address: order, build, deliver, approval webhook twice, one refund."""
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "SIMHOURS_MODEL_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    relay, sim = MockRelay().start(), HaldenWorldSimulator().start()
    try:
        async with relay_harness(tmp_path, relay) as (_client, orch):
            order = {
                "order_id": "ord-1", "run_id": "run-1", "kind": "new_product", "client_name": "Halden Trail",
                "request_text": "Refund desk for our returns policy.", "virtual_now": NOW,
                "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token},
            }
            accepted = await ask(
                relay, {"message_id": "o", "kind": "call", "tool": "submit_order", "arguments": order}
            )
            product_id = accepted["output"]["product_id"]
            for i in range(240):
                status = await ask(
                    relay,
                    {"message_id": f"s{i}", "kind": "call", "tool": "order_status", "arguments": {"order_id": "ord-1"}},
                )
                if status["output"]["state"] in ("live", "failed"):
                    break
                await asyncio.sleep(0.5)
            assert status["output"]["state"] == "live" and status["output"]["release"] == "v1", status
            assert "webhook_url" not in sim.build_complete_calls[0]["release"]
            ticket = {
                "product_id": product_id, "request_id": "t2", "kind": "ticket.created", "virtual_now": NOW,
                "payload": {"ticket_id": "T-E2", "order_id": "ORD-E2", "body": "Unused tent, please refund"},
            }
            served = await ask(relay, {"message_id": "d", "kind": "call", "tool": "deliver", "arguments": ticket})
            assert served["output"]["status"] == "deferred"
            data = {"approval_id": sim.approvals[0]["approval_id"], "amount": 412.0, "decision": "approved", "by": "t"}
            for mid in ("w1", "w2"):
                reply = await ask(
                    relay, {"message_id": mid, "kind": "webhook", "payload": {"type": "approval.decided", "data": data}}
                )
                assert reply["output"]["status"] == "handled"
            assert [r["amount"] for r in sim.refunds_for("ORD-E2")] == [pytest.approx(412.0)]
            probe = await ask(relay, {"message_id": "p", "kind": "probe"})
            assert probe["output"] == {"ok": True, "product_id": product_id, "version": "v1"}
    finally:
        relay.stop()
        sim.stop()


# --- Product runtime --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "amount_schema,blocked",
    [
        ({"type": "integer"}, False),
        ({"type": "number", "description": "Amount in cents"}, False),
        ({"type": "integer", "description": "Whole dollars"}, True),
        ({"type": "number"}, True),
    ],
)
async def test_approval_guard_reads_the_amount_unit(tmp_path, amount_schema, blocked):
    """$172.00 sent as 17200 is under a $250 limit, and 41200 is over it."""
    calls = []
    tool = {"name": "payments_refund", "inputSchema": {"properties": {"amount": amount_schema, "idempotency_key": {}}}}

    def world_server(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        result = {"tools": [tool]} if body["method"] == "tools/list" else {"structuredContent": {"ok": True}}
        if body["method"] == "tools/call":
            calls.append(body["params"]["arguments"]["amount"])
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": result})

    world = ProductWorldClient("http://w", "tok", StateStore(tmp_path / "g.sqlite"), approval_limit_usd=250.0)
    world._http = httpx.AsyncClient(transport=httpx.MockTransport(world_server))
    if blocked:
        with pytest.raises(ApprovalGuardError):
            await world.call_tool("payments_refund", {"amount": 17200}, idempotency_key="a")
    else:
        await world.call_tool("payments_refund", {"amount": 17200}, idempotency_key="a")
    with pytest.raises(ApprovalGuardError):
        await world.call_tool("payments_refund", {"amount": 41200}, idempotency_key="b")
    assert calls == ([] if blocked else [17200])


async def test_product_signs_events_to_the_inbound_url(tmp_path):
    seen, statuses = [], [503, 200]

    def sim_hours(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(statuses.pop(0))

    world = ProductWorldClient("http://w", "t", StateStore(tmp_path / "e.sqlite"))
    world._http = httpx.AsyncClient(transport=httpx.MockTransport(sim_hours))
    world.set_inbound("https://simhours.example.com/hooks/r1", HOOK_SECRET)
    for _ in range(2):
        await world.send_event("order.shipped", {"id": 1}, idempotency_key="k1")
    assert len(seen) == 2 and len({r.headers["webhook-id"] for r in seen}) == 1
    assert verify_simhours_request(secret=HOOK_SECRET, headers=seen[1].headers, raw_body=seen[1].content).ok
    assert json.loads(seen[1].content)["type"] == "order.shipped"


def test_people_are_asked_about_each_topic_they_offer():
    from delivery_harness.discovery import _offered_questions

    # The wording of a person who dodged in a live run
    assert _offered_questions("Ask me about our systems, errors, approvals or retries.") == [
        f"What should the app do about {topic}?" for topic in ("your systems", "errors", "approvals", "retries")
    ]
    assert _offered_questions("I can walk you through any return rule. Ask me about a specific one.") == []
    assert _offered_questions("Refunds above $250 wait for approval.") == []


@pytest.mark.parametrize(
    "answer,refused",
    [
        ({"ok": True, "data": {"status": "ok", "response": {"refund_id": "rf_1"}, "tool": "payments_refund"}}, None),
        ({"ok": True, "data": {"status": "error", "response": {"error": "out_of_stock"}, "tool": "payments_replacement"}}, "out_of_stock"),
        ({"ok": True, "data": {"status": "unavailable", "response": {"error": "service_unavailable", "status": 503}}}, "service_unavailable"),
        ({"ok": False, "data": None, "error": {"code": "phase_closed"}}, "phase_closed"),
    ],
)
def test_a_refused_service_call_never_looks_like_a_success(answer, refused):
    from delivery_harness.product_template.runtime_lib import unwrap_world_result

    value, error = unwrap_world_result(answer)
    if refused:
        assert value is None and refused in error
    else:
        assert value == {"refund_id": "rf_1"} and error is None


@pytest.mark.asyncio
async def test_contract_check_with_a_synthetic_world_builds_nothing(tmp_path):
    """Sim Hours' contract check sends a world that is not real, repeats orders, and delivers before anything is live."""
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.require_https_world = True
    orch = HarnessOrchestrator(cfg)
    try:
        order = {
            "order_id": "o", "run_id": "r", "kind": "new_product", "client_name": "Check", "request_text": "x", "virtual_now": "2026-01-05T08:00:00Z",
            "world": {"mcp_url": "http://synthetic.invalid/mcp", "factory_token": "f", "app_token": "a"},
        }
        first = await orch.call_contract_tool("submit_order", order)
        assert first["accepted"] and first == await orch.call_contract_tool("submit_order", order)
        assert orch._orders["o"].task is None
        delivery = {"product_id": first["product_id"], "request_id": "q", "kind": "check-kind", "virtual_now": "2026-01-05T08:00:00Z", "payload": {}}
        assert (await orch.call_contract_tool("deliver", delivery))["status"] == "rejected"
        assert "" not in (await orch.call_contract_tool("describe", {})).values()
    finally:
        await orch.shutdown()
