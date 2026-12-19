"""Unified LLM client with OpenAI/Anthropic/Model-Gateway routing, retries, exact prefix pricing, and budget kill switch."""

from __future__ import annotations

import asyncio
import contextvars
from contextlib import closing, contextmanager
import json
import math
import os
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

import httpx

from delivery_harness.config import HarnessConfig, StageRoute


class SharedBudgetLedger:
    """Authoritative SQLite WAL budget ledger shared across build stages and live runtime extractors.

    Provides cross-process atomic lease reservations, tight-budget serialization, adaptive gateway
    cost-multiplier tracking, and a persisted run kill switch.
    """

    STALE_LEASE_SECONDS = 600.0

    def __init__(self, db_path: Path, budget_usd: float) -> None:
        self.db_path = str(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db(budget_usd)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        return conn

    def _init_db(self, budget_usd: float) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS budget_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    cap_usd REAL NOT NULL,
                    spent_usd REAL NOT NULL DEFAULT 0.0,
                    reserved_usd REAL NOT NULL DEFAULT 0.0,
                    cost_multiplier REAL NOT NULL DEFAULT 1.5,
                    min_observed_cost REAL NOT NULL DEFAULT 0.0,
                    killed INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS budget_leases (
                    lease_id TEXT PRIMARY KEY,
                    amount_usd REAL NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(budget_state)").fetchall()}
            if "cost_multiplier" not in cols:
                conn.execute("ALTER TABLE budget_state ADD COLUMN cost_multiplier REAL NOT NULL DEFAULT 1.5")
            if "min_observed_cost" not in cols:
                conn.execute("ALTER TABLE budget_state ADD COLUMN min_observed_cost REAL NOT NULL DEFAULT 0.0")
            if "killed" not in cols:
                conn.execute("ALTER TABLE budget_state ADD COLUMN killed INTEGER NOT NULL DEFAULT 0")
            row = conn.execute("SELECT cap_usd FROM budget_state WHERE id = 1").fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO budget_state (id, cap_usd, spent_usd, reserved_usd, cost_multiplier, min_observed_cost, killed) "
                    "VALUES (1, ?, 0.0, 0.0, 1.5, 0.0, 0)",
                    (float(budget_usd),),
                )
            else:
                new_cap = min(float(row[0]), float(budget_usd))
                conn.execute("UPDATE budget_state SET cap_usd = ? WHERE id = 1", (new_cap,))
            conn.execute("COMMIT")

    @classmethod
    def _prune_and_sync_leases(cls, conn: sqlite3.Connection) -> tuple[int, float]:
        cutoff = time.time() - cls.STALE_LEASE_SECONDS
        conn.execute("DELETE FROM budget_leases WHERE created_at < ?", (cutoff,))
        cnt, total_res = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount_usd), 0.0) FROM budget_leases"
        ).fetchone()
        total_res_f = float(total_res or 0.0)
        conn.execute("UPDATE budget_state SET reserved_usd = ? WHERE id = 1", (total_res_f,))
        return int(cnt or 0), total_res_f

    def update_cap(self, budget_usd: float) -> float:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT cap_usd FROM budget_state WHERE id = 1").fetchone()
            new_cap = min(float(row[0]), float(budget_usd)) if row else float(budget_usd)
            conn.execute("UPDATE budget_state SET cap_usd = ? WHERE id = 1", (new_cap,))
            conn.execute("COMMIT")
            return new_cap

    def trigger_kill_switch(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE budget_state SET killed = 1 WHERE id = 1")
            conn.execute("COMMIT")

    def is_killed(self) -> bool:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT killed FROM budget_state WHERE id = 1").fetchone()
            return bool(row and int(row[0]) != 0)

    def snapshot(self) -> tuple[float, float, float]:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT cap_usd, spent_usd, reserved_usd FROM budget_state WHERE id = 1").fetchone()
            return (float(row[0]), float(row[1]), float(row[2])) if row else (0.0, 0.0, 0.0)

    def state_details(self) -> tuple[float, float, float, float, bool]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT cap_usd, spent_usd, reserved_usd, cost_multiplier, killed FROM budget_state WHERE id = 1"
            ).fetchone()
            if not row:
                return 0.0, 0.0, 0.0, 1.5, True
            return float(row[0]), float(row[1]), float(row[2]), float(row[3]), bool(int(row[4]) != 0)

    def try_acquire_lease(
        self,
        lease_id: str,
        raw_est_usd: float,
        *,
        min_res_usd: float = 0.001,
    ) -> tuple[str, float, float, float, float, float]:
        """Atomically try to acquire a budget lease across processes.

        Returns `(status, reserved_amount, cap, spent, reserved, cost_multiplier)` where `status` is one of:
        - `"ok"`: lease acquired
        - `"wait"`: tight budget with another in-flight lease active; caller should sleep briefly and retry
        - `"exceeded"`: insufficient remaining budget
        - `"killed"`: run kill switch is active
        """
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            active_leases, reserved = self._prune_and_sync_leases(conn)
            row = conn.execute(
                "SELECT cap_usd, spent_usd, cost_multiplier, min_observed_cost, killed FROM budget_state WHERE id = 1"
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return "exceeded", 0.0, 0.0, 0.0, 0.0, 1.5
            cap, spent, mult, min_obs, killed = (
                float(row[0]),
                float(row[1]),
                max(1.5, float(row[2])),
                max(0.0, float(row[3])),
                int(row[4]),
            )
            if killed != 0:
                conn.execute("COMMIT")
                return "killed", 0.0, cap, spent, reserved, mult
            floor_obs = min(min_obs, 0.05) if min_obs > 0.0 else 0.0
            res_amt = max(min_res_usd, float(raw_est_usd) * mult, floor_obs)
            remaining = cap - spent - reserved
            # Serialize cross-process calls whenever remaining headroom is tight (< max(4x reservation, $0.25))
            if active_leases > 0 and (remaining < max(res_amt * 4.0, 0.25) or cap <= 0.50):
                conn.execute("COMMIT")
                return "wait", res_amt, cap, spent, reserved, mult
            if spent + reserved + res_amt > cap + 1e-12:
                conn.execute("COMMIT")
                return "exceeded", res_amt, cap, spent, reserved, mult
            conn.execute(
                "INSERT OR REPLACE INTO budget_leases (lease_id, amount_usd, created_at) VALUES (?, ?, ?)",
                (lease_id, res_amt, time.time()),
            )
            _, new_res = self._prune_and_sync_leases(conn)
            conn.execute("COMMIT")
            return "ok", res_amt, cap, spent, new_res, mult

    def adjust_lease(self, lease_id: str, new_amount_usd: float) -> bool:
        """Adjust an existing lease amount (e.g. when model failover swaps to a pricier model)."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            _, reserved = self._prune_and_sync_leases(conn)
            row = conn.execute("SELECT cap_usd, spent_usd, killed FROM budget_state WHERE id = 1").fetchone()
            cur_row = conn.execute("SELECT amount_usd FROM budget_leases WHERE lease_id = ?", (lease_id,)).fetchone()
            if row is None or cur_row is None or int(row[2]) != 0:
                conn.execute("COMMIT")
                return False
            cap, spent = float(row[0]), float(row[1])
            old_amt = float(cur_row[0])
            new_amt = max(0.0, float(new_amount_usd))
            delta = new_amt - old_amt
            if delta > 0 and spent + reserved + delta > cap + 1e-12:
                conn.execute("COMMIT")
                return False
            conn.execute("UPDATE budget_leases SET amount_usd = ? WHERE lease_id = ?", (new_amt, lease_id))
            self._prune_and_sync_leases(conn)
            conn.execute("COMMIT")
            return True

    def settle_lease(
        self,
        lease_id: str,
        actual_cost: float,
        *,
        raw_est_usd: float | None = None,
        actual_tok_est_usd: float | None = None,
    ) -> float:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM budget_leases WHERE lease_id = ?", (lease_id,))
            self._prune_and_sync_leases(conn)
            actual = max(0.0, float(actual_cost))
            row = conn.execute("SELECT cost_multiplier, min_observed_cost FROM budget_state WHERE id = 1").fetchone()
            cur_mult = max(1.5, float(row[0])) if row else 1.5
            prev_min_obs = float(row[1]) if row else 0.0
            new_min_obs = actual if (actual > 0.0 and (prev_min_obs <= 0.0 or actual < prev_min_obs)) else prev_min_obs
            denoms = [d for d in (raw_est_usd, actual_tok_est_usd) if d is not None and d > 1e-9]
            if denoms and actual > 0.0:
                denom = min(denoms)
                if actual > denom:
                    cur_mult = max(cur_mult, min(actual / denom, 100.0))
            conn.execute(
                "UPDATE budget_state SET spent_usd = spent_usd + ?, cost_multiplier = ?, min_observed_cost = ? WHERE id = 1",
                (actual, cur_mult, new_min_obs),
            )
            spent = float(conn.execute("SELECT spent_usd FROM budget_state WHERE id = 1").fetchone()[0])
            conn.execute("COMMIT")
            return spent

    def refresh_lease(self, lease_id: str) -> None:
        """Extend lease timestamp across multi-attempt gateway retries so active calls are never pruned early."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE budget_leases SET created_at = ? WHERE lease_id = ?", (time.time(), lease_id))
            conn.execute("COMMIT")

    def release_lease(self, lease_id: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM budget_leases WHERE lease_id = ?", (lease_id,))
            self._prune_and_sync_leases(conn)
            conn.execute("COMMIT")


# Approximate USD per 1M tokens (input, output) when gateway does not return exact cost
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-5-nano": (0.10, 0.40),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "o4-mini": (1.10, 4.40),
    "o3-mini": (1.10, 4.40),
    "o3": (2.00, 8.00),
    "o1": (15.00, 60.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-3-7-sonnet": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-opus-4-5": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "gpt-5.6-sol": (5.00, 30.00),
    "gpt-6-sol": (2.00, 10.00),
    "gpt-6.1-sol": (2.00, 10.00),
    "gpt-6.2-sol": (2.00, 10.00),
    "glm-5.3-flash": (0.05, 0.20),
    "glm-5.3": (0.07, 1.40),
    "deepseek-v4.1-flash": (0.04, 0.55),
}


def code_tokens(model: str) -> int:
    """Output allowance for one generated file. Current models spend part of it on hidden reasoning.

    Others may refuse to be asked for more than they can write (gpt-4o: 16384).
    """
    return 24000 if re.match(r"(claude-(opus|sonnet)-[4-9]|gpt-[5-9])", model.rsplit("/", 1)[-1]) else 16000


def reasoning_effort(setting: str, model: str) -> str:
    """`low`, or per model: `low,deepseek=none` (some models refuse `none`, others spend the whole answer thinking)."""
    default, chosen = "", ""
    for part in filter(None, (p.strip() for p in setting.split(","))):
        name, sep, effort = part.partition("=")
        if not sep:
            default = name
        elif name.strip().lower() in model.lower():
            chosen = effort.strip()
    return chosen or default


async def _within(seconds: float, call: Any) -> httpx.Response:
    """A limit on the whole call. httpx limits only the wait for the next byte, and some gateways send filler while they work."""
    try:
        async with asyncio.timeout(seconds):
            return await call
    except TimeoutError as exc:
        raise httpx.ReadTimeout(f"no answer within {seconds:.0f} s") from exc


def _raise_for_status(r: httpx.Response) -> None:
    """As httpx does, but with the gateway's own words, which say what was wrong with the request."""
    if r.status_code >= 400:
        raise httpx.HTTPStatusError(f"HTTP {r.status_code} from the model gateway: {r.text[:300]}", request=r.request, response=r)


class BudgetExceededError(RuntimeError):
    """Raised when a run exceeds its configured USD budget."""


class KillSwitchTriggeredError(RuntimeError):
    """Raised when a run's kill switch has been activated."""


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_s: float
    model: str
    provider: str
    finish_reason: str = ""


# Only a message that says the model itself is missing or unknown (not e.g. "max_tokens too large for model").
MODEL_MISSING = re.compile(
    r"\bmodel\b[^.]{0,80}\b(not found|does not exist|doesn't exist|unknown|not supported|unsupported|invalid model)"
    r"|\b(unknown|invalid|unsupported) model\b"
    r"|not (allowed|authorized|permitted) to (access|use) (this |the )?model|(no|not have) access to (this |the )?model",
    re.IGNORECASE,
)


def _billed_cost(usage: dict[str, Any], data: dict[str, Any]) -> float | None:
    """What the gateway says it charged: `cost_usd` (sandbox) or `usage.cost` (OpenRouter)."""
    for value in (usage.get("cost_usd"), data.get("cost_usd"), usage.get("cost")):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _listed(model: str) -> bool:
    """Whether the price table names this model."""
    name = model.rsplit("/", 1)[-1].replace(".", "-")
    return any(name.startswith(prefix.replace(".", "-")) for prefix in MODEL_PRICING_PER_1M)


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Match longest model prefix first so gpt-4o-mini never matches gpt-4o. Conservative default for unknown models."""
    if model.endswith(":free"):
        return 0.0
    # A gateway may name it "openai/gpt-4o-mini", or "anthropic/claude-opus-5.5" with a dot.
    model = model.rsplit("/", 1)[-1].replace(".", "-")
    for prefix in sorted(MODEL_PRICING_PER_1M, key=len, reverse=True):
        if model.startswith(prefix.replace(".", "-")):
            pin, pout = MODEL_PRICING_PER_1M[prefix]
            return (input_tokens * pin + output_tokens * pout) / 1_000_000.0
    # Conservative unknown-model default ($15/$60 per 1M) so unknown gateway models never under-reserve
    return (input_tokens * 15.0 + output_tokens * 60.0) / 1_000_000.0


def _price_gap(model: str, default: str) -> float:
    """How far a model's price is from the default's. One with no known price comes last: it would spend the budget on paper."""
    return abs(math.log(max(estimate_cost(model, 1000, 1000), 1e-9) / estimate_cost(default, 1000, 1000))) if _listed(model) else math.inf


def _fast_order(model: str, default: str) -> tuple[bool, bool, float]:
    """For the live app's extractor, which has 6 s: a known price first, then no hidden reasoning, then a price near the default's."""
    gap = _price_gap(model, default)
    return gap == math.inf, bool(re.match(r"^(o[1-9]|gpt-[5-9])", model.rsplit("/", 1)[-1])), gap


def build_openai_chat_url(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/chat/completions"):
        return clean
    if clean.endswith("/v1") or "/v1/" in clean:
        return f"{clean}/chat/completions"
    return f"{clean}/v1/chat/completions"


def build_anthropic_messages_url(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/messages"):
        return clean
    if clean.endswith("/v1") or "/v1/" in clean:
        return f"{clean}/messages"
    return f"{clean}/v1/messages"


def extract_json_object(text: str) -> Any:
    """Robustly extract a JSON object/array from an LLM response (fenced or raw)."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text)
    for block in fenced:
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            continue
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"Could not parse JSON from model response: {text[:300]}")


