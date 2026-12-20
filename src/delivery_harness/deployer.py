"""Blue-Green Deployment Manager for harness-built product versions.

Exports the exact gated commit snapshot via `git archive` off the event loop, launches each
version with a scrubbed minimal environment (zero harness secrets), shares SQLite WAL state
across versions, switches traffic atomically after `/health`, drains in-flight requests cleanly
beyond the delivery deadline, supports rollback on world-notify failure, and captures per-delivery
LLM usage metadata.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import secrets
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from delivery_harness.builder import (
    drop_to_nobody_kwargs,
    minimal_subprocess_env,
    sandbox_staging_parent,
)
from delivery_harness.config import HarnessConfig
from delivery_harness.gate import app_errors
from delivery_harness.models import DeliverRequest, DeliverResponse
from delivery_harness.repo_manager import RepoManager

# How long a delivery waits for a change-over in progress before the version live now answers it.
PRACTICE_ROUND_S = 45.0  # leaves room for the second round inside the practice check's own limit
CUTOVER_WAIT_S = 3.0
RESUME_TRIES = 4  # asking the new version to take over waiting deliveries
NOTIFY_TRIES = 5  # of a change's report, each up to 12 s


def _allocate_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


MAX_RESTARTS = 5  # of one release: past this it is failing, not unlucky


class NoLiveVersionError(KeyError):
    """No version of the product is serving."""


@dataclass
class DeployedVersion:
    product_id: str
    version: str
    commit_sha: str
    port: int
    snapshot_dir: Path
    process: subprocess.Popen[str]
    log_path: Path
    internal_secret: str = ""
    pending_world_token: str = ""
    pending_extra_env: dict[str, str] = field(default_factory=dict)
    in_flight: int = 0
    start_args: dict[str, Any] = field(default_factory=dict, repr=False)  # to start the same release again if it dies
    restarts: int = 0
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
        self._trace_paths: dict[str, Path] = {}

    def _lock_for(self, product_id: str) -> asyncio.Lock:
        if product_id not in self._product_locks:
            self._product_locks[product_id] = asyncio.Lock()
        return self._product_locks[product_id]

    def is_running(self, product_id: str) -> bool:
        dep = self._active.get(product_id)
        return dep is not None and dep.process.poll() is None

    def trace_path(self, product_id: str) -> Path:
        """Where the live app records its world calls: beside its own state, which its account can write."""
        return self._trace_paths.get(product_id) or self.config.state_dir / f"app_calls-{product_id}.jsonl"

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
        start_args = {
            "product_id": product_id, "version": version, "commit_sha": commit_sha, "product_repo_dir": product_repo_dir,
            "world_mcp_url": world_mcp_url, "world_app_token": world_app_token, "approval_limit_usd": approval_limit_usd,
            "extra_env": extra_env,
        }
        drop_kw = drop_to_nobody_kwargs(role="live")
        if drop_kw:
            live_uid = int(drop_kw["user"])
            live_gid = int(drop_kw["group"])
            sb_parent = sandbox_staging_parent(self.config.state_dir / "sandbox_live")
            if sb_parent == Path("/tmp"):
                state_tag = hashlib.sha256(str(self.config.state_dir.resolve()).encode("utf-8")).hexdigest()[:12]
                live_root = sb_parent / f"dh-live-{state_tag}"
                live_root.mkdir(parents=True, exist_ok=True)
                os.chmod(live_root, 0o755)
            else:
                live_root = sb_parent
            rel_base = live_root / "releases"
            rel_base.mkdir(parents=True, exist_ok=True)
            os.chmod(rel_base, 0o755)
            prod_rel = rel_base / product_id
            prod_rel.mkdir(parents=True, exist_ok=True)
            os.chmod(prod_rel, 0o755)
            snapshot_dir = prod_rel / f"{version}-{commit_sha[:8]}"
            state_parent = live_root / "product_state"
            state_parent.mkdir(parents=True, exist_ok=True)
            os.chmod(state_parent, 0o755)
            prod_state_dir = state_parent / product_id
            prod_state_dir.mkdir(parents=True, exist_ok=True)
            # Owned strictly by dh-live (`0o700`) so dh-candidate processes CANNOT access live state DB!
            os.chown(prod_state_dir, live_uid, live_gid)
            os.chmod(prod_state_dir, 0o700)
            state_db = prod_state_dir / f"{product_id}.sqlite"
        else:
            snapshot_dir = self.config.state_dir / "releases" / product_id / f"{version}-{commit_sha[:8]}"
            state_db = self.config.state_dir / f"{product_id}.sqlite"

        await asyncio.to_thread(
            self.repos.export_commit_snapshot, product_repo_dir, commit_sha, snapshot_dir
        )
        if drop_kw:
            live_uid = int(drop_kw["user"])
            live_gid = int(drop_kw["group"])
            for root, _dirs, files in os.walk(snapshot_dir):
                os.chmod(root, 0o755)
                for fn in files:
                    os.chmod(Path(root) / fn, 0o644)
            for suffix in ("", "-wal", "-shm"):
                sf = state_db.parent / (state_db.name + suffix)
                if sf.exists():
                    os.chown(sf, live_uid, live_gid)
                    os.chmod(sf, 0o600)

        port = _allocate_free_port()
        internal_secret = secrets.token_hex(24)
        log_path = self.config.state_dir / "logs" / f"{product_id}-{version}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # Narrow allowlisted environment — NEVER pass SIMHOURS_REGISTRATION_SECRET, WORLD_APP_TOKEN,
        # or live model API keys at candidate startup! Live credentials are injected via POST /_activate
        # ONLY AFTER health check passes AND world promotion succeeds.
        self._trace_paths[product_id] = state_db.parent / f"app_calls-{product_id}.jsonl"
        app_env: dict[str, str] = {
            "PRODUCT_STATE_DB": str(state_db),
            "APP_WORLD_TRACE": str(self._trace_paths[product_id]),
            "APP_ERROR_LOG": str(self._trace_paths[product_id].with_suffix(".errors")),
            "WORLD_MCP_URL": world_mcp_url,
            "WORLD_APP_TOKEN": "",
            "PRODUCT_VERSION": version,
            "APP_INTERNAL_SECRET": internal_secret,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if approval_limit_usd is not None:
            app_env["APP_APPROVAL_LIMIT_USD"] = str(approval_limit_usd)
        deferred_live_env: dict[str, str] = {}
        if extra_env:
            for k, v in extra_env.items():
                if k in ("APP_OPENAI_API_KEY", "APP_ANTHROPIC_API_KEY", "APP_BUDGET_DB", "APP_BUDGET_USD", "APP_LLM_PROVIDER", "APP_LLM_MODEL", "APP_OPENAI_BASE_URL", "APP_ANTHROPIC_BASE_URL", "APP_INBOUND_URL", "APP_INBOUND_SECRET"):
                    deferred_live_env[k] = v
                else:
                    app_env[k] = v
        env = minimal_subprocess_env(app_env)

        with log_path.open("w", encoding="utf-8") as log_fh:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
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
                **drop_kw,
            )

        candidate = DeployedVersion(
            product_id=product_id,
            version=version,
            commit_sha=commit_sha,
            port=port,
            snapshot_dir=snapshot_dir,
            process=proc,
            log_path=log_path,
            internal_secret=internal_secret,
            pending_world_token=world_app_token,
            pending_extra_env=deferred_live_env,
            start_args=start_args,
        )

        healthy = await self._wait_healthy(candidate, timeout_s=health_timeout_s)
        if not healthy:
            await asyncio.to_thread(self._terminate_process, candidate)
            tail = log_path.read_text(encoding="utf-8")[-800:] if log_path.exists() else ""
            raise RuntimeError(
                f"Candidate {product_id}@{version} failed health check on port {port}. Log:\n{tail}"
            )
        return candidate

    async def _trigger_activate(
        self,
        dep: DeployedVersion,
        *,
        timeout_s: float = 5.0,
        max_attempts: int = 3,
        after_crash: bool = False,
    ) -> None:
        """Inject live world token & runtime LLM creds into a promoted candidate ONLY after promotion (with localhost retries)."""
        if not dep.pending_world_token and not dep.pending_extra_env:
            return
        headers = {"X-Harness-Internal-Secret": dep.internal_secret} if dep.internal_secret else {}
        last_exc: Exception | None = None
        attempts = max(1, int(max_attempts))
        for attempt in range(attempts):
            try:
                r = await self._http.post(
                    f"{dep.base_url}/_activate",
                    headers=headers,
                    json={
                        "world_app_token": dep.pending_world_token,
                        "extra_env": dep.pending_extra_env,
                        "after_crash": after_crash,
                    },
                    timeout=timeout_s,
                )
                r.raise_for_status()
                dep.pending_world_token = ""
                dep.pending_extra_env = {}
                return
            except Exception as exc:
                last_exc = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(0.2 * (attempt + 1))
        if last_exc is not None:
            raise last_exc

    async def _restart(self, dep: DeployedVersion) -> DeployedVersion:
        """Start the live release again after its process died. Its state is on disk, so finished work is not repeated."""
        async with self._lock_for(dep.product_id):
            current = self._active.get(dep.product_id) or dep
            if current.process.poll() is None or not dep.start_args or current.restarts >= MAX_RESTARTS:
                return current
            logging.getLogger(__name__).error(
                "%s@%s stopped with exit code %s; starting it again", dep.product_id, dep.version, current.process.returncode
            )
            fresh = await self.start_candidate(**current.start_args, health_timeout_s=15.0)
            fresh.restarts = current.restarts + 1
            await self._trigger_activate(fresh, after_crash=not any(d.product_id == dep.product_id for d in self._draining))
            self._active[dep.product_id] = fresh
        await self._trigger_resume_retries(fresh)
        return fresh

    async def lower_approval_limit(self, product_id: str, limit_usd: float) -> bool:
        """Hold the live version to a lower approval limit; True if that changed anything."""
        dep = self._active.get(product_id)
        if dep is None:
            return False
        before = dep.start_args.get("approval_limit_usd")
        if before is not None and before <= limit_usd:
            return False
        dep.start_args["approval_limit_usd"] = limit_usd  # also for a restart
        (dep.start_args.get("extra_env") or {}).pop("APP_OTHER_APPROVAL_LIMITS", None)
        r = await self._http.post(
            f"{dep.base_url}/_activate", headers={"X-Harness-Internal-Secret": dep.internal_secret},
            json={"approval_limit_usd": limit_usd}, timeout=5.0,
        )
        r.raise_for_status()
        return True

    async def atomic_switch_with_notify(
        self,
        candidate: DeployedVersion,
        notify_coro: Any,
        *,
        notify_timeout_s: float | None = None,
    ) -> DeployedVersion | None:
        """Activate the candidate, tell the world, then swap, all under the product's switch lock.

        No delivery reaches the candidate before the swap. If activation or the report fails, the candidate is
        stopped and the previous version keeps serving.
        """
        cap = (
            notify_timeout_s
            if notify_timeout_s is not None
            else min(12.0, max(2.0, self.config.delivery_timeout_seconds * 0.4))
        )
        async with self._lock_for(candidate.product_id):
            previous = self._active.get(candidate.product_id)
            try:
                # Everything that can fail happens before the world is told: after a successful report only the
                # pointer swap is left, so the world never records a version that is not serving.
                await self._trigger_activate(candidate)
                for left in reversed(range(NOTIFY_TRIES)):
                    try:
                        await asyncio.wait_for(notify_coro(), timeout=cap)
                        break
                    except Exception as exc:
                        # An outage must not cost a finished change. The report may have landed, and it is idempotent,
                        # so the same one is sent again; a real refusal is not.
                        if not left or not (isinstance(exc, asyncio.TimeoutError) or getattr(exc, "transient", False)):
                            raise
                        await asyncio.sleep(min(1.0, cap))
            except Exception:
                await asyncio.to_thread(self._terminate_process, candidate)
                raise
            self._active[candidate.product_id] = candidate
            return previous

    async def activate_candidate(self, candidate: DeployedVersion) -> DeployedVersion | None:
        """Atomically inject live credentials, promote healthy candidate to live traffic, and return previous version."""
        async with self._lock_for(candidate.product_id):
            await self._trigger_activate(candidate)
            previous = self._active.get(candidate.product_id)
            self._active[candidate.product_id] = candidate
        return previous

    async def _trigger_resume_retries(self, dep: DeployedVersion | None) -> None:
        """Signal an active version to resume any pending retries ONLY after it is live and prior version stopped."""
        headers = {"X-Harness-Internal-Secret": dep.internal_secret} if dep is not None and dep.internal_secret else {}
        for attempt in range(RESUME_TRIES):
            if dep is None or dep.process.poll() is not None:
                return
            try:
                if dep.pending_world_token or dep.pending_extra_env:
                    await self._trigger_activate(dep)
                # Asking twice is safe: the app skips what is done and claims each delivery before it runs it.
                r = await self._http.post(f"{dep.base_url}/_resume_retries", headers=headers, timeout=5.0)
                r.raise_for_status()
                return
            except Exception as exc:
                failed = exc
                await asyncio.sleep(0.5 * (attempt + 1))
        # The old version has stopped, so without this call nobody finishes what it left waiting.
        logging.getLogger(__name__).error(
            "%s@%s did not take over the waiting deliveries after %d tries: %r", dep.product_id, dep.version, RESUME_TRIES, failed
        )

    async def finish_drain(
        self,
        previous: DeployedVersion | None,
        *,
        new_active: DeployedVersion | None = None,
    ) -> None:
        """Schedule graceful drain and shutdown of superseded version, then hand off retries to new_active."""
        if previous is None:
            if new_active is not None:
                await self._trigger_resume_retries(new_active)
            return
        self._draining.append(previous)
        drain_limit = max(self.config.delivery_timeout_seconds + 10.0, 65.0)
        asyncio.create_task(self._drain_and_stop(previous, max_wait_s=drain_limit, new_active=new_active))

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
                    try:
                        data = r.json()
                    except Exception:
                        data = None
                    if isinstance(data, dict) and data.get("version"):
                        if str(data["version"]) != dep.version:
                            return False
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.15)
        return False

    async def _trigger_stop_retries(self, dep: DeployedVersion | None) -> None:
        """Cancel sleeping background retries on a superseded version before drain completes."""
        if dep is None or dep.process.poll() is not None:
            return
        try:
            headers = {"X-Harness-Internal-Secret": dep.internal_secret} if dep.internal_secret else {}
            await self._http.post(f"{dep.base_url}/_stop_retries", headers=headers, timeout=5.0)
        except Exception:
            pass

    async def _drain_and_stop(
        self,
        dep: DeployedVersion,
        max_wait_s: float,
        new_active: DeployedVersion | None = None,
    ) -> None:
        # Stop superseded version from starting new background retries before draining
        await self._trigger_stop_retries(dep)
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
        # ONLY AFTER superseded version has fully exited and released locks, hand off pending retries to CURRENTLY live version!
        target_active = self._active.get(dep.product_id) or new_active
        if target_active is not None and target_active is not dep:
            await self._trigger_resume_retries(target_active)

    @staticmethod
    def _terminate_process(dep: DeployedVersion) -> None:
        if dep.process.poll() is None:
            dep.process.terminate()
            try:
                dep.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                dep.process.kill()
                dep.process.wait(timeout=3)

    async def practice_run(
        self, deliveries: list[dict[str, Any]], *, virtual_now: str, product_id: str, **candidate_args: Any
    ) -> tuple[list[str], list[str], list[str], list[str]]:
        """Serve a build under a throwaway name, send it deliveries, then each ticket and job again under a new request_id, stop it.

        Returns (statuses, its world calls, errors its own code raised, world calls made for the repeats).
        """
        name = f"{product_id}-practice-{secrets.token_hex(3)}"
        dep = await self.start_candidate(product_id=name, **candidate_args)
        trace = self.trace_path(name)
        try:
            await self._trigger_activate(dep)

            async def send(n: int | str, delivery: dict[str, Any]) -> str:
                r = await self._http.post(
                    f"{dep.base_url}/deliver",
                    headers={"X-Harness-Internal-Secret": dep.internal_secret},
                    json={"request_id": f"practice-{n}", "virtual_now": virtual_now, **delivery},
                )
                return str(r.json().get("status")) if r.status_code == 200 else f"HTTP {r.status_code}"

            tasks = [asyncio.create_task(send(n, d)) for n, d in enumerate(deliveries)]
            _, late = await asyncio.wait(tasks, timeout=PRACTICE_ROUND_S)
            for task in late:
                task.cancel()
            answers = await asyncio.gather(*tasks, return_exceptions=True)
            statuses = ["not finished" if t in late else a if isinstance(a, str) else type(a).__name__ for t, a in zip(tasks, answers)]
            first = len(trace.read_text(encoding="utf-8").splitlines()) if trace.exists() else 0
            # One that is still running has not paid yet, so sending it again would show nothing.
            again = [send(f"{n}-again", d) for n, d in enumerate(deliveries) if tasks[n] not in late and d["kind"].startswith(("ticket.created", "schedule."))]
            try:
                await asyncio.wait_for(asyncio.gather(*again, return_exceptions=True), timeout=25.0)
            except asyncio.TimeoutError:
                pass  # what the first round found still counts
        finally:
            await asyncio.to_thread(self._terminate_process, dep)
            self._trace_paths.pop(name, None)
        calls = trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []
        return statuses, calls[:first], app_errors(trace.with_suffix(".errors")), calls[first:]

    def first_answer(self, product_id: str, request_id: str) -> DeliverResponse | None:
        return self._delivery_cache.get((product_id, request_id))

    def is_in_flight(self, product_id: str, request_id: str) -> bool:
        return (product_id, request_id) in self._inflight_requests

    def remember_answer(self, product_id: str, resp: DeliverResponse) -> None:
        self._delivery_cache.setdefault((product_id, resp.request_id), resp)

    async def deliver(
        self, req: DeliverRequest, budget_s: float | None = None
    ) -> tuple[DeliverResponse, bool, dict[str, Any]]:
        """Forward a delivery to the product's currently live version.

        budget_s: what is left of the delivery deadline, if the harness already spent some of it.
        Returns (DeliverResponse, cached_replay, usage_dict).
        """
        cache_key = (req.product_id, req.request_id)
        if cache_key in self._delivery_cache:
            return self._delivery_cache[cache_key], True, {}

        if cache_key in self._inflight_requests:
            resp = await self._inflight_requests[cache_key]
            return resp, True, {}

        # Start delivery deadline and register in-flight coalescing BEFORE waiting on the switch lock
        # so concurrent same-ID deliveries NEVER both forward AND switch wait counts against the deadline!
        allowed = self.config.delivery_timeout_seconds
        if budget_s is not None:
            allowed = max(0.5, min(allowed, budget_s))
        deadline = time.monotonic() + allowed
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[DeliverResponse] = loop.create_future()
        self._inflight_requests[cache_key] = fut
        served_dep = None

        try:
            lock = self._lock_for(req.product_id)
            wait_budget = deadline - time.monotonic()
            if wait_budget <= 0.05:
                raise httpx.ReadTimeout("Delivery deadline exhausted before cutover lock")
            try:
                # A switch is brief, but telling the world can take seconds: wait a little for it, then
                # let the version that is live now answer rather than spend the delivery's deadline.
                await asyncio.wait_for(lock.acquire(), timeout=min(wait_budget, CUTOVER_WAIT_S))
            except asyncio.TimeoutError:
                dep = self._active.get(req.product_id)
            else:
                try:
                    dep = self._active.get(req.product_id)
                finally:
                    lock.release()
            if dep is None:
                raise NoLiveVersionError(f"No live deployment found for product '{req.product_id}'")

            body: dict[str, Any] | None = None
            served_dep = dep
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if remaining <= 0.2:
                    raise httpx.ReadTimeout("Delivery deadline exhausted")
                target_dep = self._active.get(req.product_id) or dep
                if target_dep.process.poll() is not None:
                    target_dep = await asyncio.wait_for(asyncio.shield(self._restart(target_dep)), timeout=remaining)
                    remaining = max(0.5, deadline - time.monotonic())
                served_dep = target_dep
                if target_dep.pending_world_token or target_dep.pending_extra_env:
                    await self._trigger_activate(target_dep)
                target_dep.in_flight += 1
                try:
                    headers = (
                        {"X-Harness-Internal-Secret": target_dep.internal_secret}
                        if target_dep.internal_secret
                        else {}
                    )
                    # The app answers "deferred" (and retries later) rather than run past this.
                    headers["X-Deliver-Budget-S"] = f"{remaining:.1f}"
                    r = await self._http.post(
                        f"{target_dep.base_url}/deliver",
                        headers=headers,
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
                # An answer the app had already stored, perhaps before a change-over, names the version that gave it.
                served_by_version=str(body.get("served_by_version") or served_dep.version),
                summary=body.get("summary", ""),
            )
            # ALWAYS cache the exact first response for strict same-ID replay consistency (outage recovery runs asynchronously via pending_retry)
            self._delivery_cache[cache_key] = resp
            if not fut.done():
                fut.set_result(resp)
            return resp, False, usage
        except BaseException as exc:
            if served_dep is not None:
                exc.tried_version = served_dep.version  # for the log: the version that was asked, not the one live when the delivery came in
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

    async def retry_reports(self, product_id: str, recorded: list[str] | None = None) -> tuple[list[dict[str, Any]], int]:
        """Deliveries the live app finished after it had answered `deferred`, less those `recorded`, and how many it still has to finish."""
        dep = self._active.get(product_id)
        if dep is None:
            return [], 0
        r = await self._http.post(f"{dep.base_url}/_retry_reports", headers={"X-Harness-Internal-Secret": dep.internal_secret or ""}, json={"recorded": recorded or []}, timeout=5.0)
        r.raise_for_status()
        body = r.json()
        return [row for row in body["reports"] if isinstance(row, dict)], int(body["pending"])

    async def shutdown_all(self) -> None:
        all_deps = list(self._active.values()) + list(self._draining)
        self._active.clear()
        self._draining.clear()
        for dep in all_deps:
            await asyncio.to_thread(self._terminate_process, dep)
        await self._http.aclose()
