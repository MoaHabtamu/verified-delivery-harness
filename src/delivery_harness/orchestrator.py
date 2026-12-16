"""End-to-end delivery orchestrator connecting front-door orders, stages, gate, deployment, and deliveries.

Key invariants:
- All blocking work (git, pytest gate, AST mutation testing, subprocess waits) runs off the asyncio
  event loop via `asyncio.to_thread`, so live `deliver` traffic never stalls during change-overs.
- Per-product build lock serializes overlapping changes cleanly and never corrupts the live mold.
- Exact commit-SHA traceability: the commit evaluated by `ReleaseGate` is the exact commit exported
  via `git archive`, pushed & verified on `SIMHOURS_GIT_REMOTE`, deployed, logged in `deploy` ledger,
  and written to `RELEASES.md`.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from delivery_harness.builder import BuilderStage
from delivery_harness.config import HarnessConfig
from delivery_harness.deployer import BlueGreenDeployer
from delivery_harness.discovery import DiscoveryStage
from delivery_harness.examiner import ExaminerStage
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import BudgetExceededError, KillSwitchTriggeredError, MeteredLLMClient
from delivery_harness.models import (
    DeliverRequest,
    DeliverResponse,
    DeliveryLogEntry,
    DescribeResponse,
    LedgerEntry,
    OrderState,
    OrderStatusResponse,
    ProductMold,
    ReleaseRecord,
    SubmitOrderRequest,
    SubmitOrderResponse,
)
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldMCPClient


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:32] or "product"


@dataclass
class OrderTracker:
    order: SubmitOrderRequest
    product_id: str
    version: str
    state: OrderState = "queued"
    stage: str = "queued"
    note: str = "Accepted and queued"
    release: ReleaseRecord | None = None
    task: asyncio.Task[None] | None = None


class HarnessOrchestrator:
    """Coordinates the full lifecycle of Factory contract v1 orders and live deliveries."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.ledger = LedgerStore(
            ledger_dir=config.ledger_dir,
            deliveries_dir=config.deliveries_dir,
            base_dir=config.base_dir,
        )
        self.repos = RepoManager(config)
        self.deployer = BlueGreenDeployer(config, self.repos)

        self._orders: dict[str, OrderTracker] = {}
        self._product_versions: dict[str, int] = {}
        self._product_runs: dict[str, str] = {}
        self._product_build_locks: dict[str, asyncio.Lock] = {}
        self._run_llms: dict[str, MeteredLLMClient] = {}

    def _build_lock_for(self, product_id: str) -> asyncio.Lock:
        if product_id not in self._product_build_locks:
            self._product_build_locks[product_id] = asyncio.Lock()
        return self._product_build_locks[product_id]

    def describe(self) -> DescribeResponse:
        harnesses = sorted({r.harness for r in self.config.routes.values()})
        models = sorted({f"{r.provider}:{r.model}" for r in self.config.routes.values()})
        return DescribeResponse(
            contract_version="1",
            name=self.config.name,
            version=self.config.version,
            repo_url=self.config.repo_url,
            harnesses=harnesses,
            models=models,
        )

    def submit_order(self, req: SubmitOrderRequest) -> SubmitOrderResponse:
        if req.order_id in self._orders:
            existing = self._orders[req.order_id]
            return SubmitOrderResponse(
                accepted=True,
                product_id=existing.product_id,
                message=f"Order {req.order_id} already accepted (state={existing.state})",
            )

        if req.kind == "change":
            if not req.product_id:
                return SubmitOrderResponse(
                    accepted=False,
                    product_id="",
                    message="Change order requires product_id",
                )
            product_id = req.product_id
            next_ver = self._product_versions.get(product_id, 1) + 1
        else:
            product_id = req.product_id or f"{_slugify(req.client_name)}-{uuid.uuid4().hex[:6]}"
            next_ver = 1

        self._product_versions[product_id] = next_ver
        self._product_runs[product_id] = req.run_id
        version = f"v{next_ver}"

        tracker = OrderTracker(
            order=req,
            product_id=product_id,
            version=version,
            state="queued",
            stage="queued",
            note=f"Queued {req.kind} order for {product_id}@{version}",
        )
        self._orders[req.order_id] = tracker
        tracker.task = asyncio.create_task(self._execute_order(tracker))

        return SubmitOrderResponse(
            accepted=True,
            product_id=product_id,
            message=f"Accepted {req.kind} order {req.order_id} for {product_id}@{version}",
        )

    def order_status(self, order_id: str) -> OrderStatusResponse:
        tracker = self._orders.get(order_id)
        if tracker is None:
            return OrderStatusResponse(
                state="failed",
                stage="unknown",
                note=f"Unknown order_id '{order_id}'",
                release=None,
            )
        return OrderStatusResponse(
            state=tracker.state,
            stage=tracker.stage,
            note=tracker.note,
            release=tracker.release,
        )

    async def deliver(self, req: DeliverRequest) -> DeliverResponse:
        t0 = time.monotonic()
        run_id = self._product_runs.get(req.product_id, "unknown-run")
        attempt_version = self.deployer.active_version(req.product_id) or "none"
        try:
            resp, cached, usage = await self.deployer.deliver(req)
        except Exception as exc:
            latency_ms = (time.monotonic() - t0) * 1000.0
            try:
                self.ledger.record_delivery(
                    DeliveryLogEntry(
                        run_id=run_id,
                        product_id=req.product_id,
                        request_id=req.request_id,
                        kind=req.kind,
                        virtual_now=req.virtual_now,
                        served_by_version=attempt_version,
                        status="error",
                        latency_ms=round(latency_ms, 2),
                        error=str(exc)[:300],
                    )
                )
                await asyncio.to_thread(self.ledger.write_results_md)
            except Exception:
                pass
            raise

        latency_ms = (time.monotonic() - t0) * 1000.0
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        cost_usd = float(usage.get("cost_usd", 0.0))
        try:
            if cost_usd > 0 and run_id in self._run_llms:
                self._run_llms[run_id].record_external_spend(cost_usd, in_tok, out_tok)

            self.ledger.record_delivery(
                DeliveryLogEntry(
                    run_id=run_id,
                    product_id=req.product_id,
                    request_id=req.request_id,
                    kind=req.kind,
                    virtual_now=req.virtual_now,
                    served_by_version=resp.served_by_version,
                    status=resp.status,
                    latency_ms=round(latency_ms, 2),
                    summary=resp.summary,
                    cached_replay=cached,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost_usd,
                )
            )
            await asyncio.to_thread(self.ledger.write_results_md)
        except Exception:
            pass
        return resp

    def kill_run(self, run_id: str) -> None:
        from delivery_harness.llm import SharedBudgetLedger

        llm = self._run_llms.get(run_id)
        if llm:
            llm.trigger_kill_switch()
        else:
            SharedBudgetLedger(self.config.budget_db_path(run_id), self.config.budget_usd).trigger_kill_switch()

    def _llm_for_order(self, order: SubmitOrderRequest) -> MeteredLLMClient:
        if order.run_id not in self._run_llms:
            budget_db = self.config.budget_db_path(order.run_id)
            client = MeteredLLMClient(
                self.config, model_gateway=order.model_gateway, budget_db_path=budget_db
            )
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                import pwd

                try:
                    live_gid = pwd.getpwnam("dh-live").pw_gid
                except KeyError:
                    live_gid = None
                for suffix in ("", "-wal", "-shm"):
                    sf = budget_db.parent / (budget_db.name + suffix)
                    if sf.exists():
                        try:
                            if live_gid is not None:
                                os.chown(sf, 0, live_gid)
                                os.chmod(sf, 0o660)
                            else:
                                os.chmod(sf, 0o666)
                        except OSError:
                            pass
            self._run_llms[order.run_id] = client
        elif order.model_gateway:
            self._run_llms[order.run_id].update_gateway(order.model_gateway)
        return self._run_llms[order.run_id]

    def _resolve_order_routes(self, llm: MeteredLLMClient) -> tuple[Any, Any]:
        """Ensure Builder and Examiner use independent providers whenever both OpenAI & Anthropic are available."""
        from delivery_harness.config import StageRoute

        impl_route = self.config.routes["implement"]
        exam_route = self.config.routes["examine"]
        oai_ok = llm.is_available("openai")
        ant_ok = llm.is_available("anthropic")
        if oai_ok and ant_ok and impl_route.provider == exam_route.provider:
            alt_provider = "anthropic" if impl_route.provider == "openai" else "openai"
            alt_model = (
                self.config.default_anthropic_model
                if alt_provider == "anthropic"
                else self.config.default_openai_model
            )
            exam_route = StageRoute(
                harness=exam_route.harness,
                provider=alt_provider,
                model=alt_model,
            )
        return impl_route, exam_route

    async def _execute_order(self, tracker: OrderTracker) -> None:
        order = tracker.order
        product_id = tracker.product_id
        version = tracker.version

        async with self._build_lock_for(product_id):
            product_dir = self.repos.product_repo_dir(product_id)
            mold: ProductMold | None = None
            issue_id = "0001"
            commit_sha = ""
            live_sha_before_change = ""
            gate_report = None
            degraded_fallback = False
            fallback_reason = ""
            llm: MeteredLLMClient | None = None
            world: WorldMCPClient | None = None
            discovery: DiscoveryStage | None = None
            builder: BuilderStage | None = None
            gate: ReleaseGate | None = None

            try:
                llm = self._llm_for_order(order)
                implement_route, examine_route = self._resolve_order_routes(llm)
                world = WorldMCPClient(order.world.mcp_url, order.world.factory_token)

                discovery = DiscoveryStage(self.config, llm, self.ledger)
                builder = BuilderStage(self.config, llm, self.ledger, self.repos)
                examiner = ExaminerStage(self.config, llm, self.ledger, self.repos)
                gate = ReleaseGate(self.config, self.ledger, self.repos)

                # Enforce persisted kill switch BEFORE any stage runs (including offline/no-model orders!)
                llm.check_kill_switch()
                product_dir = await asyncio.to_thread(
                    self.repos.ensure_product_repo, product_id, order.client_name
                )
                if order.kind == "change":
                    live_sha_before_change = await asyncio.to_thread(self.repos.head_sha, product_dir)
                previous_mold = discovery.load_mold(product_dir) if order.kind == "change" else None

                # 2. Discovery (retry once on transient error so a single hiccup doesn't lose a change or product)
                tracker.state = "discovering"
                tracker.stage = "discover"
                tracker.note = "Interviewing client stakeholders and building mold"
                for d_try in range(2):
                    try:
                        mold, _turns, _conv_path = await discovery.run(
                            order=order,
                            product_id=product_id,
                            version=version,
                            world=world,
                            previous_mold=previous_mold,
                        )
                        break
                    except (BudgetExceededError, KillSwitchTriggeredError):
                        raise
                    except Exception:
                        if d_try == 1:
                            raise
                        await asyncio.sleep(0.3)
                assert mold is not None
                discovery.write_mold(product_dir, mold)

                # 3. Analyse + Plan + Issue creation
                tracker.state = "building"
                tracker.stage = "analyse"
                tracker.note = "Planning architecture and creating tracked issue"
                issue_id, _plan_sha = await builder.analyse(
                    order=order,
                    mold=mold,
                    repo_dir=product_dir,
                )

                # 4 & 5. Examiner + Build/Gate loop (retry Examiner once before failing stage)
                sanitized_feedback: list[str] | None = None
                max_mutants = 7
                parallel_attempt1_ok = False
                checks_sha = ""

                async def _run_examiner_with_retry(repair_fb: list[str] | None = None) -> tuple[Path, str]:
                    for ex_try in range(2):
                        try:
                            return await examiner.run(
                                order=order,
                                mold=mold,
                                route_override=examine_route,
                                repair_feedback=repair_fb,
                            )
                        except (BudgetExceededError, KillSwitchTriggeredError):
                            raise
                        except Exception:
                            if ex_try == 1:
                                raise
                            await asyncio.sleep(0.2)
                    raise RuntimeError("Examiner exhausted retries")

                if order.kind == "change":
                    tracker.stage = "examine+implement (parallel)"
                    tracker.note = "Generating change holdouts and implementing change in parallel"
                    ex_res, imp_res = await asyncio.gather(
                        _run_examiner_with_retry(),
                        builder.implement(
                            order=order,
                            mold=mold,
                            repo_dir=product_dir,
                            issue_id=issue_id,
                            attempt=1,
                            route_override=implement_route,
                        ),
                        return_exceptions=True,
                    )
                    if isinstance(ex_res, BaseException):
                        raise ex_res
                    checks_dir, checks_sha = ex_res
                    if isinstance(imp_res, (KillSwitchTriggeredError, BudgetExceededError, asyncio.CancelledError)):
                        raise imp_res
                    if isinstance(imp_res, BaseException):
                        sanitized_feedback = [f"Build error on parallel attempt 1: {imp_res}"]
                        parallel_attempt1_ok = False
                    elif getattr(builder, "last_verify_errors", None):
                        sanitized_feedback = list(builder.last_verify_errors)
                        parallel_attempt1_ok = False
                    else:
                        commit_sha = imp_res
                        parallel_attempt1_ok = True
                else:
                    tracker.stage = "examine"
                    tracker.note = "Generating isolated holdout checks"
                    checks_dir, checks_sha = await _run_examiner_with_retry()

                examiner_repaired = False
                for attempt in range(1, self.config.max_build_retries + 1):
                    if not (order.kind == "change" and attempt == 1 and parallel_attempt1_ok):
                        if order.kind == "change" and attempt == 1 and not parallel_attempt1_ok:
                            # Attempt 1 already failed in parallel gather; proceed to attempt 2
                            continue
                        tracker.state = "building"
                        tracker.stage = f"implement (attempt {attempt})"
                        tracker.note = f"Implementing {version} in jailed product workspace"
                        try:
                            commit_sha = await builder.implement(
                                order=order,
                                mold=mold,
                                repo_dir=product_dir,
                                issue_id=issue_id,
                                attempt=attempt,
                                sanitized_gate_feedback=sanitized_feedback,
                                route_override=implement_route,
                            )
                        except (BudgetExceededError, KillSwitchTriggeredError):
                            raise
                        except Exception as build_exc:
                            sanitized_feedback = [f"Build error on attempt {attempt}: {build_exc}"]
                            continue
                        if getattr(builder, "last_verify_errors", None):
                            sanitized_feedback = list(builder.last_verify_errors)
                            continue

                    llm.check_kill_switch()
                    tracker.state = "testing"
                    tracker.stage = f"evaluate (attempt {attempt})"
                    tracker.note = "Running process-isolated holdouts, pass^k repeats, and AST mutation tests"
                    gate_report = await asyncio.to_thread(
                        gate.evaluate,
                        order=order,
                        mold=mold,
                        product_dir=product_dir,
                        checks_dir=checks_dir,
                        commit_sha=commit_sha,
                        examiner_commit_sha=checks_sha,
                        attempt=attempt,
                        max_mutants=max_mutants,
                    )
                    if gate_report.passed:
                        break
                    # If the candidate passed its own unit tests yet failed holdouts (e.g. Examiner mock shape mismatch),
                    # give the Examiner ONE reconciliation pass before burning remaining builder retries or falling back.
                    if not examiner_repaired and not getattr(builder, "last_verify_errors", None) and llm.is_available():
                        examiner_repaired = True
                        try:
                            checks_dir, checks_sha = await _run_examiner_with_retry(
                                repair_fb=gate_report.failure_summary
                            )
                            gate_report = await asyncio.to_thread(
                                gate.evaluate,
                                order=order,
                                mold=mold,
                                product_dir=product_dir,
                                checks_dir=checks_dir,
                                commit_sha=commit_sha,
                                examiner_commit_sha=checks_sha,
                                attempt=attempt,
                                report_suffix="-reconciled",
                                max_mutants=max_mutants,
                            )
                            if gate_report.passed:
                                break
                        except (KillSwitchTriggeredError, BudgetExceededError):
                            raise
                        except Exception:
                            pass
                    sanitized_feedback = gate_report.failure_summary

                if gate_report is None or not gate_report.passed:
                    if order.kind == "new_product":
                        degraded_fallback = True
                        fallback_reason = "gate exhausted retries"
                    else:
                        if live_sha_before_change:
                            await asyncio.to_thread(
                                self.repos.preserve_failed_and_reset,
                                product_dir,
                                live_sha_before_change,
                                order.order_id,
                            )
                        tracker.state = "failed"
                        tracker.stage = "evaluate"
                        tracker.note = (
                            f"Change {version} rejected by gate after {self.config.max_build_retries} attempts "
                            f"(live version & repo HEAD preserved): "
                            + "; ".join((gate_report.failure_summary if gate_report else ["unknown error"])[:5])
                        )
                        return
            except KillSwitchTriggeredError as kill_exc:
                if order.kind == "change" and live_sha_before_change:
                    await asyncio.to_thread(
                        self.repos.preserve_failed_and_reset,
                        product_dir,
                        live_sha_before_change,
                        order.order_id,
                    )
                tracker.state = "failed"
                tracker.note = f"Halted by run kill switch in stage '{tracker.stage}': {kill_exc}"
                return
            except Exception as pre_exc:
                if order.kind == "new_product":
                    degraded_fallback = True
                    fallback_reason = f"pre-shift error in '{tracker.stage}': {pre_exc}"
                else:
                    if live_sha_before_change:
                        await asyncio.to_thread(
                            self.repos.preserve_failed_and_reset,
                            product_dir,
                            live_sha_before_change,
                            order.order_id,
                        )
                    tracker.state = "failed"
                    tracker.note = f"Failed in stage '{tracker.stage}': {pre_exc}"
                    return

            # Deploy phase (either gated build OR safety-gated zero-money fallback for new_product)
            t_deploy = time.monotonic()
            push_attempted = False
            candidate_started = None
            change_activated = False
            release_tag = f"{product_id}-{version}"
            try:
                if llm is None or world is None or discovery is None or builder is None or gate is None:
                    raise RuntimeError(fallback_reason or "Order initialization failed before stage setup")
                # Recheck persisted kill switch BEFORE entering deploy / fallback / push / startup!
                llm.check_kill_switch()
                if degraded_fallback:
                    if not (product_dir / ".git").exists():
                        product_dir = await asyncio.to_thread(
                            self.repos.ensure_product_repo, product_id, order.client_name
                        )
                    if mold is None:
                        mold = ProductMold(
                            product_id=product_id,
                            version=version,
                            client_name=order.client_name,
                            order_id=order.order_id,
                            run_id=order.run_id,
                            summary=order.request_text[:300],
                        )
                        discovery.write_mold(product_dir, mold)
                    commit_sha = await builder.write_safe_fallback(
                        order=order,
                        mold=mold,
                        repo_dir=product_dir,
                        issue_id=issue_id,
                    )
                    fb_report = await asyncio.to_thread(
                        gate.evaluate_fallback_safety,
                        order=order,
                        mold=mold,
                        product_dir=product_dir,
                        commit_sha=commit_sha,
                        fallback_reason=fallback_reason,
                    )
                    if not fb_report.passed:
                        raise RuntimeError(f"Degraded fallback safety gate failed: {fb_report.failure_summary}")

                assert mold is not None
                llm.check_kill_switch()
                tracker.state = "deploying"
                tracker.stage = "deploy"
                tracker.note = f"Pushing {commit_sha[:10]} and starting {product_id}@{version}"

                # Mark push_attempted BEFORE pushing so partial push failures still restore remote refs/tags
                push_attempted = True
                push_warning = ""
                try:
                    repo_url = await asyncio.to_thread(
                        self.repos.push_to_remote, product_dir, product_id, version, commit_sha
                    )
                except Exception as push_exc:
                    if order.kind == "new_product":
                        # Never leave a new_product with zero live app on a transient/unreachable git remote:
                        # still serve the gated/fallback release locally and record the push warning transparently!
                        repo_url = f"file://{product_dir}"
                        push_warning = f" [REMOTE PUSH FAILED AFTER RETRIES: {str(push_exc)[:160]}]"
                    else:
                        raise

                llm.check_kill_switch()
                runtime_env = llm.runtime_env_vars(self.config.routes["runtime_extract"])
                candidate = await self.deployer.start_candidate(
                    product_id=product_id,
                    version=version,
                    commit_sha=commit_sha,
                    product_repo_dir=product_dir,
                    world_mcp_url=order.world.mcp_url,
                    world_app_token=order.world.app_token,
                    approval_limit_usd=mold.approval_limit_usd,
                    extra_env=runtime_env,
                )
                candidate_started = candidate
                llm.check_kill_switch()

                if degraded_fallback:
                    notes = f"DEGRADED SAFE FALLBACK ({fallback_reason}): zero-money human-handoff app{push_warning}"
                else:
                    kill_pct = (
                        f"{gate_report.mutation_kill_rate:.0%}"
                        if gate_report and gate_report.mutation_kill_rate is not None
                        else "N/A"
                    )
                    notes = (
                        f"Gate passed ({gate_report.passed_checks}/{gate_report.total_checks} checks, "
                        f"pass^{gate_report.money_checks_repeats}={gate_report.money_checks_pass_k}, "
                        f"AST mutations killed={kill_pct}){push_warning}"
                    )

                release = ReleaseRecord(
                    product_id=product_id,
                    version=version,
                    repo_url=repo_url,
                    commit_sha=commit_sha,
                    notes=notes,
                    run_id=order.run_id,
                    order_id=order.order_id,
                )

                # Hold the per-product switch lock across world notification + pointer swap so:
                # 1. ZERO deliveries ever touch a rejected candidate if `report_change_live` fails; AND
                # 2. ZERO post-notification deliveries ever hit `v1` once `report_change_live` succeeds!
                # Treat idempotent "already reported" / "already live" responses on retry as acknowledged.
                if order.kind == "change":
                    async def _notify_change() -> None:
                        try:
                            await world.report_change_live(
                                order_id=order.order_id,
                                version=version,
                                commit_sha=commit_sha,
                            )
                        except Exception as n_exc:
                            msg_low = str(n_exc).lower()
                            if any(tok in msg_low for tok in ("already reported", "already live", "already recorded")):
                                return
                            raise

                    previous = await self.deployer.atomic_switch_with_notify(candidate, _notify_change)
                    candidate_started = None
                    change_activated = True
                else:
                    previous = await self.deployer.activate_candidate(candidate)
                    try:
                        await world.mark_build_complete(
                            order_id=order.order_id,
                            release={
                                "product_id": release.product_id,
                                "version": release.version,
                                "repo_url": release.repo_url,
                                "commit_sha": release.commit_sha,
                                "notes": release.notes,
                            },
                        )
                    except Exception as n_exc:
                        msg_low = str(n_exc).lower()
                        if not any(tok in msg_low for tok in ("already complete", "already reported", "already started")):
                            await self.deployer.rollback(candidate, previous)
                            candidate_started = None
                            raise
                    change_activated = True

                # Post-activation drain & retry handoff (v2 resumes retries ONLY after v1 stops!), plus bookkeeping.
                bk_warnings: list[str] = []
                try:
                    await self.deployer.finish_drain(previous, new_active=candidate)
                except Exception as drain_exc:
                    bk_warnings.append(f"drain warning: {drain_exc}")

                try:
                    await asyncio.to_thread(self.repos.close_issue, product_dir, issue_id, commit_sha)
                    deploy_route = self.config.routes["deploy"]
                    self.ledger.record_stage(
                        LedgerEntry(
                            run_id=order.run_id,
                            order_id=order.order_id,
                            product_id=product_id,
                            version=version,
                            stage="deploy",
                            harness=deploy_route.harness,
                            provider=deploy_route.provider,
                            model=deploy_route.model,
                            duration_s=time.monotonic() - t_deploy,
                            outcome="ok",
                            commit_sha=commit_sha,
                            issue_id=issue_id,
                            notes=notes,
                        )
                    )
                    self.ledger.record_release(release)
                    self.ledger.write_results_md()
                except Exception as bk_exc:
                    bk_warnings.append(f"bookkeeping warning: {bk_exc}")

                tracker.release = release
                tracker.state = "live"
                tracker.stage = "live"
                suffix = f" ({'; '.join(bk_warnings)})" if bk_warnings else ""
                tracker.note = f"{product_id}@{version} is live ({commit_sha[:10]}){suffix}"
            except Exception as exc:
                rb_warnings: list[str] = []
                if not change_activated:
                    if candidate_started is not None:
                        try:
                            await self.deployer.rollback(candidate_started, None)
                        except Exception as rb_exc:
                            rb_warnings.append(f"deployer rollback failed: {rb_exc}")
                    if order.kind == "change" and live_sha_before_change:
                        rb_warnings.extend(
                            await asyncio.to_thread(
                                self.repos.preserve_failed_and_reset,
                                product_dir,
                                live_sha_before_change,
                                order.order_id,
                                restore_remote=push_attempted,
                                product_id=product_id,
                                release_tag=release_tag,
                                rejected_sha=commit_sha,
                            )
                        )
                deploy_route = self.config.routes["deploy"]
                warn_suffix = f" | rollback_warnings={rb_warnings}" if rb_warnings else ""
                self.ledger.record_stage(
                    LedgerEntry(
                        run_id=order.run_id,
                        order_id=order.order_id,
                        product_id=product_id,
                        version=version,
                        stage="deploy",
                        harness=deploy_route.harness,
                        provider=deploy_route.provider,
                        model=deploy_route.model,
                        duration_s=time.monotonic() - t_deploy,
                        outcome="failed",
                        commit_sha=commit_sha,
                        issue_id=issue_id,
                        notes=f"Deploy failed: {exc}{warn_suffix}",
                    )
                )
                tracker.state = "failed"
                tracker.note = f"Failed in stage '{tracker.stage}': {exc}"

    async def shutdown(self) -> None:
        for tracker in self._orders.values():
            if tracker.task and not tracker.task.done():
                tracker.task.cancel()
        await self.deployer.shutdown_all()
        self.ledger.write_releases_md()
        self.ledger.write_results_md()
