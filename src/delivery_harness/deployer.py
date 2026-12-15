"""Blue-Green Deployment Manager for harness-built product versions.

Exports the exact gated commit snapshot via `git archive` off the event loop, launches each
version with a scrubbed minimal environment (zero harness secrets), shares SQLite WAL state
across versions, switches traffic atomically after `/health`, drains in-flight requests cleanly
beyond the delivery deadline, supports rollback on world-notify failure, and captures per-delivery
LLM usage metadata.
"""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from delivery_harness.builder import minimal_subprocess_env
from delivery_harness.config import HarnessConfig
from delivery_harness.models import DeliverRequest, DeliverResponse
from delivery_harness.repo_manager import RepoManager


def _allocate_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class DeployedVersion:
    product_id: str
    version: str
    commit_sha: str
    port: int
    snapshot_dir: Path
    process: subprocess.Popen[str]
    log_path: Path
    in_flight: int = 0
    started_at: float = field(default_factory=time.monotonic)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class BlueGreenDeployer:
    """Manages live product subprocesses, zero-downtime blue-green cutovers, and delivery forwarding."""

    def __init__(self, config: HarnessConfig, repos: RepoManager) -> None:
        self.config = config
        self.repos = repos
        self._active: dict[str, DeployedVersion] = {}
        self._draining: list[DeployedVersion] = []
        self._product_locks: dict[str, asyncio.Lock] = {}
        self._delivery_cache: dict[tuple[str, str], DeliverResponse] = {}
        self._inflight_requests: dict[tuple[str, str], asyncio.Future[DeliverResponse]] = {}
        self._http = httpx.AsyncClient(timeout=config.delivery_timeout_seconds)

    def _lock_for(self, product_id: str) -> asyncio.Lock:
        if product_id not in self._product_locks:
            self._product_locks[product_id] = asyncio.Lock()
        return self._product_locks[product_id]

    def active_version(self, product_id: str) -> str | None:
        dep = self._active.get(product_id)
        return dep.version if dep else None

    async def start_candidate(
        self,
        *,
        product_id: str,
        version: str,
        commit_sha: str,
        product_repo_dir: Path,
        world_mcp_url: str,
        world_app_token: str,
        approval_limit_usd: float | None = None,
        extra_env: dict[str, str] | None = None,
        health_timeout_s: float = 25.0,
    ) -> DeployedVersion:
        """Export exact `commit_sha`, start candidate subprocess with minimal env, and verify `/health`."""
        snapshot_dir = self.config.state_dir / "releases" / product_id / f"{version}-{commit_sha[:8]}"
        await asyncio.to_thread(
            self.repos.export_commit_snapshot, product_repo_dir, commit_sha, snapshot_dir
        )

        port = _allocate_free_port()
        state_db = self.config.state_dir / f"{product_id}.sqlite"
        log_path = self.config.state_dir / "logs" / f"{product_id}-{version}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # Narrow allowlisted environment — NEVER pass SIMHOURS_REGISTRATION_SECRET or raw harness env
        app_env: dict[str, str] = {
            "PRODUCT_STATE_DB": str(state_db),
            "WORLD_MCP_URL": world_mcp_url,
            "WORLD_APP_TOKEN": world_app_token,
            "PRODUCT_VERSION": version,
        }
        if approval_limit_usd is not None:
            app_env["APP_APPROVAL_LIMIT_USD"] = str(approval_limit_usd)
        if extra_env:
            app_env.update(extra_env)
        env = minimal_subprocess_env(app_env)

        with log_path.open("w", encoding="utf-8") as log_fh:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=str(snapshot_dir),
                env=env,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                text=True,
            )

        candidate = DeployedVersion(
            product_id=product_id,
            version=version,
            commit_sha=commit_sha,
            port=port,
            snapshot_dir=snapshot_dir,
            process=proc,
            log_path=log_path,
        )

        healthy = await self._wait_healthy(candidate, timeout_s=health_timeout_s)
        if not healthy:
            await asyncio.to_thread(self._terminate_process, candidate)
            tail = log_path.read_text(encoding="utf-8")[-800:] if log_path.exists() else ""
            raise RuntimeError(
                f"Candidate {product_id}@{version} failed health check on port {port}. Log:\n{tail}"
            )
        return candidate

    async def atomic_switch_with_notify(
        self,
        candidate: DeployedVersion,
        notify_coro: Any,
    ) -> DeployedVersion | None:
        """Hold the per-product switch lock across world notification + pointer swap so:
        - ZERO deliveries ever touch a rejected candidate if notification fails; and
        - ZERO post-notification deliveries ever hit the superseded version!
        """
        async with self._lock_for(candidate.product_id):
            previous = self._active.get(candidate.product_id)
            try:
                await notify_coro()
            except Exception:
                await asyncio.to_thread(self._terminate_process, candidate)
                raise
            self._active[candidate.product_id] = candidate
            return previous

    async def activate_candidate(self, candidate: DeployedVersion) -> DeployedVersion | None:
        """Atomically promote healthy candidate to live traffic and return previous version (for drain or rollback)."""
        async with self._lock_for(candidate.product_id):
            previous = self._active.get(candidate.product_id)
            self._active[candidate.product_id] = candidate
        return previous

    async def finish_drain(self, previous: DeployedVersion | None) -> None:
        """Schedule graceful drain and shutdown of superseded version."""
        if previous is None:
            return
        self._draining.append(previous)
        drain_limit = max(self.config.delivery_timeout_seconds + 10.0, 65.0)
        asyncio.create_task(self._drain_and_stop(previous, max_wait_s=drain_limit))

    async def rollback(self, candidate: DeployedVersion, previous: DeployedVersion | None) -> None:
        """Restore previous active version if world acknowledgement fails."""
        async with self._lock_for(candidate.product_id):
            if previous is not None:
                self._active[candidate.product_id] = previous
            elif self._active.get(candidate.product_id) is candidate:
                self._active.pop(candidate.product_id, None)
        await asyncio.to_thread(self._terminate_process, candidate)

    async def _wait_healthy(self, dep: DeployedVersion, timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if dep.process.poll() is not None:
                return False
            try:
                r = await self._http.get(f"{dep.base_url}/health", timeout=2.0)
                if r.status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.15)
        return False

    async def _drain_and_stop(self, dep: DeployedVersion, max_wait_s: float) -> None:
        # Brief quiet grace period after pointer swap before checking in-flight count
        await asyncio.sleep(0.5)
        deadline = time.monotonic() + max_wait_s
        while dep.in_flight > 0 and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        # Double-check once more to avoid terminating during an atomic handoff
        await asyncio.sleep(0.2)
        while dep.in_flight > 0 and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        await asyncio.to_thread(self._terminate_process, dep)
        if dep in self._draining:
            self._draining.remove(dep)

    @staticmethod
    def _terminate_process(dep: DeployedVersion) -> None:
        if dep.process.poll() is None:
            dep.process.terminate()
            try:
                dep.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                dep.process.kill()
                dep.process.wait(timeout=3)

    async def deliver(self, req: DeliverRequest) -> tuple[DeliverResponse, bool, dict[str, Any]]:
        """Forward a delivery to the product's currently live version.

        Returns (DeliverResponse, cached_replay, usage_dict).
        """
        cache_key = (req.product_id, req.request_id)
        if cache_key in self._delivery_cache:
            return self._delivery_cache[cache_key], True, {}

        if cache_key in self._inflight_requests:
            resp = await self._inflight_requests[cache_key]
            return resp, True, {}

        # Read active target under switch lock so deliveries pause briefly during atomic world-notify + cutover
        # (never routing to a rejected v2 AND never routing post-report_change_live traffic to v1!).
        async with self._lock_for(req.product_id):
            dep = self._active.get(req.product_id)
        if dep is None:
            raise KeyError(f"No live deployment found for product '{req.product_id}'")

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[DeliverResponse] = loop.create_future()
        self._inflight_requests[cache_key] = fut
        deadline = time.monotonic() + self.config.delivery_timeout_seconds

        try:
            body: dict[str, Any] | None = None
            served_dep = dep
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if remaining <= 0.5:
                    raise httpx.ReadTimeout("Delivery deadline exhausted")
                target_dep = self._active.get(req.product_id) or dep
                served_dep = target_dep
                target_dep.in_flight += 1
                try:
                    r = await self._http.post(
                        f"{target_dep.base_url}/deliver",
                        json={
                            "request_id": req.request_id,
                            "kind": req.kind,
                            "virtual_now": req.virtual_now,
                            "payload": req.payload,
                        },
                        timeout=remaining,
                    )
                    r.raise_for_status()
                    body = r.json()
                    break
                except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError):
                    # Retry ONLY socket/cutover errors, NEVER TimeoutException, and stay within deadline
                    if attempt == 0 and (deadline - time.monotonic()) > 1.0:
                        await asyncio.sleep(0.1)
                        continue
                    raise
                finally:
                    target_dep.in_flight = max(0, target_dep.in_flight - 1)

            assert body is not None
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
            resp = DeliverResponse(
                request_id=req.request_id,
                status=body.get("status", "handled"),
                served_by_version=body.get("served_by_version", served_dep.version),
                summary=body.get("summary", ""),
            )
            self._delivery_cache[cache_key] = resp
            if not fut.done():
                fut.set_result(resp)
            return resp, False, usage
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
                # Retrieve exception so asyncio doesn't warn if no duplicate caller awaited `fut`
                try:
                    fut.exception()
                except BaseException:
                    pass
            raise
        finally:
            self._inflight_requests.pop(cache_key, None)

    async def shutdown_all(self) -> None:
        all_deps = list(self._active.values()) + list(self._draining)
        self._active.clear()
        self._draining.clear()
        for dep in all_deps:
            await asyncio.to_thread(self._terminate_process, dep)
        await self._http.aclose()
