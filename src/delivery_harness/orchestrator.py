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
import contextvars
import hashlib
import json
import logging
import os
import re
import secrets
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from delivery_harness.builder import UNIT_TESTS_FAILED, BuilderStage, uses_real_services
from delivery_harness.config import HarnessConfig
from delivery_harness.deployer import BlueGreenDeployer, NoLiveVersionError
from delivery_harness.discovery import DiscoveryStage, approval_limit_in
from delivery_harness.examiner import ExaminerStage
from delivery_harness.gate import ReleaseGate
from delivery_harness.ledger import EVENT_KINDS, RETRIED, LedgerStore
from delivery_harness.llm import BudgetExceededError, KillSwitchTriggeredError, MeteredLLMClient
from delivery_harness.models import (
    DeliverRequest,
    DeliverResponse,
    DeliveryLogEntry,
    DescribeResponse,
    GateReport,
    LedgerEntry,
    OrderState,
    OrderStatusResponse,
    ProductMold,
    ReleaseRecord,
    SubmitOrderRequest,
    utc_now_iso,
    SubmitOrderResponse,
)
from delivery_harness.practice_check import PAID_TWICE, run_practice_check
from delivery_harness.product_template.runtime_lib import ProductWorldClient, _amounts_are_cents
from delivery_harness.repo_manager import RepoManager
from delivery_harness.world_client import WorldMCPClient


# A webhook must be answered within 10 s; past this the event is accepted and finished in the background.
EVENT_ANSWER_SECONDS = 5.0
EVENT_RETRY_DELAYS = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 30.0)
REMEMBERED_EVENTS = 5000


def contract_event(event_type: str, data: dict[str, Any]) -> str:
    """The contract's name for an event the services may send under their own; the app is written for the contract's."""
    if event_type == "teamchat.decided" and data.get("approval_id"):
        return "approval.decided"
    return "refund.settled" if event_type == "payments.settled" and data.get("refund_id") else event_type


def event_key(event_type: str, event: dict[str, Any]) -> str:
    """A key that is the same for every copy of one event, whichever webhook-id carried it."""
    data = event["data"]
    event_type = contract_event(event_type, data)
    if event_type == "approval.decided" and data.get("approval_id"):
        return f"approval.decided:{data['approval_id']}"  # one decision per approval, whichever name it came under
    if event_type == "refund.settled" and data.get("refund_id"):
        return f"{event_type}:{data['refund_id']}:{data.get('status') or ''}"
    if data.get("event_id"):
        return f"{event_type}:{data['event_id']}"
    canonical = json.dumps([event.get("timestamp"), data], sort_keys=True, default=str)
    return f"{event_type}:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:24]}"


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


APPROVAL_POLL_SECONDS = 5.0
DECIDED = {"approved": "approved", "approve": "approved", "rejected": "rejected", "denied": "rejected",
           "declined": "rejected", "reject": "rejected"}
# With one of these statuses (or none) the `approved` flag is the decision; with any other, such as "open", it is only a default.
ENDED = {"", "decided", "resolved", "closed", "completed", "done"}


def _approval_record(found: Any) -> Any:
    """`teamchat_get_approval` may answer the approval itself or wrap it, as other services do: {"approval": {...}}."""
    if isinstance(found, dict) and isinstance(found.get("approval"), dict):
        return {**{k: v for k, v in found.items() if k != "approval"}, **found["approval"]}
    return found


def _approval_decision(found: Any) -> str | None:
    found = _approval_record(found)
    if not isinstance(found, dict):
        return None
    said = [str(found.get(field_name) or "").strip().lower() for field_name in ("decision", "status", "state")]
    decisions = {DECIDED[word] for word in said if word in DECIDED}
    if isinstance(found.get("approved"), bool) and (decisions or all(word in ENDED for word in said)):
        decisions.add("approved" if found["approved"] else "rejected")
    return decisions.pop() if len(decisions) == 1 else None  # an answer that contradicts itself decides nothing


def _ticket_id(req: DeliverRequest) -> str:
    return str((req.payload or {}).get("ticket_id") or "")


def _later(a: str, b: str) -> str:
    try:
        return max(a, b, key=lambda v: datetime.fromisoformat(v.replace("Z", "+00:00")))
    except (TypeError, ValueError):
        return b


def _find_approval_id(value: Any, bare: bool = False) -> str | None:
    """The approval's id in an answer; with `bare`, also one called just `id`."""
    if isinstance(value, dict):
        for key in ("approval_id", "id") if bare else ("approval_id",):
            if isinstance(value.get(key), str) and value[key]:
                return value[key]
        approval = value.get("approval")
        if isinstance(approval, dict) and isinstance(approval.get("id"), str) and approval["id"]:
            return approval["id"]
        for inner in value.values():
            found = _find_approval_id(inner, bare)
            if found:
                return found
    elif isinstance(value, list):
        for inner in value:
            found = _find_approval_id(inner, bare)
            if found:
                return found
    elif isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            return _find_approval_id(json.loads(value), bare)
        except ValueError:
            return None
    return None


def _requested_approvals(trace: Path, offset: int, pending: dict[str, dict[str, Any]]) -> int:
    """Add each approval id, with what the app asked for, since `offset` in its world-call trace; return the new offset."""
    try:
        with open(trace, "rb") as fh:
            fh.seek(offset)
            chunk = fh.read()
    except OSError:
        return offset
    end = chunk.rfind(b"\n") + 1
    for line in chunk[:end].splitlines():
        try:
            row = json.loads(line)
            if not str(row.get("tool", "")).endswith("request_approval"):
                continue
            result = row.get("result")
            result = json.loads(result) if isinstance(result, str) else result
            approval_id = _find_approval_id(result) or _find_approval_id(result, bare=True)
        except (ValueError, AttributeError):
            continue
        if approval_id:
            args = row.get("args") if isinstance(row.get("args"), dict) else {}
            asked = {"amount": args.get("amount"), "subject": args.get("subject") or args.get("text")}
            pending[approval_id] = {k: v for k, v in asked.items() if v is not None}
    return offset + end


RESERVED_HOST_SUFFIXES = (".invalid", ".example", ".test", "example.com", "example.org", "example.net")


