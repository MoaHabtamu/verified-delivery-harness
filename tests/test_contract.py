"""Tests for Factory contract v1 MCP Front Door (auth, describe, submit_order idempotency, order_status)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from delivery_harness.config import HarnessConfig
from delivery_harness.security import sign_request
from delivery_harness.server import create_front_door_app


def _mcp_call_body(tool_name: str, arguments: dict | None = None) -> bytes:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments or {}},
        }
    ).encode("utf-8")


@pytest.mark.asyncio
async def test_front_door_auth_and_describe(tmp_path: Path):
    cfg = HarnessConfig.from_env(base_dir=tmp_path)
    cfg.registration_secret = "test-reg-secret"
    app, orch = create_front_door_app(cfg)

    async with app.app.router.lifespan_context(app.app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Health check is unauthenticated
            h = await client.get("/healthz")
            assert h.status_code == 200
            assert h.json()["contract_version"] == "1"

            # Unsigned MCP call rejected with 401
            raw = _mcp_call_body("describe")
            r_unauth = await client.post("/mcp", content=raw, headers={"Content-Type": "application/json"})
            assert r_unauth.status_code == 401

            # Properly signed MCP call succeeds on both /mcp and /
            for path in ("/mcp", "/"):
                headers = {
                    **sign_request(cfg.registration_secret, raw),
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                }
                r = await client.post(path, content=raw, headers=headers)
                assert r.status_code == 200, r.text
                payload = r.json()["result"]
                content = payload.get("structuredContent") or json.loads(payload["content"][0]["text"])
                assert content["contract_version"] == "1"
                assert content["name"] == cfg.name
                assert len(content["harnesses"]) >= 1
                assert len(content["models"]) >= 1
    await orch.shutdown()
