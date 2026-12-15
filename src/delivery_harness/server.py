"""Front Door MCP Streamable-HTTP Server implementing Sim Hours Factory contract v1.

Exposes:
- MCP Streamable HTTP on `/mcp` (and `/` rewritten to `/mcp` for compatibility)
  Tools:
    - describe
    - submit_order
    - order_status
    - deliver
- Unauthenticated `GET /health` and `GET /healthz` for container/sandbox liveness probes
- Bearer + X-SimHours-Signature (HMAC-SHA256) authentication middleware on raw request bodies
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from delivery_harness.config import HarnessConfig
from delivery_harness.models import DeliverRequest, SubmitOrderRequest, WorldConfig
from delivery_harness.orchestrator import HarnessOrchestrator
from delivery_harness.security import verify_simhours_request


class SimHoursAuthAndRouteMiddleware:
    """ASGI middleware enforcing Bearer + HMAC-SHA256 on raw request bodies and aliasing `/` -> `/mcp`."""

    def __init__(self, app: ASGIApp, config: HarnessConfig) -> None:
        self.app = app
        self.config = config

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        if method == "GET" and path in ("/health", "/healthz"):
            await self.app(scope, receive, send)
            return

        # Buffer exact raw body for RFC 2104 HMAC verification over "<t>.<raw body>"
        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] == "http.request":
                body_part = message.get("body", b"")
                if body_part:
                    chunks.append(body_part)
                if not message.get("more_body", False):
                    break
            elif message["type"] == "http.disconnect":
                break
        raw_body = b"".join(chunks)

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        auth_res = verify_simhours_request(
            secret=self.config.registration_secret,
            authorization_header=headers.get("authorization"),
            signature_header=headers.get("x-simhours-signature"),
            raw_body=raw_body,
            tolerance_seconds=self.config.signature_tolerance_seconds,
            allow_unsigned_dev=self.config.allow_unsigned_dev,
        )
        if not auth_res.ok:
            resp = JSONResponse({"error": "unauthorized", "detail": auth_res.error}, status_code=401)
            await resp(scope, receive, send)
            return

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

        await self.app(new_scope, replay_receive, send)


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
        return orch.describe().model_dump(mode="json")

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
        req = SubmitOrderRequest(
            order_id=order_id,
            run_id=run_id,
            kind=kind,
            product_id=product_id,
            client_name=client_name,
            request_text=request_text,
            world=WorldConfig.model_validate(world),
            virtual_now=virtual_now,
            model_gateway=model_gateway,
        )
        return orch.submit_order(req).model_dump(mode="json")

    @mcp.tool(name="order_status", description="Check status of a submitted order.")
    async def order_status(order_id: str) -> dict[str, Any]:
        return orch.order_status(order_id).model_dump(mode="json")

    @mcp.tool(name="deliver", description="Deliver a live shift request or event to the product's active version.")
    async def deliver(
        product_id: str,
        request_id: str,
        kind: str,
        virtual_now: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        req = DeliverRequest(
            product_id=product_id,
            request_id=request_id,
            kind=kind,
            virtual_now=virtual_now,
            payload=payload or {},
        )
        res = await orch.deliver(req)
        return res.model_dump(mode="json")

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
            Mount("/", app=mcp_http_app),
        ],
        lifespan=lifespan,
    )

    wrapped = SimHoursAuthAndRouteMiddleware(starlette_app, cfg)
    return wrapped, orch