def _synthetic_world(mcp_url: str) -> bool:
    """True when the world address cannot be a real world: not an http(s) URL, or a reserved test domain."""
    from urllib.parse import urlparse

    try:
        parsed = urlparse(mcp_url or "")
    except ValueError:
        return True
    host = (parsed.hostname or "").lower()
    return parsed.scheme not in ("http", "https") or not host or host.endswith(RESERVED_HOST_SUFFIXES)


# Deliveries have a 60 s deadline over the relay: wait this long for a new version, then answer "deferred".
HOLD_SECONDS = 15.0  # counted against the delivery deadline
HELD_FOLLOW_UP = ":after-change"
# When the relay claimed the item now being worked on (monotonic); unset for a direct call.
ARRIVED: contextvars.ContextVar[float | None] = contextvars.ContextVar("arrived", default=None)
GATE_GRACE_S = 150.0  # a gate run started within the build limit may go on this much longer
RETRY_POLL_S = 5.0  # the app retries a delivery for up to about 10 minutes after its `deferred` answer
RETRY_WATCH_S = 900.0
EVIDENCE_EVERY_S = 60.0  # how often the run records are pushed during a shift
HELD_RETRY_PAUSES_S = (2.0, 5.0, 15.0, 30.0, 60.0)  # about two minutes in all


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
        self._passed_checks: dict[str, str] = {}  # the checks commit the live version passed; "" for a safe fallback
        self._product_runs: dict[str, str] = {}
        self._product_build_locks: dict[str, asyncio.Lock] = {}
        self._run_llms: dict[str, MeteredLLMClient] = {}
        self._held: dict[tuple[str, str], asyncio.Task[None]] = {}  # by product and request id
        self._retry_watch: dict[str, asyncio.Task[None]] = {}
        self._retries_recorded: set[tuple[str, str]] = set()
        self._retry_watch_until: dict[str, float] = {}
        self._held_turns: dict[str, asyncio.Semaphore] = {}
        self._approval_pollers: dict[str, asyncio.Task[None]] = {}
        self._evidence_push: asyncio.Task[None] | None = None
        self._evidence_pushed_at = 0.0
        self._evidence_again = False

        # Events between Sim Hours and the products
        self.observed_public_url = ""  # set by the front door from a verified call
        self.latest_product_id = ""
        self.loopback_secret = secrets.token_hex(32)
        self.event_sender: Callable[..., Awaitable[Any]] | None = None  # set by the relay transport
        self._webhook_secrets: dict[str, list[str]] = {}
        self._virtual_now: dict[str, str] = {}
        self._tickets_served: dict[str, set[str]] = {}
        self._events: OrderedDict[tuple[str, str], asyncio.Task[DeliverResponse]] = OrderedDict()

    def _build_lock_for(self, product_id: str) -> asyncio.Lock:
        if product_id not in self._product_build_locks:
            self._product_build_locks[product_id] = asyncio.Lock()
        return self._product_build_locks[product_id]

    async def call_contract_tool(self, name: str, args: dict[str, Any], budget_s: float | None = None) -> dict[str, Any]:
        """Run one Factory contract v1 tool. Both transports answer through here.

        budget_s: seconds left before Sim Hours' own deadline for this call, when the transport says so."""
        result: Any
        if name == "describe":
            result = self.describe()
        elif name == "submit_order":
            result = self.submit_order(SubmitOrderRequest.model_validate(args))
        elif name == "order_status":
            result = self.order_status(str(args["order_id"]))
        elif name == "deliver":
            result = await self.deliver(
                DeliverRequest.model_validate({**args, "payload": args.get("payload") or {}}), budget_s=budget_s
            )
        else:
            raise ValueError(f"Unknown contract tool '{name}'")
        out = result.model_dump(mode="json", exclude_none=True)
        # The contract check refuses an empty optional field, such as a repo_url that is not set.
        return {k: v for k, v in out.items() if v != "" or k == "note"}

    # --- Events between Sim Hours and the products -------------------------------------------------

    def _public_base_url(self) -> str:
        if self.config.transport == "relay":
            return ""
        return self.config.public_url or self.observed_public_url

    def release_addresses(self, product_id: str) -> dict[str, Any]:
        """`webhook_url` and `endpoints` for a release record; empty over the relay."""
        base = self._public_base_url()
        if not base:
            return {}
        return {
            "webhook_url": f"{base}/webhooks/{product_id}",
            "endpoints": {"health": f"{base}/health/{product_id}"},
        }

    def webhook_secrets(self, product_id: str) -> list[str]:
        return list(self._webhook_secrets.get(product_id, ()))

    def product_health(self, product_id: str) -> tuple[int, dict[str, Any]]:
        version = self.deployer.active_version(product_id) if self.deployer.is_running(product_id) else None
        if version is None:
            return 503, {"ok": False, "product_id": product_id}
        return 200, {"ok": True, "product_id": product_id, "version": version}

    async def receive_event(
        self, *, product_id: str, webhook_id: str, event: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """Accept a verified event for a product and answer within the webhook deadline.

        A repeated `webhook_id` joins the first one. The event goes to the live version as a delivery whose
        `request_id` is the event's own key, so a copy under a new `webhook_id` also changes nothing.
        """
        event_type = event.get("type")
        if not isinstance(event_type, str) or not event_type or not isinstance(event.get("data"), dict):
            raise ValueError("event needs a string 'type' and an object 'data'")
        if product_id not in self._product_runs:
            return 404, {"ok": False, "error": "unknown_product"}

        key = (product_id, webhook_id)
        task = self._events.get(key)
        if task is None or (task.done() and (task.cancelled() or task.exception() is not None)):
            task = asyncio.create_task(self._deliver_event(product_id, event_type, event))
            # Read the exception so asyncio does not warn when nobody is waiting any more.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._events[key] = task
            self._events.move_to_end(key)
            while len(self._events) > REMEMBERED_EVENTS and next(iter(self._events.values())).done():
                self._events.popitem(last=False)

        done, _ = await asyncio.wait({task}, timeout=EVENT_ANSWER_SECONDS)
        if not done:
            return 202, {"ok": True, "status": "accepted"}
        if task.cancelled() or task.exception() is not None:
            return 503, {"ok": False, "error": "event_not_processed"}
        return 200, {"ok": True, "status": task.result().status}

    def product_for_run(self, run_id: str) -> str:
        """The product a run's events belong to: relay webhooks carry the run, not the product."""
        return next((pid for pid, rid in self._product_runs.items() if run_id and rid == run_id), self.latest_product_id)

    async def _deliver_event(self, product_id: str, event_type: str, event: dict[str, Any]) -> DeliverResponse:
        key = event_key(event_type, event)
        payload = {**event["data"], "event_id": key}
        if "decision" in payload:
            payload.setdefault("approved", str(payload["decision"]).strip().lower() == "approved")
        # Date rules use the scenario's clock. The event's own timestamp is not documented as virtual, so
        # use the latest virtual time seen for this product.
        virtual_now = self._virtual_now.get(product_id) or str(event.get("timestamp") or "")
        req = DeliverRequest(
            product_id=product_id, request_id=f"event:{key}", kind=contract_event(event_type, payload), virtual_now=virtual_now, payload=payload
        )
        for delay in EVENT_RETRY_DELAYS:
            try:
                resp = await self.deliver(req)
                if resp.served_by_version != "none":
                    return resp
            except Exception:
                pass
            await asyncio.sleep(delay)  # nothing live yet, or the app is restarting
        resp = await self.deliver(req)
        if resp.served_by_version == "none":
            raise NoLiveVersionError(f"no live version of {product_id} took the event")  # answered 503, so it is sent again
        return resp

    def _inbound_channel(self, order: SubmitOrderRequest, product_id: str) -> dict[str, str]:
        """Where the product sends its own events: Sim Hours directly, or this process over the relay."""
        if order.world.inbound_url and order.world.inbound_secret:
            return {"APP_INBOUND_URL": order.world.inbound_url, "APP_INBOUND_SECRET": order.world.inbound_secret}
        if self.event_sender is not None:
            return {
                "APP_INBOUND_URL": f"http://127.0.0.1:{self.config.port}/internal/events/{product_id}",
                "APP_INBOUND_SECRET": self.loopback_secret,
            }
        return {}

    async def send_product_event(self, *, product_id: str, event_id: str, event: dict[str, Any]) -> None:
        if self.event_sender is None:
            raise RuntimeError("no relay connection to send events on")
        await self.event_sender(
            run_id=self._product_runs.get(product_id, ""),
            event_id=event_id,
            event_type=str(event.get("type") or ""),
            data=event.get("data") or {},
        )

    def describe(self) -> DescribeResponse:
        harnesses = sorted({r.harness for r in self.config.routes.values()})
        # Name only models that can really be called: a route without a key falls back to the built-in rules.
        usable = {"deterministic"}
        if self.config.openai_api_key:
            usable.add("openai")
        if self.config.anthropic_api_key:
            usable.add("anthropic")
        models = sorted({f"{r.provider}:{r.model}" for r in self.config.routes.values() if r.provider in usable})
        return DescribeResponse(
            contract_version="1",
            name=self.config.name,
            version=self.config.version,
            repo_url=self.config.repo_url,
            harnesses=harnesses,
            models=models,
        )

    def submit_order(self, req: SubmitOrderRequest) -> SubmitOrderResponse:
        earlier = self._orders.get(req.order_id)
        if earlier is not None and earlier.order.run_id != req.run_id:
            # A new run may reuse an order id: keep the old run's order under another key and start afresh.
            self._orders[f"{req.order_id}@{earlier.order.run_id}"] = self._orders.pop(req.order_id)
        if req.order_id in self._orders:
            existing = self._orders[req.order_id]
            return SubmitOrderResponse(
                accepted=True,
                product_id=existing.product_id,
                message=f"Order {req.order_id} accepted",
            )

        if req.kind == "change":
            if not req.product_id:
                return SubmitOrderResponse(
                    accepted=False,
                    message="Change order requires product_id",
                )
            product_id = req.product_id
            next_ver = self._product_versions.get(product_id, 1) + 1
        else:
            product_id = req.product_id or f"{_slugify(req.client_name)}-{uuid.uuid4().hex[:6]}"
            next_ver = 1

        self._product_versions[product_id] = next_ver
        self._product_runs[product_id] = req.run_id
        self._virtual_now[product_id] = req.virtual_now
        self.latest_product_id = product_id
        known_secrets = self._webhook_secrets.setdefault(product_id, [])
        if req.world.webhook_secret and req.world.webhook_secret not in known_secrets:
            known_secrets.append(req.world.webhook_secret)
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
        if self.config.require_https_world and _synthetic_world(req.world.mcp_url):
            # Sim Hours' contract check sends a synthetic world ("check-mcp_url"): answer, but never call it or build.
            tracker.note = "Accepted; the world address is synthetic, so nothing is built"
            return SubmitOrderResponse(accepted=True, product_id=product_id, message=f"Order {req.order_id} accepted")
        tracker.task = asyncio.create_task(self._execute_order(tracker))

        return SubmitOrderResponse(
            accepted=True,
            product_id=product_id,
            message=f"Order {req.order_id} accepted",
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
            release=tracker.release.version if tracker.release else None,
        )

    def _change_for(self, req: DeliverRequest) -> OrderTracker | None:
        """The change order being built that this delivery already falls under, if any: the latest, if several wait.

        Every delivery Sim Hours sends after the change follows the new rule; product events (approvals,
        refund settlements) finish work the old version started, so they are not held."""
        if req.request_id.startswith("event:") or req.kind in EVENT_KINDS:
            return None
        if _ticket_id(req) in self._tickets_served.get(req.product_id, ()):
            return None  # sent again or written to again: it was opened before the change and keeps the old rules
        for tracker in reversed(list(self._orders.values())):
            if tracker.product_id != req.product_id or tracker.order.kind != "change" or self._switched(tracker):
                continue
            try:
                opened, changed = (datetime.fromisoformat(v.replace("Z", "+00:00")) for v in (req.virtual_now, tracker.order.virtual_now))
                if opened < changed:
                    continue
            except (TypeError, ValueError):
                pass
            return tracker
        return None

    async def _deliver_after(self, tracker: OrderTracker, req: DeliverRequest) -> None:
        # _switched() is also true once the change fails, so this waits for the change to end either way.
        await self._change_settled(tracker, 3600.0)
        # Its own id: Sim Hours' request_id keeps the first (deferred) answer it was given. Sim Hours will not
        # resend work it was told is deferred, so a failure here is retried (same id, so nothing runs twice).
        follow_up = req.model_copy(update={"request_id": req.request_id + HELD_FOLLOW_UP})
        turns = self._held_turns.setdefault(req.product_id, asyncio.Semaphore(4))  # all held work is freed at the same moment
        for attempt, pause in enumerate((*HELD_RETRY_PAUSES_S, None)):
            try:
                async with turns:
                    await self._deliver_now(follow_up)
                return
            except Exception as exc:
                logging.getLogger(__name__).error(
                    "held delivery %s failed (attempt %d): %s", req.request_id, attempt + 1, type(exc).__name__
                )
            if pause is None:
                logging.getLogger(__name__).error("held delivery %s given up after %d attempts", req.request_id, attempt + 1)
                return
            await asyncio.sleep(pause)

    async def _record_live(self, release: ReleaseRecord, product_dir: Path, issue_id: str, seconds: float) -> list[str]:
        """Write down that a version is live. Each record is written by itself, so one that fails does not keep the others from being written."""
        route = self.config.routes["deploy"]
        stage = LedgerEntry(
            run_id=release.run_id,
            order_id=release.order_id,
            product_id=release.product_id,
            version=release.version,
            stage="deploy",
            harness=route.harness,
            provider=route.provider,
            model=route.model,
            duration_s=seconds,
            outcome="ok",
            commit_sha=release.commit_sha,
            issue_id=issue_id,
            notes=release.notes,
        )
        steps = {
            "release record": lambda: self.ledger.record_release(release),
            "deploy row": lambda: self.ledger.record_stage(stage),
            "closing the issue": lambda: self.repos.close_issue(product_dir, issue_id, release.commit_sha),
            "RESULTS.md": self.ledger.write_results_md,
        }
        warnings: list[str] = []
        for name, step in steps.items():
            try:
                await asyncio.to_thread(step)
            except Exception as exc:
                logging.getLogger(__name__).error("%s is live, but not written down: %s (%s)", release.version, name, type(exc).__name__)
                warnings.append(f"NOT WRITTEN DOWN: {name}: {exc}")
        return warnings

    def _switched(self, tracker: OrderTracker) -> bool:
        """The new version takes traffic (the old one may still be draining), or the change ended."""
        done = tracker.state in ("live", "failed") or tracker.task is None or tracker.task.done()
        return done or self.deployer.active_version(tracker.product_id) == tracker.version

    async def _change_settled(self, tracker: OrderTracker, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not self._switched(tracker):
            if time.monotonic() > deadline:
                return False
            await asyncio.sleep(0.1)
        return True

    async def deliver(self, req: DeliverRequest, budget_s: float | None = None) -> DeliverResponse:
        t0 = time.monotonic()
        arrived = ARRIVED.get() or t0  # the recorded time starts when the relay handed it over, not when work on it began
        allowed = self.config.delivery_timeout_seconds if budget_s is None else min(self.config.delivery_timeout_seconds, budget_s)
        first = self.deployer.first_answer(req.product_id, req.request_id)
        if first is not None and (req.product_id, req.request_id) in self._held:
            self._log_held(req, first, time.monotonic() - t0, repeat=True)
            return first  # a held ticket's repeat gets the deferred answer it was first given
        if first is not None or self.deployer.is_in_flight(req.product_id, req.request_id):
            return await self._deliver_now(req, began=arrived)  # the deployer replays its first answer, or waits for it
        # A ticket opened after a change order follows the new policy, so it waits for the new version.
        tracker = self._change_for(req)
        # A short deadline leaves less to wait: hold at most a third of it.
        if tracker is not None and not await self._change_settled(tracker, min(HOLD_SECONDS, allowed / 3)):
            return self._hold(tracker, req, waited_s=time.monotonic() - arrived)
        spent = time.monotonic() - t0
        return await self._deliver_now(req, budget_s=allowed - spent, began=arrived)

    def _hold(self, tracker: OrderTracker, req: DeliverRequest, waited_s: float = 0.0) -> DeliverResponse:
        first = self.deployer.first_answer(req.product_id, req.request_id)
        if first is not None:
            if (req.product_id, req.request_id) in self._held:
                self._log_held(req, first, waited_s, repeat=True)  # a copy that waited beside the first one
            return first
        resp = DeliverResponse(
            request_id=req.request_id,
            status="deferred",
            served_by_version=None,  # optional in the contract, and no version processed it
            summary=(
                f"Held by the harness while {tracker.version} goes live; no app version processed it yet. "
                f"It is handled under the new policy as {req.request_id}{HELD_FOLLOW_UP}."
            ),
        )
        self.deployer.remember_answer(req.product_id, resp)
        if (req.product_id, req.request_id) not in self._held:
            self._held[(req.product_id, req.request_id)] = asyncio.create_task(self._deliver_after(tracker, req))
        self._log_held(req, resp, waited_s)
        return resp

    def _log_held(self, req: DeliverRequest, resp: DeliverResponse, waited_s: float, repeat: bool = False) -> None:
        try:
            self.ledger.record_delivery(
                DeliveryLogEntry(
                    run_id=self._product_runs.get(req.product_id, "unknown-run"),
                    product_id=req.product_id,
                    request_id=req.request_id,
                    kind=req.kind,
                    virtual_now=req.virtual_now,
                    served_by_version="harness-hold",
                    status=resp.status,
                    latency_ms=round(waited_s * 1000.0, 2),
                    summary=resp.summary,
                    cached_replay=repeat,
                )
            )
        except Exception:
            pass

    async def _deliver_now(self, req: DeliverRequest, budget_s: float | None = None, began: float | None = None) -> DeliverResponse:
        t0 = began or time.monotonic()  # the time recorded includes a wait for a change
        if req.virtual_now:
            # Held work is delivered with the time it was opened at, which must not turn the clock back for the events beside it.
            self._virtual_now[req.product_id] = _later(self._virtual_now.get(req.product_id, ""), req.virtual_now)
        run_id = self._product_runs.get(req.product_id, "unknown-run")
        attempt_version = self.deployer.active_version(req.product_id) or "none"
        try:
            resp, cached, usage = await self.deployer.deliver(req, budget_s=budget_s)
        except NoLiveVersionError:
            # Sim Hours' contract check delivers before anything is live: a valid answer that does nothing.
            resp = DeliverResponse(
                request_id=req.request_id,
                status="rejected",
                served_by_version="none",
                summary=f"No live version of {req.product_id}; nothing was done.",
            )
            if req.request_id.startswith("event:"):
                return resp  # not an answer Sim Hours gets: _deliver_event tries again until a version is live
            self.deployer.remember_answer(req.product_id, resp)  # the same request_id gets this answer once a version is live, too
            if any(t.product_id == req.product_id and t.task for t in self._orders.values()):  # not the contract check's, which is never built
                self.ledger.record_delivery(
                    DeliveryLogEntry(
                        run_id=run_id,
                        product_id=req.product_id,
                        request_id=req.request_id,
                        kind=req.kind,
                        virtual_now=req.virtual_now,
                        served_by_version="none",
                        status="rejected",
                        latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                        summary=resp.summary,
                    )
                )
            return resp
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
                        served_by_version=getattr(exc, "tried_version", attempt_version),  # the switch may have come while it waited
                        status="error",
                        latency_ms=round(latency_ms, 2),
                        error=str(exc)[:300],
                    )
                )
                await asyncio.to_thread(self.ledger.write_results_md)
            except Exception:
                pass
            raise

        if _ticket_id(req):
            self._tickets_served.setdefault(req.product_id, set()).add(_ticket_id(req))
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
                    model=self._reader(run_id, in_tok),
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost_usd,
                )
            )
            await asyncio.to_thread(self.ledger.write_results_md)
        except Exception:
            pass
        if resp.status == "deferred" and not cached:
            self._watch_retries(req.product_id)
        if time.monotonic() - self._evidence_pushed_at >= EVIDENCE_EVERY_S:
            self._push_evidence_soon()  # a container that is killed pushes nothing at the end
        return resp

    def _reader(self, run_id: str, tokens: int) -> str:
        """The model the live app read a ticket with, if it used one."""
        llm = self._run_llms.get(run_id)
        return llm.runtime_env_vars(self.config.routes["runtime_extract"]).get("APP_LLM_MODEL", "") if llm is not None and tokens else ""

    def _watch_retries(self, product_id: str) -> None:
        """The app may go on with a deferred delivery in the background: record how that ends and what it cost."""
        self._retry_watch_until[product_id] = time.monotonic() + RETRY_WATCH_S

        async def watch() -> None:
            while time.monotonic() < self._retry_watch_until[product_id]:
                asked_at = self._retry_watch_until[product_id]
                await asyncio.sleep(RETRY_POLL_S)
                if await self._record_retries(product_id) == 0 and asked_at == self._retry_watch_until[product_id]:
                    return

        running = self._retry_watch.get(product_id)
        if running is None or running.done():
            self._retry_watch[product_id] = asyncio.create_task(watch())

    async def _record_retries(self, product_id: str) -> int | None:
        """How many retries are still going; None if the app did not say."""
        try:
            reports, pending = await self.deployer.retry_reports(product_id)
        except Exception:
            return None
        run_id = self._product_runs.get(product_id, "unknown-run")
        for _ in range(5):  # a report may come in while the last ones are written
            if not reports:
                break
            fresh = [row for row in reports if (product_id, str(row.get("request_id"))) not in self._retries_recorded]
            written = [row for row in reports if row not in fresh]
            for row in fresh:
                try:
                    usage = row.get("usage") or {}
                    entry = DeliveryLogEntry(
                        timestamp=datetime.fromtimestamp(float(row["finished_at"]), UTC).isoformat(),
                        run_id=run_id,
                        product_id=product_id,
                        request_id=f"{row['request_id']}{RETRIED}",
                        kind=str(row["kind"]),
                        virtual_now=str(row["virtual_now"]),
                        served_by_version=str(row["served_by_version"]),
                        status=str(row["status"]),
                        latency_ms=0.0,  # RESULTS.md counts from the first answer
                        summary=str(row["summary"]),
                        model=self._reader(run_id, int(usage.get("input_tokens", 0))),
                        input_tokens=int(usage.get("input_tokens", 0)),
                        output_tokens=int(usage.get("output_tokens", 0)),
                        cost_usd=float(usage.get("cost_usd", 0.0)),
                    )
                    try:
                        self.ledger.record_delivery(entry)
                    except OSError as exc:
                        logging.getLogger(__name__).warning("the ledger cannot be written, so %s keeps a retry's result: %s", product_id, exc)
                        continue  # not confirmed: the app reports it again
                    if entry.cost_usd > 0 and run_id in self._run_llms:
                        self._run_llms[run_id].record_external_spend(entry.cost_usd, entry.input_tokens, entry.output_tokens)
                except Exception as exc:
                    logging.getLogger(__name__).warning("a background retry of %s was not recorded: %s", product_id, type(exc).__name__)
                self._retries_recorded.add((product_id, str(row.get("request_id"))))
                written.append(row)
            if not written:
                break
            if fresh:
                try:
                    await asyncio.to_thread(self.ledger.write_results_md)
                except OSError:
                    pass  # written again with the next delivery
            try:  # the app keeps each report until it is told that it is in the ledger
                reports, pending = await self.deployer.retry_reports(product_id, [str(row.get("request_id")) for row in written])
            except Exception:
                break  # told again next time; nothing is written twice
        return max(1, pending) if reports else pending  # what the app still keeps is asked for again

    def _push_evidence_soon(self) -> None:
        """Push the run records to the git remote, one push at a time; a request during a push queues one more."""
        self._evidence_pushed_at = time.monotonic()
        if self._evidence_push is not None and not self._evidence_push.done():
            self._evidence_again = True
            return

        async def push() -> None:
            while True:
                self._evidence_again = False
                try:
                    await asyncio.to_thread(self.repos.push_evidence)
                except Exception as exc:
                    logging.getLogger(__name__).warning("run records not pushed: %s", str(exc)[:200])
                if not self._evidence_again:
                    return

        self._evidence_push = asyncio.create_task(push())

    # --- Approvals when Sim Hours has no address to send approval.decided to ---------------------------

    def _start_approval_poller(self, product_id: str, order: SubmitOrderRequest) -> None:
        running = self._approval_pollers.get(product_id)
        if running is not None and not running.done():
            return
        world = WorldMCPClient(order.world.mcp_url, order.world.app_token, timeout_seconds=10.0, max_retries=1)
        self._approval_pollers[product_id] = asyncio.create_task(
            self._poll_approvals(product_id, world, self.deployer.trace_path(product_id))
        )

    async def _poll_approvals(self, product_id: str, world: Any, trace: Path, every_s: float = APPROVAL_POLL_SECONDS) -> None:
        """Without a webhook_url no approval.decided can arrive, so ask the world about each approval the app
        requested. A decision goes in exactly like a webhook (same event key, so a real webhook changes nothing)."""
        offset, pending = 0, dict[str, dict[str, Any]]()
        log = logging.getLogger(__name__)
        while True:
            await asyncio.sleep(every_s)
            offset = await asyncio.to_thread(_requested_approvals, trace, offset, pending)
            for approval_id in sorted(pending):
                try:
                    found = await world.call_tool("teamchat_get_approval", {"approval_id": approval_id}, retries=0)
                except Exception as exc:
                    log.info("approval %s not readable yet: %s", approval_id, type(exc).__name__)
                    continue
                decision = _approval_decision(found)
                if decision is None:
                    continue
                record = _approval_record(found)
                data = {**pending[approval_id], **{k: v for k, v in (record if isinstance(record, dict) else {}).items() if v is not None}, "approval_id": approval_id, "decision": decision}
                event = {"type": "approval.decided", "timestamp": self._virtual_now.get(product_id, ""), "data": data}
                try:
                    status, _ = await self.receive_event(product_id=product_id, webhook_id=f"poll:{approval_id}", event=event)
                except Exception as exc:
                    log.warning("polled approval %s not delivered: %s", approval_id, type(exc).__name__)
                    continue
                if status == 200:  # on 202 the app is still busy with it: the next round joins that try, or starts another
                    del pending[approval_id]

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

    def _app_env(self, llm: MeteredLLMClient, mold: ProductMold) -> dict[str, str]:
        env = llm.runtime_env_vars(self.config.routes["runtime_extract"])
        units = [_amounts_are_cents({"description": s.description}, (s.input_schema or {}).get("properties") or {}) for s in mold.services if ProductWorldClient._pays(s.name)]
        if uses_real_services(mold) and False not in units:  # for a payment tool whose schema the app could not read
            env["APP_AMOUNTS_IN_CENTS"] = "1"
        if mold.other_approval_limits:
            env["APP_OTHER_APPROVAL_LIMITS"] = ",".join(map(str, mold.other_approval_limits))
        return env

    def _build_limit_s(self, order: SubmitOrderRequest) -> float:
        """Longest the stages before deploy may take. A change is built during the shift, so it gets less.

        `expires_at` covers the whole run, shift included, so a build may use at most half of what is left.
        """
        limit = self.config.change_limit_s if order.kind == "change" else self.config.build_limit_s
        try:
            left = datetime.fromisoformat(str(order.world.expires_at).replace("Z", "+00:00")).timestamp() - time.time()
        except ValueError:
            return limit
        return min(limit, max(60.0, left / 2)) if left > 0 else limit  # the contract check sends a past date

    async def _keep_lower_limit(self, order: SubmitOrderRequest, product_id: str, mold: ProductMold | None) -> str:
        """A failed change leaves the old version serving: if the change lowered the approval limit, hold that version to it."""
        if order.kind != "change":
            return ""
        # Discovery may have failed before there was a mold: the order itself may state the limit.
        limit = mold.approval_limit_usd if mold is not None else approval_limit_in(order.request_text)
        if limit is None:
            return ""
        try:
            if await self.deployer.lower_approval_limit(product_id, limit):
                return f" | the live version now needs approval above ${limit:g}"
        except Exception as exc:
            return f" | the live version could not be held to the new approval limit: {type(exc).__name__}"
        return ""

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
            gated: tuple[str, GateReport] | None = None  # the last build that passed the gate, if it was sent back since

            async def _restore_gated() -> None:
                nonlocal commit_sha, gate_report
                assert gated is not None and gate is not None
                commit_sha, gate_report = gated
                await asyncio.to_thread(self.repos.preserve_failed_and_reset, product_dir, commit_sha, f"{order.order_id}-retry")
                gate.save_latest(gate_report)

            try:
                async with asyncio.timeout(self._build_limit_s(order)) as clock:
                    due = clock.when()

                    async def _evaluate(**kw: Any) -> GateReport:
                        """The gate's answer, even if the limit passes meanwhile: a build that passes is released, not thrown away."""
                        assert gate is not None and due is not None
                        clock.reschedule(due + GATE_GRACE_S)
                        report: GateReport | None = None
                        try:
                            report = await asyncio.to_thread(gate.evaluate, **kw)
                        finally:
                            if not clock.expired() and not (report is not None and report.passed):
                                clock.reschedule(due)
                        return report

                    llm = self._llm_for_order(order)
                    implement_route, examine_route = self._resolve_order_routes(llm)
                    world = WorldMCPClient(
                        order.world.mcp_url,
                        order.world.factory_token,
                        trace_path=self.config.ledger_dir / f"factory_calls-{product_id}.jsonl",
                    )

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
                                    passed_checks=self._passed_checks.get(product_id, "HEAD"),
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
                        building = asyncio.ensure_future(builder.implement(
                            order=order,
                            mold=mold,
                            repo_dir=product_dir,
                            issue_id=issue_id,
                            attempt=1,
                            route_override=implement_route,
                        ))

                        async def _examine_or_stop() -> tuple[Path, str]:
                            try:
                                return await _run_examiner_with_retry()
                            except BaseException:
                                building.cancel()  # no checks, no release: customers wait, so the change ends now
                                raise

                        ex_res, imp_res = await asyncio.gather(_examine_or_stop(), building, return_exceptions=True)
                        if isinstance(ex_res, BaseException):
                            raise ex_res
                        checks_dir, checks_sha = ex_res
                        if isinstance(imp_res, (KillSwitchTriggeredError, BudgetExceededError, asyncio.CancelledError)):
                            raise imp_res
                        if isinstance(imp_res, BaseException):
                            sanitized_feedback = [f"Build error on parallel attempt 1: {imp_res}"]
                            parallel_attempt1_ok = False
                        elif any(not e.startswith(UNIT_TESTS_FAILED) for e in getattr(builder, "last_verify_errors", None) or []):
                            sanitized_feedback = list(builder.last_verify_errors)
                            parallel_attempt1_ok = False
                        else:
                            commit_sha = imp_res
                            parallel_attempt1_ok = True
                    else:
                        tracker.stage = "examine"
                        tracker.note = "Generating isolated holdout checks"
                        checks_dir, checks_sha = await _run_examiner_with_retry()

                    practice_problems: list[str] = []

                    async def _practice_ok() -> bool:
                        """Try a build that passed the gate on the practice copy; False asks the builder for another attempt."""
                        nonlocal practice_problems, gated
                        assert gate_report is not None
                        earlier, gated = gated, (commit_sha, gate_report)  # kept even if time runs out during the check
                        if order.kind != "new_product":  # a change is built while customers wait
                            return True
                        tracker.stage = "practice check"
                        tracker.note = "Running the gated build against the client's practice services"
                        t_practice, spent_before = time.monotonic(), llm.run_spend_usd()
                        done, practice_problems = await run_practice_check(
                            self.deployer, world, mold, order.virtual_now, product_id=product_id, version=version,
                            commit_sha=commit_sha, product_repo_dir=product_dir, world_mcp_url=order.world.mcp_url,
                            world_app_token=order.world.factory_token, approval_limit_usd=mold.approval_limit_usd,
                            extra_env=self._app_env(llm, mold),
                        )
                        gate_report.practice_check = done
                        gate_report.failure_summary = practice_problems
                        pays_twice = any(p.startswith(PAID_TWICE) for p in practice_problems)
                        if pays_twice:
                            gated, gate_report.passed = earlier, False  # never released: the fallback moves no money
                        gate.save_report(gate_report)
                        app_env = self._app_env(llm, mold) if llm.is_available() else {}
                        self.ledger.record_stage(LedgerEntry(
                            run_id=order.run_id, order_id=order.order_id, product_id=product_id, version=version, stage="practice",
                            harness="practice-copy-check", provider=app_env.get("APP_LLM_PROVIDER", "deterministic"), model=app_env.get("APP_LLM_MODEL", "none"),
                            cost_usd=max(0.0, llm.run_spend_usd() - spent_before), duration_s=time.monotonic() - t_practice,
                            outcome="retried" if practice_problems else "ok", commit_sha=commit_sha, notes=done,
                        ))
                        return not practice_problems

                    out_of_budget = ""
                    examiner_repairs = 0  # two per order, or four if the checks only miss planted bugs: each could loosen a check
                    for attempt in range(1, self.config.max_build_retries + 1):
                        if gated is not None and llm.run_spend_usd() >= llm.budget_usd / 2:
                            break  # it can be released as it is: the change order and the shift need the rest
                        if attempt > 1 and llm.run_spend_usd() >= llm.budget_usd * 0.8:
                            # Whatever goes live next, or is live already, needs a model to read its tickets with.
                            out_of_budget = f"; no further attempt after {attempt - 1}, as ${llm.run_spend_usd():.2f} of ${llm.budget_usd:.2f} is spent"
                            break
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
                                # What the checks found last is still to be fixed, so the next attempt needs it too.
                                found = [f for f in sanitized_feedback or [] if not f.startswith("Build error on ")]
                                sanitized_feedback = [*found, f"Build error on attempt {attempt}: {build_exc}"]
                                continue
                        unit_errors = list(getattr(builder, "last_verify_errors", None) or [])
                        if any(not e.startswith(UNIT_TESTS_FAILED) for e in unit_errors):
                            sanitized_feedback = [f for f in sanitized_feedback or [] if not f.startswith(("Build error on ", "Syntax error in ", "Import app:app failed", UNIT_TESTS_FAILED))] + unit_errors
                            continue

                        llm.check_kill_switch()
                        practice_problems = []
                        tracker.state = "testing"
                        tracker.stage = f"evaluate (attempt {attempt})"
                        tracker.note = "Running process-isolated holdouts, pass^k repeats, and AST mutation tests"
                        gate_report = await _evaluate(
                            order=order,
                            mold=mold,
                            product_dir=product_dir,
                            checks_dir=checks_dir,
                            commit_sha=commit_sha,
                            examiner_commit_sha=checks_sha,
                            attempt=attempt,
                            max_mutants=max_mutants,
                        )
                        if gate_report.passed and unit_errors:
                            # Keep it in case nothing better comes, but a release should pass its own tests too.
                            gate_report.failure_summary = unit_errors
                            await _practice_ok()
                            sanitized_feedback = gate_report.failure_summary = unit_errors + practice_problems
                            gate.save_report(gate_report)
                            if order.kind == "change":
                                break  # customers are waiting for the new rules; the report and the notes list the failing tests
                            continue
                        if gate_report.passed and await _practice_ok():
                            break
                        # If the candidate passed its own unit tests yet failed holdouts (e.g. Examiner mock shape mismatch),
                        # give the Examiner a reconciliation pass before burning remaining builder retries or falling back.
                        # Checks that only miss too many planted bugs are mended up to twice more: a new build cannot mend them.
                        released = False
                        while (
                            not gate_report.passed and not practice_problems and not unit_errors and llm.is_available()
                            and (examiner_repairs < 2 or gate_report.weak_checks and examiner_repairs < 4)
                        ):
                            examiner_repairs += 1
                            try:
                                checks_dir, checks_sha = await _run_examiner_with_retry(
                                    repair_fb=gate.examiner_detail + gate_report.failure_summary
                                )
                                gate_report = await _evaluate(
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
                                released = gate_report.passed and await _practice_ok()
                            except (KillSwitchTriggeredError, BudgetExceededError):
                                raise
                            except Exception:
                                break
                            if not gate_report.weak_checks:
                                break
                        if released:
                            break
                        sanitized_feedback = practice_problems if gate_report.passed else unit_errors + gate_report.failure_summary

                    if gated is not None:
                        # The last build that passed the gate, even if a later attempt at what practice refused did not.
                        await _restore_gated()

                    if gate_report is None or not gate_report.passed:
                        if order.kind == "new_product":
                            degraded_fallback = True
                            fallback_reason = "gate exhausted retries" + out_of_budget + (f"; {practice_problems[0]}" if practice_problems else "")
                        else:
                            if live_sha_before_change:
                                await asyncio.to_thread(
                                    self.repos.preserve_failed_and_reset,
                                    product_dir,
                                    live_sha_before_change,
                                    order.order_id,
                                )
                            lowered = await self._keep_lower_limit(order, product_id, mold)
                            tracker.state = "failed"
                            tracker.stage = "evaluate"
                            tracker.note = (
                                f"Change {version} rejected by gate after {attempt - bool(out_of_budget)} attempts "
                                f"(live version & repo HEAD preserved): "
                                + "; ".join((gate_report.failure_summary if gate_report else sanitized_feedback or ["unknown error"])[:5])
                                + out_of_budget
                                + lowered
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
                lowered = await self._keep_lower_limit(order, product_id, mold)
                tracker.state = "failed"
                tracker.note = f"Halted by run kill switch in stage '{tracker.stage}': {kill_exc}{lowered}"
                return
            except Exception as pre_exc:
                if isinstance(pre_exc, TimeoutError) and not str(pre_exc):
                    pre_exc = RuntimeError(f"build time limit of {self._build_limit_s(order) / 60:.0f} min reached")
                if gated is not None:
                    # Out of time or budget while improving a build that had passed the gate: release that build.
                    await _restore_gated()
                elif order.kind == "new_product":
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
                    lowered = await self._keep_lower_limit(order, product_id, mold)
                    tracker.state = "failed"
                    tracker.note = f"Failed in stage '{tracker.stage}': {pre_exc}{lowered}"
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
                    if not (product_dir / ".harness" / "issues" / f"ISSUE-{issue_id}.json").exists():
                        # Stopped before planning: the fallback's commit still has to name an issue that exists.
                        issue_id = self.repos.create_issue(
                            product_dir, title=f"{order.kind}: {order.client_name} {version} (safe fallback)",
                            body=f"Order: {order.order_id}\nRun: {order.run_id}\n\n{fallback_reason}\n",
                            labels=[order.kind, version], run_id=order.run_id, order_id=order.order_id,
                        ).issue_id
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
                    tried = [
                        s for s in self.ledger.load_stages()
                        if (s.run_id, s.order_id, s.stage) == (order.run_id, order.order_id, "implement") and s.model != "safe-degraded-fallback"
                    ]
                    if tried:
                        self.ledger.record_routing_change(
                            timestamp=utc_now_iso(), stage="implement", previous=tried[-1].model, new="safe-degraded-fallback",
                            reason=fallback_reason[:200],
                            measured_effect=(
                                f"before: {len(tried)} builds, {sum(s.duration_s for s in tried):.0f} s, "
                                f"${sum(s.cost_usd for s in tried):.2f}, none released; after: released at no model cost, hands every request to a person"
                            ),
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
                runtime_env = {**self._app_env(llm, mold), **self._inbound_channel(order, product_id)}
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
                    missed = [m.mutant_id for m in gate_report.mutations if m.status == "survived"] if gate_report else []
                    if missed:
                        notes += f" Planted bugs the checks did not catch: {', '.join(missed)}."
                    if gate_report and gate_report.failure_summary:
                        left = "; ".join(" ".join(p.split()) for p in gate_report.failure_summary)
                        notes += f" RELEASED WITH PROBLEMS LEFT: {left[:300]}"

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
                # 2. no delivery reaches `v1` once `report_change_live` has succeeded, except one that has waited
                #    CUTOVER_WAIT_S for this lock: the version live at that moment answers it.
                # Treat idempotent "already reported" / "already live" responses on retry as acknowledged.
                if order.kind == "change":
                    async def _notify_change() -> None:
                        try:
                            await world.report_change_live(
                                order_id=order.order_id,
                                version=version,
                                commit_sha=commit_sha,
                                endpoints=self.release_addresses(product_id).get("endpoints"),
                            )
                        except Exception as n_exc:
                            msg_low = str(n_exc).lower()
                            if any(tok in msg_low for tok in ("already reported", "already live", "already recorded")):
                                return
                            raise

                    previous = await self.deployer.atomic_switch_with_notify(candidate, _notify_change)
                    release.timestamp = utc_now_iso()  # the moment it began to serve, not when the record was prepared
                    candidate_started = None
                    change_activated = True
                else:
                    if self.config.review_before_live:
                        go_file = self.config.state_dir / f"go-{order.order_id}"
                        tracker.note = f"Built and healthy; waiting for a person to create {go_file}. {notes}"
                        while not go_file.exists():
                            await asyncio.sleep(1.0)
                    previous = await self.deployer.activate_candidate(candidate)
                    release.timestamp = utc_now_iso()
                    try:
                        await world.mark_build_complete(
                            order_id=order.order_id,
                            release={
                                "product_id": release.product_id,
                                "version": release.version,
                                "commit_sha": release.commit_sha,
                                "repo_url": release.repo_url,  # dropped unless it is https
                                "notes": release.notes,
                                **self.release_addresses(product_id),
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

                self._passed_checks[product_id] = gate_report.examiner_commit_sha if gate_report and not degraded_fallback else ""
                bk_warnings += await self._record_live(release, product_dir, issue_id, time.monotonic() - t_deploy)

                tracker.release = release
                tracker.state = "live"
                tracker.stage = "live"
                if self.config.transport != "relay" and not self._public_base_url():
                    if order.world.webhook_secret:
                        bk_warnings.append("no public https address, so no webhook_url was sent: polling approvals instead")
                    self._start_approval_poller(product_id, order)
                self._push_evidence_soon()  # in the background: the shift does not wait on git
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
                lowered = await self._keep_lower_limit(order, product_id, mold)
                tracker.state = "failed"
                tracker.note = f"Failed in stage '{tracker.stage}': {exc}{lowered}"

    async def shutdown(self) -> None:
        for tracker in self._orders.values():
            if tracker.task and not tracker.task.done():
                tracker.task.cancel()
        for event_task in self._events.values():
            event_task.cancel()
        for task in self._held.values():
            task.cancel()
        for task in self._approval_pollers.values():
            task.cancel()
        for product_id, task in self._retry_watch.items():
            if not task.done():
                task.cancel()
                await self._record_retries(product_id)
        await self.deployer.shutdown_all()
        self.ledger.write_releases_md()
        self.ledger.write_results_md()
        if self._evidence_push is not None:
            await asyncio.gather(self._evidence_push, return_exceptions=True)
        for push in (self.repos.push_evidence, self.repos.push_checks):
            try:
                await asyncio.to_thread(push)
            except Exception as exc:
                logging.getLogger(__name__).warning("run records not pushed: %s", str(exc)[:200])
