"""Front Door MCP Streamable-HTTP Server implementing Sim Hours Factory contract v1.

Exposes:
- MCP Streamable HTTP on `/mcp` (and `/` rewritten to `/mcp` for compatibility)
  Tools:
    - describe
    - submit_order
    - order_status
    - deliver
- `POST /webhooks/{product_id}`: Sim Hours' signed events for a product (`release.webhook_url`)
- `POST /internal/events/{product_id}`: loopback hop for a product's own events over the relay
- Unauthenticated `GET /health`, `/healthz` and `/health/{product_id}` for liveness probes
- Standard Webhooks authentication middleware on raw request bodies, answering a repeated message once
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import OrderedDict
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from delivery_harness.config import HarnessConfig, normalize_public_url
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.security import verify_simhours_request


MAX_FRONT_DOOR_BODY = 4 * 1024 * 1024
MAX_WEBHOOK_BODY = 1024 * 1024
REMEMBERED_MESSAGES = 2000


class BodyTooLarge(Exception):
    pass


async def _read_body(receive: Receive, limit: int) -> bytes:
    """Buffer the exact raw body (the signature covers these bytes), refusing more than `limit`."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise BodyTooLarge
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def public_base_url(headers: Mapping[str, str]) -> str:
    """The public https address a verified call came in on, or "" when it was not a public https one."""
    proto = headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip()
    return normalize_public_url(f"https://{host}") if proto == "https" else ""