def extract_python_code(text: str) -> str:
    """Extract Python source code from a fenced markdown block or raw text (safely handling truncated fences)."""
    stripped = text.strip()
    blocks = re.findall(r"```(?:python|py)?\s*\n([\s\S]*?)```", stripped)
    if blocks:
        # Pick the longest code block
        return max(blocks, key=len).strip() + "\n"
    # Handle truncated response that opened ```python without a closing ```
    open_match = re.match(r"^```(?:python|py)?\s*\n([\s\S]*)$", stripped)
    if open_match:
        return open_match.group(1).strip() + "\n"
    return stripped + "\n"


EDIT_ANSWER = (
    "Answer with edits to the current file, not with the file. One block per edit, in this exact form:\n"
    "<<<<<<< FIND\n(whole lines copied exactly from the current file, enough of them to occur only once)\n=======\n"
    "(the lines that take their place; none to delete them)\n>>>>>>> REPLACE\n"
    "To add code, find a line next to its place and repeat it in the replacement. Edits apply in order. Output only the blocks."
)
_EDIT_BLOCK = re.compile(r"^<{5,} *(?:FIND|SEARCH)[^\n]*\n(.*?)^={5,}[ \t]*\n(.*?)^>{5,} *REPLACE", re.M | re.S)


def is_edit_answer(text: str) -> bool:
    return re.search(r"^<{5,} *(?:FIND|SEARCH)", text, re.M) is not None


