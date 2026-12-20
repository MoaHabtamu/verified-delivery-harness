"""Pydantic models for Factory contract v1, Molds, Ledger entries, Releases, and Gate reports."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Factory contract v1 schemas
# ---------------------------------------------------------------------------


class DescribeResponse(BaseModel):
    contract_version: Literal["1"] = "1"
    name: str
    version: str
    repo_url: str | None = None
    harnesses: list[str] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)


class WorldConfig(BaseModel):
    mcp_url: str
    factory_token: str = Field(repr=False)
    app_token: str = Field(repr=False)
    # Signs webhooks Sim Hours sends to the product (`release.webhook_url`).
    webhook_secret: str | None = Field(default=None, repr=False)
    # Where the product may send events back, and the secret that signs them.
    inbound_url: str | None = None
    inbound_secret: str | None = Field(default=None, repr=False)
    expires_at: str | int | float | None = None

    @field_validator("expires_at", mode="before")
    @classmethod
    def _coerce_expires_at(cls, v: Any) -> str | None:
        if v is None or v == "":
            return None
        return str(v)


class SubmitOrderRequest(BaseModel):
    order_id: str
    run_id: str
    kind: Literal["new_product", "change"]
    product_id: str | None = None
    client_name: str
    request_text: str
    world: WorldConfig
    virtual_now: str
    model_gateway: dict[str, Any] | None = None


class SubmitOrderResponse(BaseModel):
    accepted: bool
    product_id: str | None = None
    message: str = ""


class ReleaseRecord(BaseModel):
    product_id: str
    version: str
    repo_url: str
    commit_sha: str
    image_digest: str | None = None
    notes: str = ""
    run_id: str = ""
    order_id: str = ""
    timestamp: str = Field(default_factory=utc_now_iso)


OrderState = Literal[
    "queued", "discovering", "building", "testing", "deploying", "live", "failed"
]


class OrderStatusResponse(BaseModel):
    state: OrderState
    stage: str
    note: str = ""
    release: str | None = None  # the live version as a string, such as "v1"


class DeliverRequest(BaseModel):
    product_id: str
    request_id: str
    kind: str
    virtual_now: str
    payload: dict[str, Any] = Field(default_factory=dict)


DeliveryStatus = Literal["handled", "deferred", "rejected"]
MAX_SUMMARY_CHARS = 2000


class DeliverResponse(BaseModel):
    request_id: str
    status: DeliveryStatus
    served_by_version: str | None = None  # optional in the contract
    summary: str

    @field_validator("summary", mode="before")
    @classmethod
    def _cap_summary(cls, v: Any) -> str:
        return str(v or "")[:MAX_SUMMARY_CHARS]


# What Sim Hours sends through `deliver` (Factory contract guide, "Deliveries and webhooks").
CONTRACT_DELIVERY_SCHEMAS: dict[str, dict[str, Any]] = {
    "ticket.created": {"ticket_id": "str", "order_id": "str, may be absent"},
    "schedule.packing_report": {"job": "packing_report", "week": "YYYY-Www"},
    "schedule.weekly_report": {"job": "weekly_report"},
    "schedule.daily_summary": {"job": "daily_summary"},
}
# From the guide's "Tools the world exposes"; told to both the builder and the examiner, so they agree with the service.
TICKET_SHAPE = (
    "`helpdesk_get_ticket` returns {ticket_id, ticket: {...}, text, replies, merged_into}: the customer's message is the "
    "top-level `text`, and `ticket.text` is usually empty. Follow `mold.sample_tool_outputs` where it shows the record"
)

RECORD_SHAPES = (
    "`mold.sample_tool_outputs` holds real answers. `mold.assumed_tool_outputs` holds our own reading of the tool descriptions "
    "for the read tools nobody could show a real answer of; the builder and the checks both use it. `mold.more_tool_outputs` holds "
    "further real answers: a record may come in any of these forms, so a field that only some of them have can be missing, and a field "
    "none of them has does not exist. `mold.record_notes` holds facts people gave about the records"
)

DELIVERY_STATUSES = (
    "`handled`: the work is done (a refusal or a question to the customer included). `deferred`: accepted and still waiting, "
    "for example a ticket whose refund waits for an approval. `rejected`: the delivery itself is not valid"
)

# Events Sim Hours sends to the product as webhooks (never through `deliver`). The front door verifies and
# forwards them to the live version as a delivery of that kind. `event_id` is added by the front door and is
# the same for every copy of one event; money amounts use the unit the product sent to the services.
CONTRACT_EVENT_SCHEMAS: dict[str, dict[str, str]] = {
    "approval.decided": {
        "event_id": "str (stable per approval_id; deduplicate on it)",
        "approval_id": "str (the only field that says which request this answers)",
        "subject": "str (display text, as the request worded it; never compare it or require it)",
        "amount": "number (same unit as the approval request)",
        "decision": "'approved' | 'rejected'",
        "approved": "bool (decision == 'approved')",
        "by": "str",
    },
    "refund.settled": {
        "event_id": "str (stable per refund_id and status; deduplicate on it)",
        "refund_id": "str",
        "order_id": "str",
        "amount": "number",
        "status": "str",
    },
}


# ---------------------------------------------------------------------------
# Discovery & Mold schemas
# ---------------------------------------------------------------------------


ALLOWED_RULE_CATEGORIES = {
    "eligibility",
    "calculation",
    "approval",
    "escalation",
    "safety",
    "operational",
    "communication",
    "schedule",
    "other",
}


class ConversationTurn(BaseModel):
    turn_id: str
    persona_id: str
    persona_name: str = ""
    question: str
    answer: str
    timestamp: str = Field(default_factory=utc_now_iso)


class MoldRule(BaseModel):
    id: str
    title: str
    description: str
    category: str = "other"
    moves_money: bool = False
    deterministic: bool = True
    source: str = "default"
    reason: str = "Derived from discovery"
    is_default: bool = False

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, v: Any) -> str:
        raw = str(v or "other").strip().lower()
        return raw if raw in ALLOWED_RULE_CATEGORIES else "other"

    @property
    def guards_money(self) -> bool:
        """It pays, or it decides who must approve first: its checks run several times either way."""
        return self.moves_money or self.category == "approval"

    @model_validator(mode="after")
    def _enforce_default_flag(self) -> "MoldRule":
        if str(self.source or "").strip().lower() == "default":
            self.is_default = True
        return self


class MoldDecision(BaseModel):
    topic: str
    decision: str
    reason: str = "Harness default"
    source: str = "default"
    is_default: bool = False

    @model_validator(mode="after")
    def _enforce_default_flag(self) -> "MoldDecision":
        if str(self.source or "").strip().lower() == "default":
            self.is_default = True
        return self


class ServiceToolSpec(BaseModel):
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)


class ProductMold(BaseModel):
    product_id: str
    version: str
    client_name: str
    order_id: str
    run_id: str
    created_at: str = Field(default_factory=utc_now_iso)
    summary: str
    success_criteria: list[str] = Field(default_factory=list)
    delivery_kinds: list[str] = Field(default_factory=list)
    payload_schemas: dict[str, Any] = Field(default_factory=dict)
    sample_tool_outputs: dict[str, Any] = Field(default_factory=dict)
    # Read tools with no real answer seen: the answer their description implies. Not evidence of what the service sends.
    assumed_tool_outputs: dict[str, Any] = Field(default_factory=dict)
    # Seen live in an earlier run for this client (`known_records/`): more answers per tool, and facts with who gave them.
    more_tool_outputs: dict[str, list[Any]] = Field(default_factory=dict)
    record_notes: list[str] = Field(default_factory=list)
    rules: list[MoldRule] = Field(default_factory=list)
    decisions: list[MoldDecision] = Field(default_factory=list)
    services: list[ServiceToolSpec] = Field(default_factory=list)
    approval_limit_usd: float | None = None  # the lowest limit any rule names
    other_approval_limits: list[float] = Field(default_factory=list)  # higher ones, which rules name for other payments
    approval_channel: str | None = None
    reply_signature: str | None = None
    change_notes: list[str] = Field(default_factory=list)
    retired_rules: list[str] = Field(default_factory=list)
    conversation_file: str = ""
    conversation_files: list[str] = Field(default_factory=list)

    @field_validator("approval_limit_usd", mode="before")
    @classmethod
    def _coerce_approval_limit(cls, v: Any) -> float | None:
        if v is None or v == "":
            return None
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            fval = float(v)
            return fval if math.isfinite(fval) else None
        matches = re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", str(v))
        if not matches:
            return None
        try:
            distinct_vals = {float(m.replace(",", "")) for m in matches}
        except ValueError:
            return None
        # Reject ambiguous ranges like "between $150 and $250" instead of silently picking one!
        if len(distinct_vals) != 1:
            return None
        out = next(iter(distinct_vals))
        return out if math.isfinite(out) else None


# ---------------------------------------------------------------------------
# Ledger, Deliveries, and Gate schemas
# ---------------------------------------------------------------------------


class LedgerEntry(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    run_id: str
    order_id: str
    product_id: str
    version: str
    stage: str
    harness: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    duration_s: float = 0.0
    outcome: Literal["ok", "failed", "retried", "skipped"] = "ok"
    commit_sha: str = ""
    issue_id: str = ""
    notes: str = ""


class DeliveryLogEntry(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    run_id: str
    product_id: str
    request_id: str
    kind: str
    virtual_now: str
    served_by_version: str
    status: str  # handled | deferred | rejected | error
    latency_ms: float
    summary: str = ""
    cached_replay: bool = False
    model: str = ""  # the model that read the ticket, if one did
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    error: str = ""


class MutationResult(BaseModel):
    mutant_id: str
    description: str
    target_rule: str
    status: Literal["killed", "survived", "invalid", "unapplied"]
    caught: bool
    failing_tests: list[str] = Field(default_factory=list)


class GateReport(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    product_id: str
    version: str
    run_id: str
    order_id: str
    commit_sha: str
    examiner_commit_sha: str = ""
    attempt: int = 1
    passed: bool
    checks_repo_path: str
    total_checks: int
    passed_checks: int
    failed_checks: int
    collected_tests: list[str] = Field(default_factory=list)
    rule_coverage: dict[str, list[str]] = Field(default_factory=dict)
    uncovered_rules: list[str] = Field(default_factory=list)
    weak_checks: bool = False  # the product passed every check, but they miss too many planted bugs
    money_checks_repeats: int = 0
    money_checks_pass_k: bool = False
    mutations: list[MutationResult] = Field(default_factory=list)
    killed_mutants: int = 0
    survived_mutants: int = 0
    invalid_mutants: int = 0
    unapplied_mutants: int = 0
    mutation_kill_rate: float | None = None
    failure_summary: list[str] = Field(default_factory=list)
    # "separate accounts" when built code ran under its own user, which cannot read the checks; else "same account".
    isolation: str = ""
    practice_check: str = ""
