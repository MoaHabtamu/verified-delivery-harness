"""Async MCP Streamable-HTTP client for calling Sim Hours World tools.

Supports JSON and SSE responses, MCP protocol header & session recovery on 404,
paginated `tools/list`, `resources/list` + `resources/read`, and retries on transient 429/5xx errors.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import uuid
from typing import Any

import httpx

from delivery_harness.product_template.runtime_lib import EMPTY_ERROR, ProductWorldClient, service_error, trace_world_call, unwrap_world_result


class WorldToolError(RuntimeError):
    """Raised when a World MCP tool returns an error or HTTP failure."""

    def __init__(self, tool_name: str, message: str, status_code: int | None = None, transient: bool = False) -> None:
        super().__init__(f"World tool '{tool_name}' failed: {message}")
        self.tool_name = tool_name
        self.status_code = status_code
        self.transient = transient  # the service failed, not the request: the same call may work later


_HTTPS_URL = re.compile(r"^https://\S{1,492}$")


def contract_release(release: dict[str, Any]) -> dict[str, Any]:
    """Reduce `release` to what `mark_build_complete` accepts.

    The tool refuses unknown keys and malformed values, so an optional field that does not fit
    (a `file://` repo_url, for example) is left out instead of failing the whole release.
    """
    out: dict[str, Any] = {"version": str(release["version"])[:64]}
    if release.get("product_id"):
        out["product_id"] = str(release["product_id"])[:100]
    for key in ("repo_url", "webhook_url"):
        if _HTTPS_URL.match(str(release.get(key) or "")):
            out[key] = str(release[key])
    if re.fullmatch(r"[0-9a-f]{7,64}", str(release.get("commit_sha") or "")):
        out["commit_sha"] = str(release["commit_sha"])
    if re.fullmatch(r"sha256:[0-9a-f]{64}", str(release.get("image_digest") or "")):
        out["image_digest"] = str(release["image_digest"])
    endpoints = contract_endpoints(release.get("endpoints"))
    if endpoints:
        out["endpoints"] = endpoints
    if release.get("notes"):
        out["notes"] = str(release["notes"])[:1800]
    return out


def contract_endpoints(endpoints: dict[str, str] | None) -> dict[str, str]:
    """Keep only named https addresses, as the release record requires."""
    return {
        name: url
        for name, url in list((endpoints or {}).items())[:16]
        if re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name) and _HTTPS_URL.match(url)
    }


# An order cannot go on without its tool list, its first view and its release report: these are tried for about a minute.
ESSENTIAL_RETRIES = 16
CONNECT_S = 2.0  # some connections to Sim Hours never open (one in ten, measured 19 Dec), while the next one does at once


class WorldMCPClient:
    """Resilient MCP Streamable-HTTP client for Sim Hours World endpoints."""

    def __init__(
        self,
        mcp_url: str,
        token: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 5,
        keep_alive: bool = False,
        trace_path: Any = None,
    ) -> None:
        self.trace_path = trace_path
        self.mcp_url = mcp_url
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._session_id: str | None = None
        self._initialized: bool = False
        self._lock = asyncio.Lock()
        # One open connection pool saves a TLS handshake per call; the relay needs it for its short deadlines.
        self._http = httpx.AsyncClient(limits=httpx.Limits(keepalive_expiry=60.0)) if keep_alive else None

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
        return ProductWorldClient._is_transient_message(msg) or any(k in low for k in ("unavailable", "rate limit", "timeout", "temporarily"))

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

    async def _post(self, client: httpx.AsyncClient, payload: dict[str, Any], timeout_s: float) -> httpx.Response:
        """Post once. A connection that never opened sent nothing, so it is safe to open another, even for a call that is never retried."""
        timeout = httpx.Timeout(timeout_s, connect=min(CONNECT_S, timeout_s))
        for _ in range(3):
            try:
                return await client.post(self.mcp_url, json=payload, headers=self._headers(), timeout=timeout)
            except httpx.ConnectTimeout:
                continue
        return await client.post(self.mcp_url, json=payload, headers=self._headers(), timeout=timeout)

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

        async with contextlib.nullcontext(self._http) if self._http else httpx.AsyncClient() as client:
            for attempt in range(attempts):
                try:
                    used = self._session_id
                    resp = await self._post(client, payload, req_timeout)
                    if resp.status_code == 404 and used and method != "initialize" and not is_notification:
                        # The session ended, so nothing ran: open a new one and send again, even a call that is never
                        # retried. Of several calls that find this at once, only the first drops the old session.
                        if self._session_id == used:
                            self._session_id = None
                            self._initialized = False
                        await self.ensure_initialized()
                        resp = await self._post(client, payload, req_timeout)
                    if sid := resp.headers.get("mcp-session-id"):
                        self._session_id = sid

                    if resp.status_code in (500, 502, 503, 504, 429):
                        last_exc = WorldToolError(
                            method,
                            f"HTTP {resp.status_code}: {resp.text[:200]}",
                            status_code=resp.status_code,
                            transient=True,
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
                        if service_error(err) == EMPTY_ERROR:
                            msg = EMPTY_ERROR
                        else:
                            msg = (err.get("message") or str(err)) if isinstance(err, dict) else str(err)
                        code = err.get("code") if isinstance(err, dict) else None
                        if self._is_transient(msg) and attempt < attempts - 1:
                            await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                            continue
                        raise WorldToolError(method, f"JSON-RPC error ({code}): {msg}", transient=self._is_transient(msg))

                    return body.get("result", {})
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < attempts - 1:
                        await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                        continue
                    raise WorldToolError(method, str(exc) or type(exc).__name__, transient=True) from exc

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
                    retries=5,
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
            result = await self._rpc("tools/list", params, retries=ESSENTIAL_RETRIES)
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
            trace_world_call(self.trace_path, name, arguments or {}, result)
            if result.get("isError"):
                text = service_error(self._extract_text(result))
                if self._is_transient(text) and attempt < attempts - 1:
                    await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                    continue
                raise WorldToolError(name, text, transient=self._is_transient(text))
            if "structuredContent" in result and result["structuredContent"] is not None:
                parsed = result["structuredContent"]
            else:
                text = self._extract_text(result)
                if not text:
                    return result
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    return text
            value, refused = unwrap_world_result(parsed)
            if refused is not None:
                if self._is_transient(refused) and attempt < attempts - 1:
                    await asyncio.sleep(min(0.4 * (2**attempt), 4.0))
                    continue
                raise WorldToolError(name, refused, transient=self._is_transient(refused))
            return value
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
        return await self.call_tool("view", {}, retries=ESSENTIAL_RETRIES)

    async def ask_person(self, persona_id: str, question: str) -> Any:
        return await self.call_tool(
            "ask_person",
            {"persona_id": persona_id, "question": question[:500]},
        )

    async def mark_build_complete(self, order_id: str, release: dict[str, Any]) -> Any:
        return await self.call_tool(
            "mark_build_complete",
            {"order_id": order_id, "release": contract_release(release)},
            retries=ESSENTIAL_RETRIES,
        )

    async def report_change_live(
        self,
        order_id: str,
        version: str,
        commit_sha: str = "",
        *,
        endpoints: dict[str, str] | None = None,
        timeout_s: float = 8.0,
    ) -> Any:
        # Bounded timeout + single retry so cutover notification never stalls live traffic past delivery deadline
        args: dict[str, Any] = {"order_id": order_id, "version": version}
        if commit_sha:
            args["commit_sha"] = commit_sha
        named = contract_endpoints(endpoints)
        if named:
            args["endpoints"] = named
        return await self.call_tool(
            "report_change_live",
            args,
            retries=1,
            timeout_override=timeout_s,
        )

    async def practice_reset(self) -> Any:
        return await self.call_tool("practice_reset", {})
