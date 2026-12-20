"""Relay transport for Factory contract v1: the harness connects out to Sim Hours, so it needs no public address.

Loop: `endpoint_inbox_next` -> `endpoint_inbox_ack` -> handle by kind (call, health, webhook, probe) ->
`endpoint_reply`. Nothing is signed over the relay; the relay key authenticates the connection.

A real call item is flat: `message_id`, `run_id`, `kind`, `deadline_ms`, `tool`, `args`. A webhook item has `type`,
`webhook_id` and `body` (the signed envelope). Other layouts are accepted too, because no document lists the
fields. Handling starts before the acknowledgement returns, because a health check has 5 s in all.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from delivery_harness.config import HarnessConfig
from delivery_harness.models import utc_now_iso
from delivery_harness.orchestrator import ARRIVED
from delivery_harness.world_client import WorldMCPClient, WorldToolError

if TYPE_CHECKING:
    from delivery_harness.orchestrator import HarnessOrchestrator

log = logging.getLogger("delivery_harness.relay")

RELAY_PATH = "/api/mcp/relay"
MAX_OUTPUT_BYTES = 64 * 1024
MAX_WAIT_S = 25
SHORT_TIMEOUT_S = 4.0
MAX_POLLERS = 4
MAX_CONCURRENT_ITEMS = 64
REMEMBERED_ITEMS = 5000
CONTRACT_TOOLS = ("describe", "submit_order", "order_status", "deliver")


SECRET_FIELD = re.compile(r"secret|token(?!s)|key|auth|password|credential", re.IGNORECASE)


def redact(obj: Any) -> Any:
    """A copy of `obj` that is safe to log: an order carries tokens and signing secrets."""
    if isinstance(obj, dict):
        return {
            k: "[redacted]" if v and k.lower() != "idempotency_key" and SECRET_FIELD.search(k) else redact(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str) and obj.lstrip()[:1] in ("{", "[") and SECRET_FIELD.search(obj):
        try:
            return json.dumps(redact(json.loads(obj)))
        except json.JSONDecodeError:
            return "[redacted]"
    return obj


class RelayAuthError(RuntimeError):
    """The relay refused the key; retrying cannot help."""


def normalize_relay_url(url: str) -> str:
    """Accept the full relay address or just the Sim Hours host."""
    base = url.strip().rstrip("/")
    if not base:
        raise ValueError("SIMHOURS_RELAY_URL is not set")
    if "://" not in base:
        base = f"https://{base}"
    return base if base.endswith(RELAY_PATH) else base + RELAY_PATH


def _as_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None


@dataclass
class RelayItem:
    message_id: str
    kind: str
    raw: dict[str, Any] = field(repr=False)

    def layers(self) -> list[dict[str, Any]]:
        """The item's envelope, then any object nested in it that could carry the content."""
        found = [self.raw]
        for layer in found:
            for key in ("payload", "body", "call", "request", "message", "event", "webhook", "params", "data", "input"):
                nested = _as_dict(layer.get(key))
                if nested is not None and len(found) < 12:
                    found.append(nested)
        return found

    def tool_call(self) -> tuple[str, dict[str, Any]] | None:
        for layer in self.layers():
            for key in ("tool", "tool_name", "name", "method"):
                if layer.get(key) in CONTRACT_TOOLS:
                    for arg_key in ("arguments", "args", "input", "params", "payload", "body"):
                        args = _as_dict(layer.get(arg_key))
                        if args is not None:
                            return str(layer[key]), args
                    return str(layer[key]), {}
        return None

    def event(self) -> dict[str, Any] | None:
        for layer in self.layers():
            if isinstance(layer.get("type"), str) and layer["type"] != "webhook" and _as_dict(layer.get("data")) is not None:
                return {**layer, "data": _as_dict(layer["data"])}
        return None

    def first(self, *keys: str) -> str:
        for layer in [*self.layers(), *(h for h in (_as_dict(self.raw.get("headers")),) if h)]:
            for key in keys:
                if isinstance(layer.get(key), str) and layer[key]:
                    return layer[key]
        return ""


def parse_inbox(result: Any) -> list[RelayItem]:
    """Read an `endpoint_inbox_next` answer: no item, one item, or a list of items."""
    if isinstance(result, list):
        return [item for entry in result for item in parse_inbox(entry)]
    data = _as_dict(result)
    if data is None:
        return []
    message_id = data.get("message_id")
    if message_id:
        return [RelayItem(message_id=str(message_id), kind=str(data.get("kind") or "").lower(), raw=data)]
    for key in ("item", "items", "message", "messages", "next", "result"):
        if isinstance(data.get(key), (dict, list)):
            return parse_inbox(data[key])
    return []


REPLY_MARGIN_S = 3.0  # time kept for the reply to reach Sim Hours


