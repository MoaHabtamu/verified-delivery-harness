"""Run a build that passed the gate against the client's practice services before it goes live.

The gate's world is one the examiner made up from the tool list. The practice copy is the client's own, so it is
the place to find a field, channel or unit the mock accepted and the real service refuses. Only refusals of that
kind and errors in the product's own code count: whether a practice ticket was decided correctly is the gate's question, not this one's.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any

from delivery_harness.models import ProductMold
from delivery_harness.product_template.runtime_lib import MONEY_TOOL_KEYWORDS, unwrap_world_result
from delivery_harness.world_client import WorldMCPClient, WorldToolError

MAX_TICKETS = 3
CHECK_LIMIT_S = 90.0
RESET_LIMIT_S = 15.0
# A call that can never work as written, as opposed to one the service declined on its merits.
BAD_CALL = re.compile(
    r"invalid_arg|invalid_input|invalid_param|unknown field|unexpected (field|key|argument)|unrecogni[sz]ed|additional propert|"
    r"(field|argument|property|parameter)\b.{0,60}\brequired|required (field|argument|property|parameter)|missing (field|argument)|must be (a|an|one of|integer|string|number)|channel_unknown|tool_unknown|unknown_tool|"
    r"status_unknown|validation|-32602",
    re.IGNORECASE,
)
CLOSED = re.compile(r"tool_not_allowed|phase_closed", re.IGNORECASE)


def _ticket_ids(obj: Any) -> list[str]:
    if isinstance(obj, dict):
        own = next((v for k in ("ticket_id", "id") if isinstance(v := obj.get(k), str) and v), None)
        if own:
            return [own]  # what lies inside is the ticket's customer or order
        obj = list(obj.values())
    return list(dict.fromkeys(i for item in obj for i in _ticket_ids(item))) if isinstance(obj, list) else []


SEARCH_WORDS = ("order", "box", "refund", "late", "e")  # real records differ by client, and some services refuse an empty search


async def search_practice(world: WorldMCPClient, name: str, schema: dict[str, Any]) -> Any:
    """Search the practice copy with everyday words until one finds a record; the last answer if none does."""
    answer: Any = None
    fields = schema.get("required") or []
    tries = [{field: word for field in fields} for word in SEARCH_WORDS] if fields else [{}]
    if not fields:  # a search word may be optional, and nothing found without one
        tries += [{field: word} for field in ("query", "q", "text") if field in (schema.get("properties") or {}) for word in SEARCH_WORDS]
    refused: WorldToolError | None = None
    for args in tries:
        try:
            answer = await world.call_tool(name, args)
        except WorldToolError as exc:
            if exc.tool_name != name:  # the service cannot be reached: more words will not help
                raise
            refused = exc
            continue
        if _has_records(answer):
            break
    if answer is None and refused is not None:
        raise refused
    return answer


def _has_records(obj: Any) -> bool:
    if isinstance(obj, dict):
        return any(_has_records(value) for value in obj.values())
    return isinstance(obj, list) and any(isinstance(item, dict) for item in obj)


async def practice_deliveries(world: WorldMCPClient, mold: ProductMold, virtual_now: str) -> list[dict[str, Any]]:
    """Tickets the practice help desk can list, and every scheduled job the product handles."""
    out: list[dict[str, Any]] = []
    if "ticket.created" in mold.delivery_kinds:
        ids: list[str] = []
        for tool in await world.list_tools():
            name = str(tool.get("name") or "")
            if not re.search(r"ticket|helpdesk", name) or not re.search(r"(^|_)(search|list|find)(_|$)", name):
                continue
            try:
                ids += _ticket_ids(await search_practice(world, name, tool.get("inputSchema") or {}))
            except Exception:
                continue
        out += [{"kind": "ticket.created", "payload": {"ticket_id": t}} for t in dict.fromkeys(ids)][:MAX_TICKETS]
    try:
        year, week, _ = datetime.fromisoformat(virtual_now.replace("Z", "+00:00")).isocalendar()
    except ValueError:
        return out
    for kind in mold.delivery_kinds:
        if kind.startswith("schedule."):
            out.append({"kind": kind, "payload": {"job": kind.removeprefix("schedule."), "week": f"{year}-W{week:02d}"}})
    return out


def bad_calls(trace_lines: list[str]) -> list[str]:
    """One line per kind of call the practice services could not accept as written."""
    problems: dict[str, str] = {}
    for line in trace_lines:
        try:
            row = json.loads(line)
            result = json.loads(row["result"])
        except (ValueError, KeyError, TypeError):
            continue  # a long answer is cut in the trace, and a refusal is never long
        text = " ".join(str(c.get("text") or "") for c in result.get("content") or [] if isinstance(c, dict))
        if result.get("isError"):
            refused: str | None = text
        else:
            try:
                refused = unwrap_world_result(result.get("structuredContent") or json.loads(text))[1]
            except ValueError:
                continue
        if refused and BAD_CALL.search(refused) and not CLOSED.search(refused):
            fields = ", ".join(sorted(row.get("args") or {}))
            problems.setdefault(
                f"{row['tool']}:{refused[:80]}",
                f"The client's practice service refused {row['tool']} (fields sent: {fields}): {refused[:300]}",
            )
    return list(problems.values())


# What a payment says besides whom or what it is for: a second one is a second one, whatever its amount.
NOT_THE_TARGET = re.compile(r"^(text|reason|note|message|memo|total|value|currency)$|amount|_(usd|cents|dollars)$", re.IGNORECASE)
PAID_TWICE = "The same ticket or job sent again was paid twice."  # a build that does this is not released


def paid_again(first: list[str], repeats: list[str]) -> list[str]:
    """Payments, approval requests and reports that a ticket or job sent again under a new request_id caused a second time."""

    def made(lines: list[str]) -> list[tuple[str, str, str, bool]]:
        out: list[tuple[str, str, str, bool]] = []
        for line in lines:
            try:
                row = json.loads(line)
                args = dict(row.get("args") or {})
            except (ValueError, TypeError):
                continue
            key = str(args.pop("idempotency_key", "") or "")
            if not key or not any(word in row["tool"].lower() for word in (*MONEY_TOOL_KEYWORDS, "request_approval", "report")):
                continue
            what = json.dumps({k: v for k, v in args.items() if not NOT_THE_TARGET.search(k)}, sort_keys=True)
            out.append((row["tool"], what, key, not _refused(row.get("result"))))
        return out

    before = made(first)
    again = [
        tool for tool, what, key, worked in made(repeats)
        if worked and any(t == tool and w == what and done for t, w, _, done in before) and not any(t == tool and k == key for t, _, k, _ in before)
    ]
    return [
        (f"{PAID_TWICE} " if any(w in tool.lower() for w in MONEY_TOOL_KEYWORDS) and "request_approval" not in tool.lower() else "")
        + f"The same ticket or job sent again under a new request_id made the app call {tool} a second time with a new idempotency_key. "
        "Build that key from the ticket, the order and the action, or the job and its week, never from request_id."
        for tool in dict.fromkeys(again)
    ]


def _refused(result: Any) -> bool:
    try:
        answer = json.loads(result)
        text = " ".join(str(c.get("text") or "") for c in answer.get("content") or [] if isinstance(c, dict))
        return bool(answer.get("isError") or unwrap_world_result(answer.get("structuredContent") or json.loads(text))[1])
    except (ValueError, TypeError, AttributeError):
        return False  # a long answer is cut in the trace, and a refusal is never long


async def run_practice_check(
    deployer: Any, world: WorldMCPClient, mold: ProductMold, virtual_now: str, **candidate: Any
) -> tuple[str, list[str]]:
    """Returns (what was done, problems for the builder). Never raises: a closed practice copy must not cost a build."""
    ran, not_reset = False, ""
    try:
        async with asyncio.timeout(CHECK_LIMIT_S):
            deliveries = await practice_deliveries(world, mold, virtual_now)
            if not deliveries:
                return "skipped: the practice copy lists no tickets and the product has no scheduled job", []
            ran = True
            statuses, trace, raised, repeats = await deployer.practice_run(deliveries, virtual_now=virtual_now, **candidate)
    except TimeoutError:
        return f"stopped after {CHECK_LIMIT_S:.0f} s", []
    except Exception as exc:
        return f"not possible: {type(exc).__name__}: {str(exc)[:160]}", []
    finally:
        if ran:
            try:
                await asyncio.wait_for(world.practice_reset(), RESET_LIMIT_S)
            except Exception as exc:  # what the run found still counts
                not_reset = f"; the practice copy could not be reset: {type(exc).__name__}"
    broken = [f"On the practice copy, {d['kind']} ended in {s}" for d, s in zip(deliveries, statuses) if s not in ("handled", "deferred", "rejected")]
    problems = bad_calls(trace) + paid_again(trace, repeats)
    if problems:  # a refused call also raises in the app; say it once
        raised = [line for line in raised if not re.search(r"Tool \w+ error", line)]
    problems += raised or ([] if problems else list(dict.fromkeys(broken)))
    served = ", ".join(f"{d['kind']} {s}" for d, s in zip(deliveries, statuses))
    return f"{len(trace)} calls to the practice copy ({served}), {len(problems)} problems for the builder{not_reset}", problems
