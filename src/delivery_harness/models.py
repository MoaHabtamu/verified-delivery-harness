"""Pydantic models for Factory contract v1, Molds, Ledger entries, Releases, and Gate reports."""

from __future__ import annotations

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
    repo_url: str
    harnesses: list[str]
    models: list[str]


class WorldConfig(BaseModel):
    mcp_url: str
    factory_token: str
    app_token: str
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
    product_id: str
    message: str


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
    release: ReleaseRecord | None = None


class DeliverRequest(BaseModel):
    product_id: str
    request_id: str
    kind: str
    virtual_now: str
    payload: dict[str, Any] = Field(default_factory=dict)


DeliveryStatus = Literal["handled", "deferred", "rejected"]


class DeliverResponse(BaseModel):
    request_id: str
    status: DeliveryStatus
    served_by_version: str
    summary: str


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
    source: str = "request_text"
    reason: str = "Derived from discovery"
    is_default: bool = False

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, v: Any) -> str:
        raw = str(v or "other").strip().lower()
        return raw if raw in ALLOWED_RULE_CATEGORIES else "other"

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
    rules: list[MoldRule] = Field(default_factory=list)
    decisions: list[MoldDecision] = Field(default_factory=list)
    services: list[ServiceToolSpec] = Field(default_factory=list)
    approval_limit_usd: float | None = None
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
            return float(v)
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
        return next(iter(distinct_vals))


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
    money_checks_repeats: int = 0
    money_checks_pass_k: bool = False
    mutations: list[MutationResult] = Field(default_factory=list)
    killed_mutants: int = 0
    survived_mutants: int = 0
    invalid_mutants: int = 0
    unapplied_mutants: int = 0
    mutation_kill_rate: float | None = None
    failure_summary: list[str] = Field(default_factory=list)