def _budget_s(item: "RelayItem") -> float | None:
    """Seconds left before the item's own deadline (`deadline_ms`, wall clock), less the reply margin."""
    raw = item.raw.get("deadline_ms")
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return None
    left = raw / 1000.0 - time.time() - REPLY_MARGIN_S
    if -30.0 <= left < 1.0:
        return 1.0  # nearly or just past: answer at once rather than take the usual 50 s
    # Far past, or implausibly far ahead, means the clocks disagree: keep the usual limits then.
    return left if 1.0 <= left <= 600.0 else None


class RelayRunner:
    """Polls the relay inbox and answers each item through the same orchestrator the HTTPS front door uses."""

    def __init__(
        self,
        config: HarnessConfig,
        orchestrator: "HarnessOrchestrator",
        client: WorldMCPClient | None = None,
    ) -> None:
        if client is None and not config.relay_key:
            raise ValueError("SIMHOURS_RELAY_KEY is not set")
        self.config = config
        self.orch = orchestrator
        # The HTTP timeout must outlast the longest long poll.
        self.client = client or WorldMCPClient(
            normalize_relay_url(config.relay_url), config.relay_key, timeout_seconds=MAX_WAIT_S + 15.0, keep_alive=True
        )
        self._schemas: dict[str, dict[str, Any]] = {}
        self._items: OrderedDict[str, asyncio.Task[dict[str, Any]]] = OrderedDict()
        self._replies: set[asyncio.Task[None]] = set()
        self.traffic_log = config.ledger_dir / "relay_traffic.jsonl"
        self._connected = False
        self._seen_kinds: set[str] = set()
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_ITEMS)

    def _record(self, direction: str, body: Any) -> None:
        try:
            with self.traffic_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": utc_now_iso(), "dir": direction, "body": redact(body)}, default=str) + "\n")
        except OSError as exc:
            log.warning("relay traffic log failed: %s", exc)

    async def run(self) -> None:
        """Poll until cancelled. Raises `RelayAuthError` if the relay refuses the key."""
        await self._load_schemas()
        log.info("connected to the relay; tools: %s", ", ".join(sorted(self._schemas)) or "unknown")
        pollers = [
            asyncio.create_task(self._poll(), name=f"relay-poller-{i}")
            for i in range(max(1, min(MAX_POLLERS, self.config.relay_pollers)))
        ]
        try:
            await asyncio.gather(*pollers)
        finally:
            tasks = [*pollers, *self._items.values(), *self._replies]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _load_schemas(self) -> None:
        try:
            for tool in await self.client.list_tools():
                schema = tool.get("inputSchema") or tool.get("input_schema")
                if isinstance(schema, dict):
                    self._schemas[str(tool.get("name"))] = schema
        except WorldToolError as exc:
            self._raise_if_refused(exc)
            log.warning("relay tools/list failed, continuing without schemas: %s", exc)

    def _raise_if_refused(self, exc: WorldToolError) -> None:
        # A key that has worked may be refused for a moment; stopping then would take the live app down.
        if exc.status_code in (401, 403) and not self._connected:
            raise RelayAuthError(f"relay refused SIMHOURS_RELAY_KEY (HTTP {exc.status_code})") from exc

    def _fit(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Keep the arguments the tool declares; strict schemas refuse unknown ones."""
        props = self._schemas.get(tool, {}).get("properties")
        return {k: v for k, v in args.items() if k in props} if isinstance(props, dict) and props else args

    async def _poll(self) -> None:
        failures = 0
        while True:
            # Hold a slot while polling, so a full harness stops claiming work it cannot start.
            async with self._slots:
                started = time.monotonic()
                try:
                    items = parse_inbox(
                        await self.client.call_tool("endpoint_inbox_next", {"wait_s": MAX_WAIT_S}, retries=0)
                    )
                    failures = 0
                    self._connected = True
                except Exception as exc:  # a poller must survive anything but a refused key
                    if isinstance(exc, WorldToolError):
                        self._raise_if_refused(exc)
                    failures += 1
                    log.warning("relay poll failed (%d in a row): %s", failures, exc)
                    items = []
                for item in items:
                    await self._claim(item)
            if failures:
                await asyncio.sleep(min(0.5 * 2 ** min(failures, 5), 10.0))
            elif not items and time.monotonic() - started < 0.2:
                await asyncio.sleep(0.5)  # the relay answered "nothing" without waiting

    async def _claim(self, item: RelayItem) -> None:
        self._record("item", item.raw)
        work = self._items.get(item.message_id)
        if work is not None and work.done() and not work.cancelled() and "error" in (work.result() or {}):
            work = None  # offered again after a failure: try again (deliveries and events are idempotent below)
        if work is None:
            if item.kind not in self._seen_kinds:
                self._seen_kinds.add(item.kind)
                # Names only, never values: an order carries tokens.
                log.info("first %r item; keys: %s", item.kind, [sorted(layer) for layer in item.layers()])
            ARRIVED.set(time.monotonic())  # the task below keeps its own copy
            work = asyncio.create_task(self._handle(item), name=f"relay-{item.kind}-{item.message_id}")
            self._items[item.message_id] = work
            while len(self._items) > REMEMBERED_ITEMS and next(iter(self._items.values())).done():
                self._items.popitem(last=False)
        ack = asyncio.create_task(self._ack(item.message_id))
        reply = asyncio.create_task(self._reply(item, work, ack))
        self._replies.add(reply)
        reply.add_done_callback(self._replies.discard)
        await ack

    async def _ack(self, message_id: str) -> None:
        for attempt in range(2):
            try:
                await self.client.call_tool(
                    "endpoint_inbox_ack", {"message_id": message_id}, retries=0, timeout_override=SHORT_TIMEOUT_S
                )
                return
            except Exception as exc:  # an item not acknowledged is offered again and answered from memory
                log.warning("relay ack of %s failed: %s", message_id, exc)
                if attempt == 0:
                    await asyncio.sleep(0.5)

    async def _handle(self, item: RelayItem) -> dict[str, Any]:
        async with self._slots:
            try:
                output = await self._dispatch(item)
                if len(json.dumps(output).encode("utf-8")) <= MAX_OUTPUT_BYTES:
                    return {"output": output}
                return {"error": {"code": "output_too_large", "message": "output is larger than 64 KiB"}}
            except Exception as exc:
                # A validation message quotes what was sent, tokens included: say where it failed, not what was there.
                detail = (
                    "invalid fields: " + ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())
                    if isinstance(exc, ValidationError)
                    else str(exc)
                )
                log.warning("relay %s %s failed: %s: %s", item.kind, item.message_id, type(exc).__name__, detail)
                return {"error": {"code": "harness_error", "message": f"{type(exc).__name__}: {detail}"[:500]}}

    async def _reply(self, item: RelayItem, work: asyncio.Task[dict[str, Any]], ack: asyncio.Task[None]) -> None:
        result = await work
        await ack  # a reply counts only after its acknowledgement
        self._record("reply", {"message_id": item.message_id, **result})
        for attempt in range(5):
            try:
                out = await self.client.call_tool(
                    "endpoint_reply",
                    {"message_id": item.message_id, **result},
                    retries=0,
                    timeout_override=SHORT_TIMEOUT_S,
                )
                if isinstance(out, dict) and out.get("status") in ("expired", "unknown"):
                    log.error("relay reply to %s %s did not count: %s", item.kind, item.message_id, out["status"])
                    self._record("not_counted", {"message_id": item.message_id, "status": out["status"]})
                return
            except Exception as exc:
                log.warning("relay reply to %s failed: %s", item.message_id, exc)
                await asyncio.sleep(0.5 * 2**attempt)

    async def _dispatch(self, item: RelayItem) -> dict[str, Any]:
        if item.kind == "health":
            return await self.orch.call_contract_tool("describe", {})
        if item.kind == "call":
            call = item.tool_call()
            if call is None:
                raise ValueError(f"no contract tool in call item (keys: {sorted(item.raw)})")
            return await self.orch.call_contract_tool(*call, budget_s=_budget_s(item))
        if item.kind == "webhook":
            event = item.event()
            if event is None:
                raise ValueError(f"no type and data in webhook item (keys: {sorted(item.raw)})")
            status, body = await self.orch.receive_event(
                product_id=item.first("product_id") or self.orch.product_for_run(item.first("run_id")),
                webhook_id=item.first("webhook_id", "webhook-id") or item.message_id,
                event=event,
            )
            if status >= 400:
                # An error reply lets Sim Hours retry the webhook; a success would drop it.
                raise RuntimeError(f"webhook not processed ({status}): {body.get('error') or 'error'}")
            return body
        if item.kind == "probe":
            _, body = self.orch.product_health(item.first("product_id") or self.orch.product_for_run(item.first("run_id")))
            return body
        raise ValueError(f"unknown item kind {item.kind!r} (keys: {sorted(item.raw)})")

    async def send_event(self, *, run_id: str, event_id: str, event_type: str, data: dict[str, Any]) -> Any:
        """Send a product's event to Sim Hours with `run_webhook_send`."""
        args = {"type": event_type, "data": data, "run_id": run_id, "webhook_id": event_id}
        if "run_webhook_send" in self._schemas:
            args = self._fit(
                "run_webhook_send",
                {**args, "run_id": run_id, "webhook_id": event_id, "message_id": event_id, "idempotency_key": event_id},
            )
        return await self.client.call_tool("run_webhook_send", args, retries=3)