class SimHoursAuthAndRouteMiddleware:
    """Verifies Standard Webhooks signatures on the MCP front door and replays repeated messages.

    `/health*` is open, and `/webhooks/*` and `/internal/events/*` verify their own signing secrets.
    """

    def __init__(self, app: ASGIApp, config: HarnessConfig, orchestrator: HarnessOrchestrator) -> None:
        self.app = app
        self.config = config
        self.orchestrator = orchestrator
        # (webhook-id, body hash) -> the sent ASGI messages, or None if the answer must not be replayed.
        self._answers: OrderedDict[tuple[str, str], asyncio.Future[list[Message] | None]] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        if (method == "GET" and (path == "/healthz" or path == "/health" or path.startswith("/health/"))) or (
            method == "POST" and path.startswith(("/webhooks/", "/internal/events/"))
        ):
            await self.app(scope, receive, send)
            return

        try:
            raw_body = await _read_body(receive, MAX_FRONT_DOOR_BODY)
        except BodyTooLarge:
            await JSONResponse({"error": "payload_too_large"}, status_code=413)(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        auth_res = verify_simhours_request(
            secret=self.config.registration_secret,
            headers=headers,
            raw_body=raw_body,
            tolerance_seconds=self.config.signature_tolerance_seconds,
            allow_unsigned_dev=self.config.allow_unsigned_dev,
        )
        if not auth_res.ok:
            resp = JSONResponse({"error": "unauthorized", "detail": auth_res.error}, status_code=401)
            await resp(scope, receive, send)
            return
        observed = public_base_url(headers)
        if observed:
            self.orchestrator.observed_public_url = observed

        new_scope = dict(scope)
        if path in ("", "/", "/mcp/"):
            new_scope["path"] = "/mcp"
            new_scope["raw_path"] = b"/mcp"

        sent_body = False

        async def replay_receive() -> Message:
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            return await receive()

        if method == "POST" and auth_res.message_id:
            key = (auth_res.message_id, hashlib.sha256(raw_body).hexdigest())
            await self._answer_once(key, new_scope, replay_receive, send)
        else:
            await self.app(new_scope, replay_receive, send)

    async def _answer_once(
        self, key: tuple[str, str], scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Run a message once; a repeat of the same signed message gets the first answer."""
        while (earlier := self._answers.get(key)) is not None:
            messages = await asyncio.shield(earlier)
            if messages is not None:
                for message in messages:
                    await send(message)
                return
            # The first attempt failed, so this repeat is a real retry.
            if self._answers.get(key) is earlier:
                self._answers.pop(key)

        answer: asyncio.Future[list[Message] | None] = asyncio.get_running_loop().create_future()
        self._answers[key] = answer
        sent: list[Message] = []

        async def capture(message: Message) -> None:
            sent.append(message)
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            answer.set_result(sent if _is_final_answer(sent) else None)
            while len(self._answers) > REMEMBERED_MESSAGES and next(iter(self._answers.values())).done():
                self._answers.popitem(last=False)


def _is_final_answer(messages: list[Message]) -> bool:
    """True for a complete success. Errors are not replayed, so that a retry can succeed."""
    if not messages or not 200 <= messages[0].get("status", 500) < 300 or messages[-1].get("more_body", False):
        return False
    body = b"".join(m.get("body", b"") for m in messages[1:])
    if not body:
        return True
    try:
        parsed = json.loads(body)
    except ValueError:
        return False
    if not isinstance(parsed, dict) or parsed.get("error"):
        return False
    result = parsed.get("result")
    return not (isinstance(result, dict) and result.get("isError"))


def create_front_door_app(
    config: HarnessConfig | None = None,
    orchestrator: HarnessOrchestrator | None = None,
) -> tuple[ASGIApp, HarnessOrchestrator]:
    """Create the Factory contract v1 MCP Streamable-HTTP ASGI app and orchestrator."""
    cfg = config or HarnessConfig.from_env()
    orch = orchestrator or HarnessOrchestrator(cfg)

    mcp = MCPServer(
        name=cfg.name,
        version=cfg.version,
        instructions="Verified Delivery Harness implementing Sim Hours Factory contract v1.",
    )

    @mcp.tool(name="describe", description="Describe this delivery harness (Factory contract v1).")
    async def describe() -> dict[str, Any]:
        return await orch.call_contract_tool("describe", {})

    @mcp.tool(
        name="submit_order",
        description="Submit a new_product or change order to the delivery harness.",
    )
    async def submit_order(
        order_id: str,
        run_id: str,
        kind: Literal["new_product", "change"],
        client_name: str,
        request_text: str,
        world: dict[str, Any],
        virtual_now: str,
        product_id: str | None = None,
        model_gateway: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await orch.call_contract_tool(
            "submit_order",
            {
                "order_id": order_id,
                "run_id": run_id,
                "kind": kind,
                "product_id": product_id,
                "client_name": client_name,
                "request_text": request_text,
                "world": world,
                "virtual_now": virtual_now,
                "model_gateway": model_gateway,
            },
        )

    @mcp.tool(name="order_status", description="Check status of a submitted order.")
    async def order_status(order_id: str) -> dict[str, Any]:
        return await orch.call_contract_tool("order_status", {"order_id": order_id})

    @mcp.tool(name="deliver", description="Deliver a live shift request or event to the product's active version.")
    async def deliver(
        product_id: str,
        request_id: str,
        kind: str,
        virtual_now: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await orch.call_contract_tool(
            "deliver",
            {
                "product_id": product_id,
                "request_id": request_id,
                "kind": kind,
                "virtual_now": virtual_now,
                "payload": payload or {},
            },
        )

    mcp_http_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def health(_request: Any) -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "name": cfg.name,
                "version": cfg.version,
                "contract_version": "1",
            }
        )

    async def product_health(request: Request) -> JSONResponse:
        status, body = orch.product_health(request.path_params["product_id"])
        return JSONResponse(body, status_code=status)

    async def _signed_event(request: Request, secrets: list[str]) -> tuple[str, dict[str, Any]] | JSONResponse:
        """Verify a Standard Webhooks request against any of `secrets` and parse its event."""
        try:
            raw_body = await _read_body(request.receive, MAX_WEBHOOK_BODY)
        except BodyTooLarge:
            return JSONResponse({"error": "payload_too_large"}, status_code=413)
        for secret in secrets:
            verdict = verify_simhours_request(
                secret=secret,
                headers=request.headers,
                raw_body=raw_body,
                tolerance_seconds=cfg.signature_tolerance_seconds,
            )
            if verdict.ok:
                break
        else:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            event = json.loads(raw_body)
        except ValueError:
            event = None
        if not isinstance(event, dict):
            return JSONResponse({"error": "invalid_event", "detail": "body must be a JSON object"}, status_code=400)
        return verdict.message_id, event

    async def product_webhook(request: Request) -> JSONResponse:
        product_id = request.path_params["product_id"]
        verified = await _signed_event(request, orch.webhook_secrets(product_id))
        if isinstance(verified, JSONResponse):
            return verified
        webhook_id, event = verified
        try:
            status, body = await orch.receive_event(product_id=product_id, webhook_id=webhook_id, event=event)
        except ValueError as exc:
            return JSONResponse({"error": "invalid_event", "detail": str(exc)}, status_code=400)
        return JSONResponse(body, status_code=status)

    async def product_outbound_event(request: Request) -> JSONResponse:
        product_id = request.path_params["product_id"]
        verified = await _signed_event(request, [orch.loopback_secret])
        if isinstance(verified, JSONResponse):
            return verified
        event_id, event = verified
        try:
            await orch.send_product_event(product_id=product_id, event_id=event_id, event=event)
        except Exception as exc:
            return JSONResponse({"error": "event_not_sent", "detail": str(exc)[:300]}, status_code=502)
        return JSONResponse({"ok": True})

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with mcp.session_manager.run():
            try:
                yield
            finally:
                await orch.shutdown()

    starlette_app = Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/healthz", health, methods=["GET"]),
            Route("/health/{product_id}", product_health, methods=["GET"]),
            Route("/webhooks/{product_id}", product_webhook, methods=["POST"]),
            Route("/internal/events/{product_id}", product_outbound_event, methods=["POST"]),
            Mount("/", app=mcp_http_app),
        ],
        lifespan=lifespan,
    )

    wrapped = SimHoursAuthAndRouteMiddleware(starlette_app, cfg, orch)
    return wrapped, orch