def edits_by_file(answer: str) -> dict[str, str]:
    """The parts of an answer that edits several files, by the name in the `### FILE <name>` line above each."""
    parts = re.split(r"^#{2,4} *FILE:? *`?([\w./-]+)`?[ \t]*$", answer, flags=re.M)
    found: dict[str, str] = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        found[name] = found.get(name, "") + body
    return {name: body for name, body in found.items() if body.strip()}


def apply_edits(current: str, answer: str) -> str | None:
    """`current` with the answer's edits, or None unless every one of them is complete and fits exactly one place."""
    blocks = _EDIT_BLOCK.findall(answer)
    if not blocks or len(blocks) != len(re.findall(r"^<{5,} *(?:FIND|SEARCH)", answer, re.M)):
        return None
    text = current.rstrip("\n") + "\n"
    for find, replacement in blocks:
        if not find.strip() or ("\n" + text).count("\n" + find) != 1 or re.search(r"^(?:={5,}|<{5,}|>{5,})[ \t]*$", replacement, re.M):
            return None  # a marker left in the replacement: the answer mixed up its blocks
        text = ("\n" + text).replace("\n" + find, "\n" + replacement)[1:]
    return text


class MeteredLLMClient:
    """Routes completion requests to OpenAI-compatible or Anthropic-compatible endpoints.

    Honors per-order model_gateway overrides (from Sim Hours submit_order), retries 429/5xx,
    never falls back to public internet endpoints when sandbox URLs are configured, and enforces
    per-run USD budget and kill switch guiderails.
    """

    def __init__(
        self,
        config: HarnessConfig,
        model_gateway: dict[str, Any] | None = None,
        budget_usd: float | None = None,
        max_retries: int = 3,
        budget_db_path: Path | None = None,
    ) -> None:
        self.config = config
        self.gateway: dict[str, Any] = dict(model_gateway or {})
        self.max_retries = max_retries
        self.budget_usd = self._compute_budget(budget_usd)
        self.budget_db_path = budget_db_path or (config.state_dir / f"budget_{id(self)}.sqlite")
        self._budget_ledger = SharedBudgetLedger(self.budget_db_path, self.budget_usd)
        self.spent_usd: float = 0.0
        self._reserved_usd: float = 0.0
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.killed: bool = False
        self._budget_lock = asyncio.Lock()
        self._stage_spend_var: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar(
            f"llm_stage_spend_{id(self)}", default=None
        )
        self._discovered_openai_model: str | None = None
        self._discovered_openai_fast_model: str | None = None
        self._discovered_anthropic_model: str | None = None
        self._discovered_anthropic_fast_model: str | None = None
        self._model_overrides: dict[tuple[str, str], str] = {}
        self._answered: set[str] = set()  # providers that have answered a call
        self._refused: set[str] = set()  # providers that only ever refused: the other one is used instead
        self.http_timeout_seconds: float = float(os.getenv("HARNESS_LLM_TIMEOUT_SECONDS", "300.0") or "300.0")

    def _compute_budget(self, explicit_budget: float | None = None) -> float:
        caps = [float(self.config.budget_usd)]
        gw_budget = self.gateway.get("budget_usd")
        if gw_budget is not None:
            try:
                caps.append(float(gw_budget))
            except (TypeError, ValueError):
                pass
        if explicit_budget is not None:
            caps.append(float(explicit_budget))
        return min(caps)

    def update_gateway(self, model_gateway: dict[str, Any] | None) -> None:
        if not model_gateway:
            return
        self.gateway.update(model_gateway)
        self.budget_usd = self._budget_ledger.update_cap(self._compute_budget())

    def trigger_kill_switch(self) -> None:
        self.killed = True
        self._budget_ledger.trigger_kill_switch()

    def check_kill_switch(self) -> None:
        """Raise KillSwitchTriggeredError if the in-memory or persisted run kill switch is active."""
        if self.killed or self._budget_ledger.is_killed():
            self.killed = True
            raise KillSwitchTriggeredError("Run kill switch is active")

    @contextmanager
    def track_stage_spend(self) -> Iterator[list[float]]:
        """Track exact USD debits made by the current async task/stage (isolated from parallel stages & deliveries)."""
        spends: list[float] = []
        token = self._stage_spend_var.set(spends)
        try:
            yield spends
        finally:
            self._stage_spend_var.reset(token)

    def _record_stage_debit(self, amount_usd: float) -> None:
        bucket = self._stage_spend_var.get()
        if bucket is not None and amount_usd > 0.0:
            bucket.append(float(amount_usd))

    def run_spend_usd(self) -> float:
        """Spent so far in this run by the build stages and the running app together."""
        return self._budget_ledger.state_details()[1]

    def remaining_budget_usd(self) -> float:
        cap, spent, reserved = self._budget_ledger.snapshot()
        self.spent_usd = spent
        self._reserved_usd = reserved
        return max(0.0, cap - spent - reserved)

    def _raw_estimate(self, model: str, system: str, user: str, max_tokens: int) -> float:
        est_in = max(100, (len(system) + len(user)) // 4)
        est_out = max(100, max_tokens)
        return estimate_cost(model, est_in, est_out)

    @staticmethod
    def _models_url(base_url: str) -> str:
        clean = base_url.rstrip("/")
        for suffix in ("/chat/completions", "/messages"):
            if clean.endswith(suffix):
                clean = clean[: -len(suffix)].rstrip("/")
        return f"{clean}/models" if clean.endswith("/v1") or "/v1/" in clean else f"{clean}/v1/models"

    async def _listed(self, provider: str, base_url: str, api_key: str) -> list[str]:
        """The models the provider says it has; none if it does not say."""
        headers = {"Authorization": f"Bearer {api_key}"}
        if provider == "anthropic":
            headers |= {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(self._models_url(base_url), headers=headers)
                r.raise_for_status()
                return [i for item in r.json().get("data") or [] if (i := str(item.get("id", "")).strip())]
        except Exception:
            return []

    async def _discover_openai_model(self, base_url: str, api_key: str, *, prefer_fast: bool = False) -> str | None:
        if prefer_fast and self._discovered_openai_fast_model:
            return self._discovered_openai_fast_model
        if not prefer_fast and self._discovered_openai_model:
            return self._discovered_openai_model
        url = self._models_url(base_url)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
                r.raise_for_status()
                items = r.json().get("data") or []
                non_embed = [
                    str(item.get("id", "")).strip()
                    for item in items
                    if str(item.get("id", "")).strip()
                    and not any(k in str(item.get("id", "")).lower() for k in ("embed", "whisper", "tts", "dall-e", "moderation", "realtime", "audio", "image", "transcribe"))
                ]
                fast_ids = [m for m in non_embed if any(k in m.lower() for k in ("mini", "nano", "haiku", "flash"))]
                fast_ids.sort(key=lambda m: _fast_order(m, self.config.default_openai_fast_model))
                if prefer_fast:
                    chosen = fast_ids[0] if fast_ids else (non_embed[0] if non_embed else "")
                    if chosen:
                        self._discovered_openai_fast_model = chosen
                        return chosen
                else:
                    full = [m for m in non_embed if m not in fast_ids]  # a build stage wants a full-size model
                    full.sort(key=lambda m: _price_gap(m, self.config.default_openai_model))
                    chosen = (full or non_embed or [str(items[0].get("id", "")).strip() if items else ""])[0]
                    if chosen:
                        self._discovered_openai_model = chosen
                        if fast_ids:
                            self._discovered_openai_fast_model = fast_ids[0]
                        return chosen
        except Exception:
            return None
        return None

    async def _discover_anthropic_model(self, base_url: str, api_key: str, *, prefer_fast: bool = False) -> str | None:
        if prefer_fast and self._discovered_anthropic_fast_model:
            return self._discovered_anthropic_fast_model
        if not prefer_fast and self._discovered_anthropic_model:
            return self._discovered_anthropic_model
        url = self._models_url(base_url)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(
                    url,
                    headers={
                        "x-api-key": api_key,
                        "Authorization": f"Bearer {api_key}",
                        "anthropic-version": "2023-06-01",
                    },
                )
                r.raise_for_status()
                items = r.json().get("data") or []
                ids = [str(item.get("id", "")).strip() for item in items if str(item.get("id", "")).strip()]
                claude_ids = [i for i in ids if "claude" in i.lower()]
                pool = claude_ids or ids
                fast_ids = sorted((i for i in pool if "haiku" in i.lower()), key=lambda i: _fast_order(i, self.config.default_anthropic_fast_model))
                if prefer_fast:
                    chosen = fast_ids[0] if fast_ids else (pool[0] if pool else "")
                    if chosen:
                        self._discovered_anthropic_fast_model = chosen
                        return chosen
                else:
                    full = sorted((i for i in pool if i not in fast_ids), key=lambda i: _price_gap(i, self.config.default_anthropic_model))
                    chosen = (full or pool or [""])[0]
                    if chosen:
                        self._discovered_anthropic_model = chosen
                        if fast_ids:
                            self._discovered_anthropic_fast_model = fast_ids[0]
                        return chosen
        except Exception:
            return None
        return None

    def record_external_spend(self, cost_usd: float, input_tokens: int = 0, output_tokens: int = 0) -> None:
        """Sync token counters (runtime extractor debits shared SQLite budget DB directly when configured)."""
        self.total_input_tokens += max(0, int(input_tokens))
        self.total_output_tokens += max(0, int(output_tokens))
        _, spent, _ = self._budget_ledger.snapshot()
        self.spent_usd = spent

    def _resolve_endpoint(self, provider: str) -> tuple[str, str]:
        """The provider's address and key, or two empty strings if it has none or refuses this key or its models."""
        return ("", "") if provider in self._refused else self._endpoint(provider)

    def _endpoint(self, provider: str) -> tuple[str, str]:
        gw_key = str(self.gateway.get("api_key") or self.gateway.get("token") or self.gateway.get("key") or "").strip()
        gw_oai_key = str(self.gateway.get("openai_api_key") or "").strip()
        gw_ant_key = str(self.gateway.get("anthropic_api_key") or "").strip()
        gw_generic_base = str(self.gateway.get("base_url") or self.gateway.get("url") or "").strip()
        gw_oai = str(self.gateway.get("openai_base_url") or self.gateway.get("openai_url") or "").strip()
        gw_ant = str(self.gateway.get("anthropic_base_url") or self.gateway.get("anthropic_url") or "").strip()
        if gw_generic_base and not gw_oai and not gw_ant:
            if "anthropic" in gw_generic_base.lower():
                gw_ant = gw_generic_base
            else:
                gw_oai = gw_generic_base
        gateway_active = bool(gw_key or gw_oai_key or gw_ant_key or gw_oai or gw_ant or self.config.sandbox_model_mode)

        if provider == "anthropic":
            base = (gw_ant or self.config.anthropic_base_url).rstrip("/")
            if gateway_active:
                if not base:
                    return "", ""
                key = gw_ant_key or gw_key or self.config.anthropic_api_key or self.config.model_api_key
                return base, key
            return (base or "https://api.anthropic.com"), self.config.anthropic_api_key

        base = (gw_oai or self.config.openai_base_url).rstrip("/")
        if gateway_active:
            if not base:
                return "", ""
            key = gw_oai_key or gw_key or self.config.openai_api_key or self.config.model_api_key
            return base, key
        return (base or "https://api.openai.com/v1"), self.config.openai_api_key

    def _fallback_model_for(self, provider: str, original_model: str) -> str:
        is_fast = any(k in original_model.lower() for k in ("mini", "haiku", "nano", "flash"))
        if provider == "anthropic":
            return self.config.default_anthropic_fast_model if is_fast else self.config.default_anthropic_model
        return self.config.default_openai_fast_model if is_fast else self.config.default_openai_model

    def is_available(self, provider: str | None = None) -> bool:
        if provider:
            base, key = self._resolve_endpoint(provider)
            return bool(base and key)
        oai_b, oai_k = self._resolve_endpoint("openai")
        ant_b, ant_k = self._resolve_endpoint("anthropic")
        return bool((oai_b and oai_k) or (ant_b and ant_k))

    def runtime_env_vars(self, route: StageRoute) -> dict[str, str]:
        """Return narrow model env vars for a deployed product app (matching resolved provider & model)."""
        provider = route.provider
        model = route.model
        base, key = self._resolve_endpoint(provider)
        if not (base and key):
            alt = "openai" if provider == "anthropic" else "anthropic"
            alt_base, alt_key = self._resolve_endpoint(alt)
            if alt_base and alt_key:
                provider, base, key = alt, alt_base, alt_key
                model = self._fallback_model_for(provider, model)

        # Preserve fast-model tier for runtime extraction; only apply discovered fast model if discovered
        is_fast_route = any(k in model.lower() for k in ("mini", "haiku", "nano", "flash"))
        if provider == "openai":
            if is_fast_route and self._discovered_openai_fast_model:
                model = self._discovered_openai_fast_model
            elif not is_fast_route and self._discovered_openai_model:
                model = self._discovered_openai_model
        elif provider == "anthropic":
            if is_fast_route and self._discovered_anthropic_fast_model:
                model = self._discovered_anthropic_fast_model
            elif not is_fast_route and self._discovered_anthropic_model:
                model = self._discovered_anthropic_model

        env: dict[str, str] = {
            "APP_LLM_PROVIDER": provider,
            "APP_LLM_MODEL": model,
            "APP_BUDGET_USD": f"{self.remaining_budget_usd():.4f}",
            "APP_BUDGET_DB": str(self.budget_db_path),
        }
        if effort := reasoning_effort(self.config.reasoning_effort, model):
            env["APP_LLM_REASONING_EFFORT"] = effort
        if provider == "anthropic" and base and key:
            env["APP_ANTHROPIC_BASE_URL"] = base
            env["APP_ANTHROPIC_API_KEY"] = key
        elif provider == "openai" and base and key:
            env["APP_OPENAI_BASE_URL"] = base
            env["APP_OPENAI_API_KEY"] = key
        return env

    async def complete(
        self,
        *,
        route: StageRoute,
        system: str,
        user: str,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        json_mode: bool = False,
    ) -> LLMResponse:
        provider = route.provider
        model = route.model
        base_url, api_key = self._resolve_endpoint(provider)
        if not (base_url and api_key):
            alt = "openai" if provider == "anthropic" else "anthropic"
            alt_base, alt_key = self._resolve_endpoint(alt)
            if alt_base and alt_key:
                provider, base_url, api_key = alt, alt_base, alt_key
                model = self._fallback_model_for(provider, route.model)

        if not (base_url and api_key):
            raise RuntimeError(
                "No LLM provider endpoint+key configured (check SIMHOURS_MODEL_* or OPENAI_API_KEY/ANTHROPIC_API_KEY)"
            )

        # Reuse cached discovered model ID for this (provider, requested_model) to avoid repeated 404 round-trips
        requested_model = model
        model = self._model_overrides.get((provider, requested_model), requested_model)

        call = {"system": system, "user": user, "temperature": temperature, "max_tokens": max_tokens, "json_mode": json_mode}
        try:
            done = await self._complete_impl(
                provider=provider, model=model, requested_model=requested_model, base_url=base_url, api_key=api_key, **call
            )
        except (httpx.HTTPStatusError, httpx.ConnectError) as exc:
            # This provider will not answer, even after retries and a look for another model: ask the other one, if there is one.
            alt = "openai" if provider == "anthropic" else "anthropic"
            alt_base, alt_key = self._resolve_endpoint(alt)
            if not (alt_base and alt_key):
                raise
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 0
            if status in (400, 401, 403, 404, 422) and provider not in self._answered:
                self._refused.add(provider)  # the key or the models, not a passing fault; the live app goes to the other one too
            requested = self._fallback_model_for(alt, model)
            done = await self._complete_impl(
                provider=alt, model=self._model_overrides.get((alt, requested), requested), requested_model=requested,
                base_url=alt_base, api_key=alt_key, **call,
            )
            provider = alt
        self._answered.add(provider)
        return done

    async def _complete_impl(
        self,
        *,
        provider: str,
        model: str,
        requested_model: str = "",
        base_url: str,
        api_key: str,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> LLMResponse:
        if self.killed or self._budget_ledger.is_killed():
            raise KillSwitchTriggeredError("Run kill switch is active")

        effective_max_tokens = max_tokens
        raw_est = self._raw_estimate(model, system, user, effective_max_tokens)
        lease_id = f"build_{uuid.uuid4().hex}"
        # A parallel examine+implement waits for the other call to finish, which can take minutes.
        wait_deadline = time.monotonic() + self.http_timeout_seconds + 30.0
        effective_res = 0.0

        while True:
            status, res_amt, cap, spent, reserved, mult = self._budget_ledger.try_acquire_lease(
                lease_id, raw_est, min_res_usd=0.001
            )
            self.spent_usd = spent
            self._reserved_usd = reserved
            if status == "killed":
                raise KillSwitchTriggeredError("Run kill switch is active")
            if status == "ok":
                effective_res = res_amt
                break
            if status == "wait":
                if time.monotonic() < wait_deadline:
                    await asyncio.sleep(0.03)
                    continue
                raise BudgetExceededError(
                    f"Timed out waiting for tight-budget lease: spent+reserved ${spent + reserved:.4f}, cap ${cap:.4f}"
                )
            # status == "exceeded": ask for a shorter answer if what is left (> $0.05) still pays for one at the rate seen so far.
            remaining = cap - spent - reserved
            if reserved == 0.0 and remaining > 0.05:
                est_in = max(100, (len(system) + len(user)) // 4)
                in_cost = estimate_cost(model, est_in, 0) * mult
                out_unit = max(1e-9, (estimate_cost(model, 0, 1000) * mult) / 1000.0)
                affordable_out = int((remaining - in_cost) / out_unit)
                if in_cost < remaining and affordable_out >= 64 and affordable_out < effective_max_tokens:
                    effective_max_tokens = affordable_out
                    raw_est = self._raw_estimate(model, system, user, effective_max_tokens)
                    continue
            raise BudgetExceededError(
                f"Run budget exceeded on atomic reservation: spent+reserved ${spent + reserved:.4f}, need ${res_amt:.4f}, cap ${cap:.4f}"
            )

        t0 = time.monotonic()
        last_exc: Exception | None = None
        resp: dict[str, Any] | None = None
        discovered_retry = False
        timeout_count = 0
        prior_timeout_cost = 0.0
        lease_active = True
        orig_requested = requested_model or model

        async def _acquire_retry_lease(new_lease_id: str, req_raw_est: float) -> float:
            retry_deadline = time.monotonic() + 30.0
            while True:
                st, r_amt, c_val, sp_val, res_val, _ = self._budget_ledger.try_acquire_lease(
                    new_lease_id, req_raw_est, min_res_usd=0.001
                )
                self.spent_usd = sp_val
                self._reserved_usd = res_val
                if st == "killed":
                    raise KillSwitchTriggeredError("Run kill switch is active")
                if st == "ok":
                    return r_amt
                if st == "wait" and time.monotonic() < retry_deadline:
                    await asyncio.sleep(0.03)
                    continue
                raise BudgetExceededError(
                    f"Run budget exceeded before timeout retry: spent+reserved ${sp_val + res_val:.4f}, need ${r_amt:.4f}, cap ${c_val:.4f}"
                )

        try:
            for attempt in range(self.max_retries + 1):
                if attempt > 0:
                    self.check_kill_switch()
                    if lease_active:
                        self._budget_ledger.refresh_lease(lease_id)
                try:
                    if provider == "anthropic":
                        resp = await self._call_anthropic(
                            base_url=base_url,
                            api_key=api_key,
                            model=model,
                            system=system,
                            user=user,
                            temperature=temperature,
                            max_tokens=effective_max_tokens,
                        )
                    else:
                        resp = await self._call_openai(
                            base_url=base_url,
                            api_key=api_key,
                            model=model,
                            system=system,
                            user=user,
                            temperature=temperature,
                            max_tokens=effective_max_tokens,
                            json_mode=json_mode,
                        )
                    break
                except httpx.HTTPStatusError as exc:
                    last_exc = exc
                    status_code = exc.response.status_code
                    if status_code in (400, 422) and json_mode and re.search(r"response_format|json_object|json[ _]mode", exc.response.text, re.IGNORECASE):
                        json_mode = False  # the prompts ask for JSON as well
                        continue
                    is_model_err, listed = False, list[str]()
                    if status_code == 404:
                        is_model_err = True
                    elif status_code in (400, 401, 403, 422):
                        try:
                            body_json = exc.response.json()
                            err_obj = body_json.get("error") or {}
                            # Gateways (LiteLLM, FastAPI) often answer {"detail": "..."} or a bare message.
                            said = str(body_json.get("detail") or (err_obj.get("message") if isinstance(err_obj, dict) else err_obj) or "")
                            if MODEL_MISSING.search(said):
                                is_model_err = True
                            if isinstance(err_obj, dict) and not is_model_err:
                                err_code = str(err_obj.get("code") or "").lower()
                                err_param = str(err_obj.get("param") or "").lower()
                                err_type = str(err_obj.get("type") or "").lower()
                                # Strictly match structured model-not-found errors (never free-text substrings)
                                is_model_err = (
                                    err_code == "model_not_found"
                                    or err_param == "model"
                                    or (provider == "anthropic" and err_type == "not_found_error")
                                )
                        except Exception:
                            is_model_err = False
                    if status_code in (400, 403) and not is_model_err and not discovered_retry:
                        listed = await self._listed(provider, base_url, api_key)
                        is_model_err = bool(listed) and model not in listed  # it may refuse such a model in any words
                    if is_model_err and not discovered_retry:
                        discovered_retry = True
                        is_fast_req = any(k in model.lower() for k in ("mini", "haiku", "nano", "flash"))
                        listed = listed or await self._listed(provider, base_url, api_key)
                        same = next((i for i in listed if i.endswith(f"/{model}")), None)  # a gateway's name for it, `openai/gpt-4o`
                        alt_model = same or (
                            await self._discover_anthropic_model(base_url, api_key, prefer_fast=is_fast_req)
                            if provider == "anthropic"
                            else await self._discover_openai_model(base_url, api_key, prefer_fast=is_fast_req)
                        )
                        if alt_model and alt_model != model:
                            _, _, _, cur_mult, _ = self._budget_ledger.state_details()
                            new_raw = self._raw_estimate(alt_model, system, user, effective_max_tokens)
                            new_est = max(0.001, new_raw * cur_mult)
                            if not self._budget_ledger.adjust_lease(lease_id, new_est):
                                raise BudgetExceededError(
                                    f"Model failover to {alt_model} exceeds remaining budget"
                                )
                            raw_est = new_raw
                            effective_res = new_est
                            model = alt_model
                            self._model_overrides[(provider, orig_requested)] = alt_model
                            continue
                    if status_code == 400 and effective_max_tokens > 8192 and re.search(r"max_(completion_|output_)?tokens", exc.response.text):
                        effective_max_tokens = 8192  # an older model that cannot write as much as was asked for
                        continue
                    if status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                        # A rate limit is counted per minute, so a quick retry only uses up the attempts.
                        await asyncio.sleep(min((3.0 if status_code == 429 else 0.6) * (2**attempt), 12.0))
                        spare = self._fallback_model_for(provider, model)
                        if status_code == 429 and attempt == self.max_retries - 1 and spare != model:
                            # Still rate limited: make the last try with the default model, for this call only.
                            spare_raw = self._raw_estimate(spare, system, user, effective_max_tokens)
                            spare_est = max(0.001, spare_raw * self._budget_ledger.state_details()[3])
                            if self._budget_ledger.adjust_lease(lease_id, spare_est):
                                raw_est, effective_res, model = spare_raw, spare_est, spare
                        continue
                    raise
                except httpx.TimeoutException as exc:
                    last_exc = exc
                    timeout_count += 1
                    est_billed = max(0.001, raw_est * 0.5) if raw_est else 0.0  # a free model costs nothing
                    # Debit the timed-out attempt's conservative estimate IMMEDIATELY and acquire a fresh
                    # budget lease before sending attempt #2 so timeout retries can never breach the run cap!
                    async with self._budget_lock:
                        if lease_active:
                            self.spent_usd = self._budget_ledger.settle_lease(
                                lease_id,
                                est_billed,
                                raw_est_usd=raw_est,
                            )
                            _, _, self._reserved_usd = self._budget_ledger.snapshot()
                            lease_active = False
                    self._record_stage_debit(est_billed)
                    prior_timeout_cost += est_billed
                    # Cap timeout retries at 1 retry (2 total attempts) so a slow gateway cannot quadruple spend
                    if timeout_count <= 1 and attempt < self.max_retries:
                        await asyncio.sleep(min(0.6 * (2**attempt), 4.0))
                        self.check_kill_switch()
                        lease_id = f"build_{uuid.uuid4().hex}"
                        effective_res = await _acquire_retry_lease(lease_id, raw_est)
                        lease_active = True
                        continue
                    raise
                except httpx.TransportError as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(0.6 * (2**attempt), 8.0))
                        continue
                    raise

            if resp is None:
                raise RuntimeError(f"LLM completion failed: {last_exc}")

            duration = time.monotonic() - t0
            actual_tok_est = estimate_cost(model, resp["input_tokens"], resp["output_tokens"])
            attempt_cost = float(resp["cost_usd"]) if resp.get("cost_usd") is not None else actual_tok_est
            async with self._budget_lock:
                self.spent_usd = self._budget_ledger.settle_lease(
                    lease_id,
                    attempt_cost,
                    raw_est_usd=raw_est,
                    actual_tok_est_usd=actual_tok_est,
                )
                lease_active = False
                _, _, self._reserved_usd = self._budget_ledger.snapshot()
                self.total_input_tokens += resp["input_tokens"]
                self.total_output_tokens += resp["output_tokens"]
            self._record_stage_debit(attempt_cost)
            cost = attempt_cost + prior_timeout_cost
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError) and lease_active:
                # Cut off by a time limit: the gateway still bills the call, so count it as a timed-out one.
                est_billed = max(0.001, raw_est * 0.5) if raw_est else 0.0  # a free model costs nothing
                self._budget_ledger.settle_lease(lease_id, est_billed, raw_est_usd=raw_est)
                self._record_stage_debit(est_billed)
                lease_active = False
            async with self._budget_lock:
                if lease_active:
                    self._budget_ledger.release_lease(lease_id)
                    lease_active = False
                _, self.spent_usd, self._reserved_usd = self._budget_ledger.snapshot()
            raise

        return LLMResponse(
            text=resp["text"],
            input_tokens=resp["input_tokens"],
            output_tokens=resp["output_tokens"],
            cost_usd=cost,
            duration_s=duration,
            model=model,
            provider=provider,
            finish_reason=str(resp.get("finish_reason") or ""),
        )

    async def _call_openai(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> dict[str, Any]:
        url = build_openai_chat_url(base_url)
        is_reasoning = bool(re.match(r"^(o[1-9]|gpt-[5-9])", model.rsplit("/", 1)[-1]))
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if is_reasoning:
            payload["max_completion_tokens"] = max_tokens
        else:
            payload["temperature"] = temperature
            payload["max_tokens"] = max_tokens
        if effort := reasoning_effort(self.config.reasoning_effort, model):
            payload["reasoning"] = {"effort": effort}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(self.http_timeout_seconds, connect=30.0)) as client:
            r = await _within(self.http_timeout_seconds, client.post(url, json=payload, headers=headers))
            _raise_for_status(r)
            data = r.json()
        if not data.get("choices") and data.get("error"):
            # OpenRouter reports a failed upstream model this way, with HTTP 200.
            raise httpx.RemoteProtocolError(f"gateway error: {str(data['error'])[:200]}")
        choice = (data.get("choices") or [{}])[0]
        text = choice.get("message", {}).get("content") or ""
        usage = data.get("usage") or {}
        raw_cost = _billed_cost(usage, data)
        return {
            "text": text,
            "input_tokens": int(usage.get("prompt_tokens", 0)),
            "output_tokens": int(usage.get("completion_tokens", 0)),
            "cost_usd": raw_cost,
            "finish_reason": str(choice.get("finish_reason") or ""),
        }

    async def _call_anthropic(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        url = build_anthropic_messages_url(base_url)
        # Omit `temperature` on Anthropic Messages API for broad compatibility with current Claude models
        payload = {
            "model": model,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "max_tokens": max_tokens,
        }
        headers = {
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(self.http_timeout_seconds, connect=30.0)) as client:
            r = await _within(self.http_timeout_seconds, client.post(url, json=payload, headers=headers))
            _raise_for_status(r)
            data = r.json()
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage = data.get("usage") or {}
        raw_cost = _billed_cost(usage, data)
        return {
            "text": text,
            "input_tokens": int(usage.get("input_tokens", 0)),
            "output_tokens": int(usage.get("output_tokens", 0)),
            "cost_usd": raw_cost,
            "finish_reason": str(data.get("stop_reason") or ""),
        }
