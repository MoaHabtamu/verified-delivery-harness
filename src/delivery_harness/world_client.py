"""Async MCP Streamable-HTTP client for calling Sim Hours World tools.

Supports JSON and SSE responses, MCP protocol header & session recovery on 404,
paginated `tools/list`, `resources/list` + `resources/read`, and retries on transient 429/5xx errors.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx


class WorldToolError(RuntimeError):
    """Raised when a World MCP tool returns an error or HTTP failure."""

    def __init__(self, tool_name: str, message: str, status_code: int | None = None) -> None:
        super().__init__(f"World tool '{tool_name}' failed: {message}")
        self.tool_name = tool_name
        self.status_code = status_code


class WorldMCPClient:
    """Resilient MCP Streamable-HTTP client for Sim Hours World endpoints."""

    def __init__(
        self,
        mcp_url: str,
        token: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 5,
    ) -> None:
        self.mcp_url = mcp_url
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._session_id: str | None = None
        self._initialized: bool = False
        self._lock = asyncio.Lock()

    def _headers(self) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Mcp-Protocol-Version": "2025-03-26",
        }
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    @staticmethod
    def _is_transient(msg: str) -> bool:
        low = msg.lower()
        return any(
            k in low
            for k in ("503", "502", "504", "429", "unavailable", "rate limit", "timeout", "temporarily")
        )

    @staticmethod
    def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
        ctype = resp.headers.get("content-type", "").lower()
        if "text/event-stream" in ctype:
            last_obj: dict[str, Any] | None = None
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                            last_obj = parsed
                    except json.JSONDecodeError:
                        continue
            if last_obj is None:
                raise RuntimeError(f"Empty SSE response from MCP server: {resp.text[:200]}")
            return last_obj
        if not resp.text.strip():
            return {}
        return resp.json()

    async def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        is_notification: bool = False,
        retries: int | None = None,
        timeout_override: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not is_notification:
            payload["id"] = str(uuid.uuid4())
        if params is not None:
            payload["params"] = params

        attempts = (self.max_retries if retries is None else retries) + 1
        last_exc: Exception | None = None
        req_timeout = timeout_override if timeout_override is not None else self.timeout_seconds

        async with httpx.AsyncClient(timeout=req_timeout) as client:
            for attempt in range(attempts):
                try:
                    resp = await client.post(
                        self.mcp_url,
                        json=payload,
                        headers=self._headers(),
                    )
                    sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
                    if sid:
                        self._session_id = sid

                    if resp.status_code == 404 and self._session_id and method != "initialize" and not is_notification:
                        self._session_id = None
                        self._initialized = False
                        await self.ensure_initialized()
                        continue

                    if resp.status_code in (500, 502, 503, 504, 429):
                        last_exc = WorldToolError(
                            method,
                            f"HTTP {resp.status_code}: {resp.text[:200]}",
                            status_code=resp.status_code,
                        )
                        if attempt < attempts - 1:
                            await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                            continue
                        raise last_exc

                    if resp.status_code >= 400:
                        raise WorldToolError(
                            method,
                            f"HTTP {resp.status_code}: {resp.text[:300]}",
                            status_code=resp.status_code,
                        )

                    if is_notification:
                        return {}

                    body = self._parse_mcp_response(resp)
                    if "error" in body and body["error"]:
                        err = body["error"]
                        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                        code = err.get("code") if isinstance(err, dict) else None
                        if self._is_transient(msg) and attempt < attempts - 1:
                            await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                            continue
                        raise WorldToolError(method, f"JSON-RPC error ({code}): {msg}")

                    return body.get("result", {})
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < attempts - 1:
                        await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                        continue
                    raise WorldToolError(method, str(exc)) from exc

        raise WorldToolError(method, str(last_exc or "Unknown RPC failure"))

    async def ensure_initialized(self) -> None:
        if self._initialized:
            return
        async with self._lock:
            if self._initialized:
                return
            try:
                await self._rpc(
                    "initialize",
                    {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "verified-delivery-harness", "version": "0.2.0"},
                    },
                    retries=2,
                )
                try:
                    await self._rpc("notifications/initialized", is_notification=True, retries=0)
                except Exception:
                    pass
                self._initialized = True
            except WorldToolError as exc:
                if "method not found" in str(exc).lower() or "-32601" in str(exc):
                    self._initialized = True
                else:
                    raise

    async def list_tools(self) -> list[dict[str, Any]]:
        """Paginate through all tools/list pages."""
        await self.ensure_initialized()
        all_tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(20):
            params = {"cursor": cursor} if cursor else {}
            result = await self._rpc("tools/list", params)
            all_tools.extend(result.get("tools", []))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return all_tools

    async def list_resources(self) -> list[dict[str, Any]]:
        await self.ensure_initialized()
        try:
            res = await self._rpc("resources/list", {}, retries=0)
            return list(res.get("resources", []))
        except Exception:
            return []

    async def read_resource(self, uri: str) -> str:
        await self.ensure_initialized()
        try:
            res = await self._rpc("resources/read", {"uri": uri}, retries=1)
            contents = res.get("contents") or []
            return "\n".join(str(c.get("text", "")) for c in contents if isinstance(c, dict))
        except Exception:
            return ""

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        retries: int | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        await self.ensure_initialized()
        attempts = (self.max_retries if retries is None else retries) + 1
        for attempt in range(attempts):
            result = await self._rpc(
                "tools/call",
                {"name": name, "arguments": arguments or {}},
                retries=retries,
                timeout_override=timeout_override,
            )
            if result.get("isError"):
                text = self._extract_text(result)
                if self._is_transient(text) and attempt < attempts - 1:
                    await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                    continue
                raise WorldToolError(name, text)
            if "structuredContent" in result and result["structuredContent"] is not None:
                return result["structuredContent"]
            text = self._extract_text(result)
            if not text:
                return result
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        raise WorldToolError(name, "Exceeded retry attempts")

    @staticmethod
    def _extract_text(result: dict[str, Any]) -> str:
        content = result.get("content")
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
            return "\n".join(parts)
        return str(result)

    async def view(self) -> Any:
        return await self.call_tool("view", {})

    async def ask_person(self, persona_id: str, question: str) -> Any:
        return await self.call_tool(
            "ask_person",
            {"persona_id": persona_id, "question": question[:500]},
        )

    async def mark_build_complete(self, order_id: str, release: dict[str, Any]) -> Any:
        return await self.call_tool(
            "mark_build_complete",
            {"order_id": order_id, "release": release},
        )

    async def report_change_live(
        self,
        order_id: str,
        version: str,
        commit_sha: str,
        *,
        timeout_s: float = 8.0,
    ) -> Any:
        # Bounded timeout + single retry so cutover notification never stalls live traffic past delivery deadline
        return await self.call_tool(
            "report_change_live",
            {"order_id": order_id, "version": version, "commit_sha": commit_sha},
            retries=1,
            timeout_override=timeout_s,
        )

    async def practice_reset(self) -> Any:
        return await self.call_tool("practice_reset", {})
