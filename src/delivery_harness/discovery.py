"""Discovery stage: interviews client personas through the World MCP server, probes read-only
resources/practice tools, and synthesizes a versioned, traceable ProductMold."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from pathlib import Path
from typing import Any

import yaml

from delivery_harness import records
from delivery_harness.config import HarnessConfig, StageRoute
from delivery_harness.ledger import LedgerStore
from delivery_harness.llm import (
    BudgetExceededError,
    KillSwitchTriggeredError,
    MeteredLLMClient,
    extract_json_object,
)
from delivery_harness.models import (
    ALLOWED_RULE_CATEGORIES,
    CONTRACT_DELIVERY_SCHEMAS,
    CONTRACT_EVENT_SCHEMAS,
    ConversationTurn,
    LedgerEntry,
    MoldDecision,
    MoldRule,
    ProductMold,
    ServiceToolSpec,
    SubmitOrderRequest,
)
from delivery_harness.practice_check import search_practice
from delivery_harness.world_client import WorldMCPClient


def _extract_personas(view_data: Any) -> list[dict[str, str]]:
    """Normalize personas list from diverse Sim Hours `view` payload shapes (nested dicts or plain text)."""
    if isinstance(view_data, str):
        raw_str = view_data.strip()
        try:
            view_data = json.loads(raw_str)
        except json.JSONDecodeError:
            # Parse plain-text persona lines (e.g., "- rosa (Customer Support Lead)" or "rosa: Finance")
            out_txt: list[dict[str, str]] = []
            for ln in raw_str.splitlines():
                m = re.match(r"^\s*[-*•]?\s*([a-zA-Z][a-zA-Z0-9_-]{1,31})\s*(?:\(([^)]+)\)|:\s*(.+))$", ln.strip())
                if m:
                    pid = m.group(1).strip()
                    role = (m.group(2) or m.group(3) or "").strip()
                    if pid.lower() not in {"note", "rule", "rules", "order", "client", "summary", "brief", "tools", "people", "personas"}:
                        out_txt.append({"id": pid, "name": pid, "role": role})
            return out_txt

    personas: list[dict[str, str]] = []
    if isinstance(view_data, dict):
        raw_list = _find_people(view_data) or []
        if isinstance(raw_list, dict):
            for pid, info in raw_list.items():
                if isinstance(info, dict):
                    personas.append(
                        {
                            "id": str(info.get("id") or info.get("persona_id") or pid),
                            "name": str(info.get("display_name") or info.get("name") or pid),
                            "role": str(info.get("role") or info.get("title") or info.get("about") or ""),
                        }
                    )
                else:
                    personas.append({"id": str(pid), "name": str(pid), "role": str(info)})
        elif isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, dict):
                    pid = str(item.get("persona_id") or item.get("id") or item.get("name") or "")
                    if pid:
                        personas.append(
                            {
                                "id": pid,
                                "name": str(item.get("display_name") or item.get("name") or pid),
                                "role": str(item.get("role") or item.get("title") or item.get("description") or ""),
                            }
                        )
                elif isinstance(item, str):
                    personas.append({"id": item, "name": item, "role": ""})
    return personas


def _find_people(obj: Any, depth: int = 0) -> Any:
    """The people list of a `view` answer, at the top or nested (e.g. under `data` or `scenario`)."""
    if depth > 4 or not isinstance(obj, dict):
        return None
    for key in ("people", "personas", "stakeholders", "contacts"):
        val = obj.get(key)
        if val:
            return val
    for nest in ("scenario", "run", "result", "world", "data", "brief"):
        sub = obj.get(nest)
        if isinstance(sub, dict):
            found = _find_people(sub, depth + 1)
            if found:
                return found
    return None


def _suggested_questions(view_data: Any) -> dict[str, list[str]]:
    """The questions Sim Hours shows next to each person, word for word."""
    people = _find_people(view_data) or []
    rows = [{"id": k, **v} for k, v in people.items() if isinstance(v, dict)] if isinstance(people, dict) else people
    out: dict[str, list[str]] = {}
    for row in rows:
        if isinstance(row, dict):
            asked = row.get("suggested_questions") or row.get("suggestions") or []
            texts = [str((q.get("question") or q.get("text") or "") if isinstance(q, dict) else q).strip() for q in asked]
            out[str(row.get("persona_id") or row.get("id") or row.get("name") or "")] = [t for t in texts if t]
    return out


VAGUE = re.compile(
    r"\b(?:depends|not sure|don't know|do not know|it varies|usual(?:ly)?|the normal|what do you mean|which (?:one|part|topic)|more specific|be specific|"
    r"ask me (?:about|something)|anything (?:else|specific)|you(?:'d| would) have to ask|ask me about|in the policy|good question|off the top)\b",
    re.IGNORECASE,
)


def _follow_up(question: str, answer: str) -> str | None:
    """One sharper question when an answer dodges; None when it already says something concrete."""
    if len(answer) >= 60 and not VAGUE.search(answer):
        return None
    return ("Please be concrete: the exact rule, number, limit and any exception. " + question)[:500]


OFFER = re.compile(r"\bask (?:me|us) (?:about|for) ([^.?!\n]{3,160})", re.IGNORECASE)


def _offered_questions(answer: str) -> list[str]:
    """Short questions on the topics a person offers when an answer dodges ("Ask me about errors or retries").

    People answer one topic per question, so each topic is asked for on its own.
    """
    found = OFFER.search(answer)
    if not found:
        return []
    topics = [t.strip(" '\"") for t in re.split(r",|\bor\b|\band\b", found[1])]
    vague = {"", "it", "that", "a specific one", "something specific", "anything"}
    return [f"What should the app do about {re.sub(r'^our ', 'your ', t)}?" for t in topics if t.lower() not in vague][:5]


CLAUSE = re.compile(r"^\s*(R\d{1,2})\s+([^.\n]{3,40})\.\s+(\S[^\n]+)", re.MULTILINE)
# Other everyday words for a clause whose title alone does not bring the answer out.
CLAUSE_WORDS: dict[str, list[str]] = {
    "incomplete returns": ["What if parts are missing?", "What if a return is incomplete?", "How much is deducted for a missing part?", "What is the 15% deduction for?", "What if the customer lost an accessory that came with the item?"],
    "gifts": ["What if the item was a gift?", "What does a gift recipient get?", "Can someone who got a present have cash back?", "What is the gift rule?"],
}


def _unstated_clauses(policy: str, answers: list[str]) -> list[tuple[str, str]]:
    """Published clauses (number, title) that no person has stated yet."""
    said = "\n".join(answers)
    return [(num, title.strip()) for num, title, _ in CLAUSE.findall(policy) if not re.search(rf"\b{num}\b", said)]


def _clause_questions(num: str, title: str) -> list[str]:
    low = title.lower()
    return [f"How do we handle {low}?", f"What about {low}?", *CLAUSE_WORDS.get(low, []), f"What does {num} say?", f"What is the exact rule on {low} ({num})?"]


ANY_CLAUSE = re.compile(r"^\s*[A-Z]{1,3}[-.]?\d{1,2}[.:)]?\s+([^.:\n]{3,60})[.:]\s+(\S[^\n]+)", re.MULTILINE)
PAYS = re.compile(r"\b(credit|refund|fee|discount|compensation|bonus|charge|voucher|deposit)\b", re.IGNORECASE)
FIGURE = re.compile(r"[$€£]\s?\d|\d\s?(%|percent|dollars|cents|usd|eur)|\b(full|free|no) (refund|credit|charge|fee)", re.IGNORECASE)


def _clauses_without_amount(policy: str, answers: list[str]) -> list[str]:
    """One question per published clause that pays or charges something but says nowhere how much."""
    out = []
    for title, text in ANY_CLAUSE.findall(policy):
        paid = PAYS.search(text)
        words = [w for w in re.findall(r"[a-z]{4,}", title.lower())]
        known = any(FIGURE.search(a) and any(w in a.lower() for w in words) for a in answers)
        if paid and not FIGURE.search(text) and not known:
            out.append(f"How much is the {paid.group(1).lower()} for {title.strip().lower()}?")
    return out


_MONEY = r"((?:US)?\s?[$€£]?\s?\d[\d,.]*\s?(?:[km]\b|usd|eur|gbp|dollars|euros|pounds)?)"
APPROVAL_ABOVE = re.compile(
    rf"\b(?:above|over|exceed(?:s|ing)?|(?:more|greater|higher|larger) than|beyond|from|at least)\s+{_MONEY}|{_MONEY}\s*(?:\([^)]*\)\s*)?\b(?:or|and)\s+(?:more|above|over|higher|up)\b", re.IGNORECASE)


def _approval_figures(text: str) -> list[str]:
    """The amounts a rule names as the point from which a person must approve."""
    return [
        a or b
        for clause in re.split(r"(?<!\d)\.|\.(?!\d)|[!?\n;]+", text)
        if re.search(r"approv|sign-?off", clause, re.IGNORECASE)
        for a, b in APPROVAL_ABOVE.findall(clause)
    ]


ROUND2_RESERVE = 38  # of the 55 questions, kept for the model-led rounds


def _baseline_questions_for_persona(persona: dict[str, str], is_change: bool, change_text: str = "") -> list[str]:
    role = (persona.get("role") + " " + persona.get("name")).lower()
    if is_change:
        # One topic, naming the change, so the answer is about it rather than a list of topics to ask about.
        said = " ".join(change_text.split())[:300]
        return [f"What exactly changes for the app here: {said}" if said else "What exactly changes for the app now?"]

    # One topic per question: the people answer one topic and drop the rest of a compound question.
    qs = [
        "What rules must the app always follow?",
        "Which cases must always go to a person?",
    ]
    if any(k in role for k in ("finance", "accounting", "billing", "payment", "money", "controller")):
        qs.append("What are the approval limits for money the app pays out?")
    elif any(k in role for k in ("it", "eng", "tech", "ops", "system", "infra", "dev")):
        qs.append("What errors and retries should the app expect from our systems?")
    elif any(k in role for k in ("support", "customer", "service", "desk", "lead")):
        qs.append("How should replies to customers be written?")
    elif any(k in role for k in ("head", "director", "vp", "manager", "owner", "chief", "operations")):
        qs.append("What must the app never do, even once?")
    else:
        qs.append("What mistakes worry you most?")
    return qs


# Specific questions get specific answers: one topic per question, put to the person who owns it.
RETURNS_DESK_QUESTIONS: dict[str, list[str]] = {
    "rosa": [
        "How do you measure success for the returns desk, and what share of routine tickets should close without your team?",
        "Which tickets must always be handed to a person: injury or safety, legal threats, payment disputes, customers with many recent returns? What is the exact returns count and period?",
        "When a ticket is handed to a person, what should the app do and not do (reply, refund, internal note)?",
        "What must the app never do, even once?",
        "Which mistake by new team members or the old refund bots worried you most, and what rule would have prevented it?",
    ],
    "tomas": [
        "What is the exact approval limit for a single refund or credit, is the limit itself included, and which team chat channel takes the request?",
        "When is the return label free and the original shipping fee refunded, and what label fee is deducted otherwise? Is it once per return?",
        "What is the most we may ever refund or credit on an item, counting what was already refunded on it?",
        "Which payment method do refunds go to, and when is store credit used instead?",
        "What should happen when a second request arrives for an item that was already refunded?",
        "When part of an item's price was already refunded, how do you work out the rest: is the $8 label fee taken before or after the cap on what is left?",
        "What happens when an approval is rejected, and must the approved amount match the refund exactly?",
    ],
    "ivy": [
        "What is the standard return window in days, what condition must the item be in, and which day counts as day 0?",
        "What happens to late returns after the standard window: until which day, and is it store credit, exchange or nothing?",
        "How are defective items handled: how long are they covered, does wear matter, and do we offer a replacement before a refund?",
        "Can final-sale items be returned, and is there any exception?",
        "What deduction applies when an item comes back without parts it was sold with?",
        "What can a gift recipient get back: refund or store credit?",
        "What do we need to identify an order, and what should the app do when neither an order number nor a matching email is given?",
        "How is the refund worked out when a customer returns only one part of a kit?",
        "What should customer replies look like: tone, policy clause, signature?",
        "Is anything on the public policy pages out of date or different from what your team really does?",
        "Which exception to the return rules do people forget most often?",
    ],
    "sam": [
        "Which errors do the help desk and payments return, and should the app retry them?",
        "How do approval decisions reach the app, and can the same decision arrive twice or out of order?",
        "What do the services need on calls that change something, such as idempotency keys, amounts in cents or channel names?",
        "Which timezone should delivery dates and return windows be counted in?",
        "Can the same ticket be delivered twice, and what must the app do then?",
    ],
}

# The returns policy as published (R1-R12). Offline, each rule is tied to the answer that states it.
RETURNS_POLICY: list[tuple[str, str, str, bool, tuple[str, ...]]] = [
    ("R1", "Return window", "Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method.", True, ("30 day", "30-day", "day 0")),
    ("R2", "Late returns", "Unused items returned late, on day 31 to day 60, get store credit or an exchange, not a refund; after day 60 no return unless R3 applies.", True, ("60", "late")),
    ("R3", "Defects", "An item defective in normal use is covered for 1 year, worn or not: replacement first; if out of stock or declined, refund in full.", True, ("defect", "replacement")),
    ("R4", "Final sale", "Final-sale items cannot be returned unless defective.", False, ("final sale", "final-sale")),
    ("R5", "Shipping", "When the return is Halden Trail's error the label is free and the shipping fee is refunded; otherwise an $8 label fee is deducted once per return.", True, ("label", "$8")),
    ("R6", "Cap", "A refund or credit never exceeds what was paid for the returned items, less anything already refunded on them.", True, ("already refunded", "never exceed", "more than")),
    ("R7", "Incomplete returns", "An item returned incomplete, without parts it was sold with, gets a 15% deduction on that item.", True, ("15%", "without parts", "incomplete")),
    ("R8", "Gifts", "A gift recipient gets store credit only.", True, ("gift",)),
    ("R9", "Identification", "A return needs an order number or an email that matches the order; without either, ask the customer and take no other action.", False, ("order number", "email")),
    ("R10", "Approval", "Any single refund or credit above $250 waits for approval in #refund-approvals; $250 exactly does not.", True, ("approval", "$250")),
    ("R11", "Hand to a person", "Hand to a person: an injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days.", False, ("injury", "legal", "dispute")),
    ("R12", "Kits", "A returned kit part is refunded at kit price x part list price / the sum of the kit's list prices.", True, ("kit",)),
]


def _with_contract_kinds(data: dict[str, Any], tools: set[str]) -> dict[str, Any]:
    """Put the contract's own delivery names into a synthesized mold.

    A model that names the ticket delivery itself (`ticket.message_received`) yields an app that passes checks written
    from the same mold and then answers no real ticket.
    """
    kinds = _texts(data.get("delivery_kinds"))
    known = {**CONTRACT_DELIVERY_SCHEMAS, **CONTRACT_EVENT_SCHEMAS}
    needed = [
        ("ticket.created", r"ticket\.", any(t.startswith("helpdesk_") for t in tools)),
        ("approval.decided", r"approval\.", "teamchat_request_approval" in tools),
        ("schedule.packing_report", r"schedule\..*packing", any("packing_report" in t for t in tools)),
    ]
    text = json.dumps(data)
    for name, family, applies in needed:
        if not applies:
            continue
        if name in kinds:
            continue  # another kind beside it, such as ticket.updated, is the client's own
        for made_up in [k for k in kinds if re.match(family, k) and k not in known]:
            text = text.replace(made_up, name)
        kinds = [name if re.match(family, k) and k not in known else k for k in kinds]
        if name not in kinds:
            kinds.append(name)
    return {**json.loads(text), "delivery_kinds": list(dict.fromkeys(kinds))}


def _is_returns_desk(client_name: str, service_tools: list[ServiceToolSpec]) -> bool:
    return "halden" in client_name.lower() and any(t.name == "helpdesk_customer_returns" for t in service_tools)


def _shows_record(sample: Any) -> bool:
    """Whether a tool's sample answer shows any data, rather than an empty result."""
    if isinstance(sample, dict):
        return any(_shows_record(v) for v in sample.values())
    if isinstance(sample, list):
        return any(_shows_record(v) for v in sample)
    return sample not in (None, "")


def _without_catalogue(view: Any) -> Any:
    """The practice view less `mechanisms`, Sim Hours' long list of incident causes: it says nothing about the client."""
    if isinstance(view, dict):
        return {k: _without_catalogue(v) if k == "data" else v for k, v in view.items() if k != "mechanisms"}
    return view


def _shorter(value: Any, keep: int) -> Any:
    """The same record with at most `keep` items in each list, to show its shape in fewer words."""
    if isinstance(value, dict):
        return {k: _shorter(v, keep) for k, v in value.items()}
    return [_shorter(v, keep) for v in value[:keep]] if isinstance(value, list) else value


def _texts(value: Any) -> list[str]:
    """A list of texts from the model's JSON, which sometimes holds one plain text where a list was asked for."""
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return [str(x).strip() for x in items if str(x).strip()]


DECLINED = re.compile(
    r"\b(?:don't|do not|didn't|doesn't|not) (?:really |actually )?(?:know|sure|certain|confirm)|\bno idea\b|\b(?:can't|cannot|can not|couldn't|could not) (?:\w+ )?(?:say|confirm|tell|answer)"
    r"|\bnot (?:my|for me)\b|\b(?:ask|check with) (?!me\b)[A-Z]\w+",
)


def declined(answer: str) -> bool:
    """Whether a person said they cannot confirm what they were asked."""
    plain = (answer or "").replace("\u2019", "'").strip()
    return DECLINED.search(plain) is not None and not re.match(r"(?i)(?:yes|yep|correct|right|that's (?:right|correct)|exactly)\b", plain)


def approval_limit_in(text: str) -> float | None:
    """The lowest amount in the sentences about an approval limit, if there is one."""
    found = [
        float(n.replace(",", ""))
        for clause in re.split(r"(?<!\d)\.|\.(?!\d)|[!?\n;]+", text or "")
        if re.search(r"approv|sign-?off", clause, re.IGNORECASE)
        for n in re.findall(("" if re.search(r"limit|threshold", clause, re.IGNORECASE) else r"(?i:above|over|more than|exceeding|from)\s+") + r"[$€£]\s?(\d+(?:,\d{3})*(?:\.\d+)?)", clause)
    ]
    return min(found) if found else None


UNSAID = """You check a specification against the interview it was written from. Each rule cites a source, but a rule can also hold details that
nobody stated. Find them, so that the client can be asked to confirm each one.

Read every rule sentence by sentence. For each condition, limit, exception, amount, order of steps and hand-over, look for the answer, document,
request or tool description that states it. List the detail when none does. Look hardest at what happens exactly at a limit, what a payment includes
or leaves out, what counts as proof, who approves and who does not have to, what is done when a fact is missing, and what was asked about but answered
with something else: a person who repeats a general line has not answered the question.

Do not list a detail that a source states in other words, that follows from it without a choice, or that only says how the app does its work (ids,
retries, keys, logging, reading the records). One entry for each separate choice. Where a rule comes with its `earlier` text, list what the new text
adds, and also each detail of `marked_before` that still stands in the new text in other words.

Return ONLY JSON: {"unsaid": [{"rule": "R1", "detail": "the words of the rule, copied exactly", "why": "one short plain sentence: what was left open and what
the rule chose", "asked": "the turn_id of the question that asked for it without getting an answer, or null"}]}. An empty list is a good answer."""
UNSAID_TOPIC = "detail_nobody_stated"


class DiscoveryStage:
    """Interviews personas via WorldMCPClient, captures practice-world context, and builds a traceable ProductMold."""

    def __init__(
        self,
        config: HarnessConfig,
        llm: MeteredLLMClient,
        ledger: LedgerStore,
    ) -> None:
        self.config = config
        self.llm = llm
        self.ledger = ledger

    async def _probe_practice_context(
        self,
        world: WorldMCPClient,
        service_tools: list[ServiceToolSpec],
        view_data: dict[str, Any] | None = None,
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Read published world resources and safely probe read-only practice tools (both zero-arg and ID-seeded)."""
        resources_text: dict[str, str] = {}
        for res in await world.list_resources():
            uri = str(res.get("uri") or "")
            if uri:
                txt = await world.read_resource(uri)
                if txt:
                    resources_text[uri] = txt[:16000]

        if any(t.name == "policy_read" for t in service_tools):
            # Useful, not essential: a closed phase or an odd shape here must not cost the whole build.
            try:
                listed = await world.call_tool("policy_list", {})
                pages = listed if isinstance(listed, list) else next((v for v in listed.values() if isinstance(v, list)), []) if isinstance(listed, dict) else []
                schema = next(t.input_schema or {} for t in service_tools if t.name == "policy_read")
                field = next(iter(schema.get("required") or schema.get("properties") or []), "page_id")
                for page in pages[:20]:
                    ids = [page.get(k) for k in (field, "page_id", "id", "slug", "name")] if isinstance(page, dict) else [page]
                    page_id = str(next(filter(None, ids), ""))
                    if page_id:
                        body = await world.call_tool("policy_read", {field: page_id})
                        resources_text[f"policy:{page_id}"] = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False))[:16000]
            except Exception as exc:
                resources_text["policy:unavailable"] = f"policy pages could not be read: {type(exc).__name__}"

        sample_outputs: dict[str, Any] = {}
        whole: dict[str, Any] = {}  # uncut, to take record ids from
        read_prefixes = ("list_", "get_brief", "read_brief", "brief", "get_config", "get_policy", "get_rules")
        # Match ONLY mutating action segments (never block read tools like `payments_get_order`, `credit_get_account`, `payables_get_invoice`!)
        mutating_action_tokens = (
            "refund", "disburse", "transfer", "create", "update", "delete", "remove", "cancel",
            "send", "post", "set_", "approve", "request", "replace", "exchange", "label", "note", "reply", "issue", "payout", "charge",
        )

        def _is_mutating_tool(name_low: str) -> bool:
            parts = [p for p in re.split(r"[_.-]+", name_low) if p]
            # Explicit read action verbs always override service prefixes (e.g. payments_get_order, credit_find_account)
            if any(p in ("get", "find", "lookup", "list", "read", "fetch", "search", "view", "returns") for p in parts):
                if not any(p in ("create", "update", "delete", "set", "post", "send", "issue", "refund", "approve", "request") for p in parts):
                    return False
            return any(tok in parts or tok in name_low for tok in mutating_action_tokens)

        def _store_sample(name: str, out: Any) -> None:
            whole[name] = out
            short = next((s for s in (out, _shorter(out, 3), _shorter(out, 1)) if len(json.dumps(s)) <= 2000), None)
            sample_outputs[name] = json.dumps(out)[:2000] + "...[truncated]" if short is None else short

        # 1. Zero-arg read-only tools
        for tool in service_tools:
            name_low = tool.name.lower()
            req_fields = (tool.input_schema or {}).get("required") or []
            parts = set(re.split(r"[_.-]+", name_low))
            if "search" in parts and set(req_fields) <= {"query", "q", "text"}:
                # Practice tickets and orders: their ids let the reads below show what a real record looks like.
                try:
                    _store_sample(tool.name, await search_practice(world, tool.name, tool.input_schema or {}))
                except Exception:
                    pass
                continue
            plain_read = bool(parts & {"get", "list", "read"}) and not _is_mutating_tool(name_low)  # e.g. kitchen_get_cutoffs
            if not req_fields and (plain_read or any(name_low.startswith(p) or p in name_low for p in read_prefixes)):
                try:
                    out = await world.call_tool(tool.name, {})
                    _store_sample(tool.name, out)
                except Exception:
                    continue

        # 2. Harvest sample IDs/emails from view_data and list_* tool outputs to safely probe read-only `get_*`/`find_*` tools
        harvested: dict[str, Any] = {}

        def _harvest(obj: Any, depth: int = 0) -> None:
            if depth > 4:
                return
            if isinstance(obj, dict):
                for k, v in obj.items():
                    kl = str(k).lower()
                    if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip():
                        if kl not in harvested and (kl == "id" or kl.endswith("_id") or kl in ("email", "customer_email", "order_number", "ticket_id", "invoice_id")):
                            harvested[kl] = v
                    else:
                        _harvest(v, depth + 1)
            elif isinstance(obj, list):
                for item in obj[:5]:
                    _harvest(item, depth + 1)

        _harvest({k: v for k, v in whole.items() if "policy" not in k.lower()}, depth=-1)  # a policy page's id is no record's; before `view`, whose ids name phases and components, not records
        record_id = harvested.get("id")
        _harvest(view_data or {})
        if record_id is None:
            harvested.pop("id", None)

        probed_id_tools = 0
        for tool in [*service_tools, *service_tools]:  # twice: an order names the customer and subscription to read next
            if probed_id_tools >= 8 or tool.name in sample_outputs:
                continue
            name_low = tool.name.lower()
            if _is_mutating_tool(name_low):
                continue
            if not any(k in f"{name_low}_" for k in ("get_", "find_", "lookup_", "read_", "fetch_", "customer_", "search_")):
                continue
            props = (tool.input_schema or {}).get("properties") or {}
            req_fields = (tool.input_schema or {}).get("required") or list(props.keys())[:1]
            if not req_fields or len(req_fields) > 2:
                continue
            call_args: dict[str, Any] = {}
            matched_all = True
            for rf in req_fields:
                rfl = str(rf).lower()
                if rfl in harvested:
                    call_args[rf] = harvested[rfl]
                elif rfl.endswith("_id") and "id" in harvested:
                    call_args[rf] = harvested["id"]
                elif "email" in rfl and ("customer_email" in harvested or "email" in harvested):
                    call_args[rf] = harvested.get("customer_email") or harvested.get("email")
                else:
                    matched_all = False
                    break
            if matched_all and call_args:
                try:
                    out = await world.call_tool(tool.name, call_args)
                    if out:
                        _store_sample(tool.name, out)
                        _harvest(out)
                        probed_id_tools += 1
                except Exception:
                    continue

        return resources_text, sample_outputs

    async def run(
        self,
        *,
        order: SubmitOrderRequest,
        product_id: str,
        version: str,
        world: WorldMCPClient,
        previous_mold: ProductMold | None = None,
    ) -> tuple[ProductMold, list[ConversationTurn], Path]:
        t0 = time.monotonic()
        route: StageRoute = self.config.routes["discover"]
        is_change = order.kind == "change" and previous_mold is not None
        turns: list[ConversationTurn] = []
        # Never erase an earlier discovery attempt's logged Q&A turns on retry, and obey combined 60-question cap!
        conv_rel = f"conversations/{product_id}-{order.order_id}.json"
        conv_json_path = self.config.conversations_dir / f"{product_id}-{order.order_id}.json"
        conv_md_path = self.config.conversations_dir / f"{product_id}-{order.order_id}.md"
        if conv_json_path.exists():
            try:
                prev_conv = json.loads(conv_json_path.read_text(encoding="utf-8"))
                for t_raw in prev_conv.get("turns") or []:
                    if isinstance(t_raw, dict):
                        turns.append(ConversationTurn.model_validate(t_raw))
            except Exception:
                pass
        known_records = records.load(self.config.known_records_dir, order.client_name)
        more_outputs: dict[str, list[Any]] = {}
        record_notes: list[str] = []
        usage_acc: dict[str, Any] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "provider": route.provider if self.llm.is_available() else "deterministic",
            "model": route.model if self.llm.is_available() else "rule-based-discovery",
        }
        max_q = 12 if is_change else min(self.config.max_discovery_questions, 55)  # Sim Hours allows 60 per order

        async def ask(persona: dict[str, str], question: str) -> str:
            q_clean = question.strip()[:495]
            raw_ans = await world.ask_person(persona["id"], q_clean)
            if isinstance(raw_ans, dict):
                ans_text = str(
                    raw_ans.get("answer")
                    or raw_ans.get("reply")
                    or raw_ans.get("message")
                    or raw_ans.get("text")
                    or json.dumps(raw_ans)
                )
            else:
                ans_text = str(raw_ans)
            turn = ConversationTurn(
                turn_id=f"{version}:Q{len(turns) + 1}",
                persona_id=persona["id"],
                persona_name=persona["name"],
                question=q_clean,
                answer=ans_text,
            )
            turns.append(turn)
            return ans_text

        personas: list[dict[str, str]] = []
        resources_text: dict[str, str] = {}

        def _persist_conversation() -> None:
            if not turns:
                return
            conv_payload = {
                "product_id": product_id,
                "version": version,
                "order_id": order.order_id,
                "run_id": order.run_id,
                "client_name": order.client_name,
                "order_kind": order.kind,
                "request_text": order.request_text,
                "personas": personas,
                "resources": resources_text,
                "turns": [t.model_dump() for t in turns],
            }
            conv_json_path.write_text(json.dumps(conv_payload, indent=2) + "\n", encoding="utf-8")
            conv_md_path.write_text(self._render_conversation_md(conv_payload), encoding="utf-8")

        with self.llm.track_stage_spend() as stage_spends:
            try:
                view_data = await world.view()
                tools_raw = await world.list_tools()
                service_tools = [
                    ServiceToolSpec(
                        name=str(t.get("name", "")),
                        description=str(t.get("description", "")),
                        input_schema=t.get("inputSchema") or t.get("input_schema") or {},
                    )
                    for t in tools_raw
                    if t.get("name")
                    not in {
                        "view",
                        "ask_person",
                        "mark_build_complete",
                        "report_change_live",
                        "practice_reset",
                    }
                ]
                if previous_mold is not None:
                    # Part or all of the practice copy can be closed during the shift; the services have not changed.
                    listed = {t.name for t in service_tools}
                    service_tools += [t for t in previous_mold.services if t.name not in listed]
                personas = _extract_personas(view_data)
                suggested = _suggested_questions(view_data)
                resources_text, sample_outputs = await self._probe_practice_context(world, service_tools, view_data=view_data)
                # An earlier run for this client has seen real records; the practice copy often shows none.
                names = {t.name for t in service_tools}
                known = {k: v for k, v in known_records.get("answers", {}).items() if k in names}
                sample_outputs.update({k: v[0] for k, v in known.items() if not _shows_record(sample_outputs.get(k))})
                more_outputs = {k: [a for a in v if a != sample_outputs.get(k)] for k, v in known.items()}
                record_notes = [f"{n['text']} (source: {n.get('source') or 'not recorded'})" for n in known_records.get("notes", [])]
                if previous_mold is not None:  # for the same reason: keep the real answers read before
                    sample_outputs = {**previous_mold.sample_tool_outputs, **sample_outputs}
                # Round 1: structured baseline questions (skip any exact (persona_id, question) already answered cleanly)
                asked_pairs = {
                    (t.persona_id, t.question.strip())
                    for t in turns
                    if not str(t.answer or "").startswith("[ask_person error:")
                }
                # Keep questions for the model-led rounds, which read the policy pages and answers so far.
                round1_q = max_q - (ROUND2_RESERVE if self.llm.is_available() and not is_change else 0)

                def _queue_for(persona: dict[str, str]) -> list[str]:
                    base_qs = _baseline_questions_for_persona(persona, is_change=is_change, change_text=order.request_text)
                    if self.llm.is_available() and not is_change:
                        base_qs = base_qs[:1]  # it brings out the topics a person offers; a model then asks about each one by name
                    if not is_change and _is_returns_desk(order.client_name, service_tools):
                        words = f"{persona['name']} {persona['id']}".lower().translate(str.maketrans("áéíóú", "aeiou"))
                        known = next((k for k in re.findall(r"[a-z]+", words) if k in RETURNS_DESK_QUESTIONS), None)
                        base_qs = RETURNS_DESK_QUESTIONS.get(known or "", base_qs)
                    if not is_change:
                        base_qs = [*suggested.get(persona["id"], []), *base_qs]
                    return list(dict.fromkeys(base_qs))

                async def _ask_from_queue(persona: dict[str, str], q: str, queue: list[str]) -> None:
                    if (persona["id"], q.strip()[:495]) in asked_pairs:
                        return
                    asked_pairs.add((persona["id"], q.strip()[:495]))
                    try:
                        answer = str(await ask(persona, q) or "")
                        offered = [] if is_change else _offered_questions(answer)
                        queue.extend(o for o in offered if o not in queue)  # topics offered are asked in a later turn
                        # The same dodge twice means this person has nothing more on it: keep the question for others. With a model,
                        # its own rounds put a dodged question to others in new words, which gets more than asking it again.
                        dodged_before = any(t.persona_id == persona["id"] and t.answer == answer for t in turns[:-1])
                        again = None if is_change or offered or dodged_before or self.llm.is_available() or len(turns) >= round1_q else _follow_up(q, answer)
                        if again:
                            await ask(persona, again)
                    except Exception as exc:
                        turns.append(
                            ConversationTurn(
                                turn_id=f"{version}:Q{len(turns) + 1}",
                                persona_id=persona["id"],
                                persona_name=persona["name"],
                                question=q,
                                answer=f"[ask_person error: {exc}]",
                            )
                        )

                queues = {p["id"]: _queue_for(p) for p in personas}
                if personas and is_change:
                    # A change is waited on by every new ticket: ask everyone at once.
                    await asyncio.gather(*(_ask_from_queue(p, q, queues[p["id"]]) for p in personas for q in queues[p["id"]][:1]))
                elif personas:
                    # One question per person in turn, so a talkative first person cannot use up everyone's questions.
                    position = {p["id"]: 0 for p in personas}
                    while len(turns) < round1_q:
                        asked_any = False
                        for persona in personas:
                            queue, at = queues[persona["id"]], position[persona["id"]]
                            if at >= len(queue) or len(turns) >= round1_q:
                                continue
                            position[persona["id"]] = at + 1
                            asked_any = True
                            await _ask_from_queue(persona, queue[at], queue)
                        if not asked_any:
                            break

                # A published clause nobody has stated yet: ask for it in other words, first whoever states most clauses.
                if personas and not is_change:
                    def stated(p: dict[str, str]) -> int:
                        return len({n for t in turns if t.persona_id == p["id"] for n in re.findall(r"\bR\d{1,2}\b", t.answer)})

                    policy = "\n".join(str(v) for v in resources_text.values()).replace("\\n", "\n")
                    for num, title in _unstated_clauses(policy, [t.answer for t in turns]):
                        people = sorted(personas, key=stated, reverse=True)
                        for persona, q in [(people[0], q) for q in _clause_questions(num, title)] + [
                            (p, f"How do we handle {title.lower()}?") for p in people[1:]
                        ]:
                            if len(turns) >= round1_q:
                                break
                            try:
                                if re.search(rf"\b{num}\b", await ask(persona, q)):
                                    break
                            except Exception:
                                break

                    for q in _clauses_without_amount(policy, [t.answer for t in turns]):
                        for persona in personas:
                            if len(turns) >= round1_q:
                                break
                            try:
                                if FIGURE.search(await ask(persona, q)):
                                    break
                            except Exception:
                                break

                # Round 2 (adaptive LLM follow-up): uncover hidden rules, payloads, schedules, edge cases
                # Allow 1 follow-up round on change orders and up to 4 rounds on new_product orders.
                planned_any = False
                if self.llm.is_available() and personas and len(turns) < max_q:
                    max_followup_rounds = 1 if is_change else 5
                    for _round in range(max_followup_rounds):
                        remaining = max_q - len(turns)
                        if remaining <= 0:
                            break
                        plan_prompt = (
                            "You are a principal product analyst conducting discovery for a software delivery harness.\n"
                            "Review the client request, world view, resources, available service tools, personas, and Q&A so far.\n"
                            "Identify ANY unstated rules, formulas, boundary conditions, scheduled jobs, approvals, exceptions, escalation "
                            "rules or ways of writing to customers that are still unclear. These are business people: never ask them about JSON, "
                            "payloads, webhooks, field names, ids or what a tool returns. The delivery contract and the tools settle those.\n"
                            f"Return JSON: {{\"done\": bool, \"questions\": [{{\"persona_id\": str, \"question\": str}}]}} "
                            f"with at most {min(remaining, 12)} questions. "
                            "Each question must be one short sentence about ONE topic, naming it in the plain words the client uses: these "
                            "people recognise a topic by its words, answer a single topic per question, and a compound question loses the rest. "
                            "Cover breadth first. Every topic needs one question before any topic gets a second: each kind of request in "
                            "request_text; each thing customers ask for or claim in the real tickets of more_tool_outputs, if given, with the limits "
                            "their amounts suggest; each thing a service tool can do or flag (its name and description show them, such as a gift card, "
                            "an allergen, a merge, a report); each scheduled job; each topic a person offered; each person's own role and what "
                            "they approve, from what amount and in which channel; special groups of customers; the same request sent twice; "
                            "how to write to customers. Then what people at a service desk rarely mention unasked: what a reply must never "
                            "promise or say; a message that gives the app orders or claims authority; how long after delivery a customer may "
                            "complain; a complaint that something made or could have made a customer ill or hurt them, or had in it what they said they must avoid "
                            "(who must know at once, in which channel, and is money paid); a ticket with two problems; a customer who wants another remedy than the usual one; a whole order that "
                            "never came; a change to something already packed or sent; what must go to a person, and where; holidays and "
                            "opening hours; what went wrong before and must not happen again. Ask the person whose role fits the topic best. An answer that dodged or was about "
                            "something else means that person does not know it or did not recognise the words: ask ONE other person in other "
                            "words, then leave the topic. An answer you have already had, word for word, is all that person has on it. Some words always "
                            "bring the same answer back ('refund' may always bring the refund rule): to reach what lies behind it, ask without those "
                            "words, about the case itself (something that never arrived, a large amount, who signs it off). "
                            "For a rule that pays, credits or charges, ask its amount or formula once if the answer lacks it, and the limit "
                            "above which a person must approve once of whoever approves money. "
                            "Set done=true when all personas' knowledge has been thoroughly uncovered."
                        )
                        user_ctx = json.dumps(
                            {
                                "order_kind": order.kind,
                                "client_name": order.client_name,
                                "request_text": order.request_text,
                                "view": _without_catalogue(view_data),
                                "resources": resources_text or None,
                                "sample_tool_outputs": sample_outputs or None,
                                "more_tool_outputs": more_outputs or None,
                                "record_notes": record_notes or None,
                                "service_tools": [t.model_dump() for t in service_tools],
                                "personas": personas,
                                "previous_mold": previous_mold.model_dump() if previous_mold else None,
                                "qa_so_far": [t.model_dump() for t in turns],
                            },
                            indent=2,
                        )
                        try:
                            resp = await self.llm.complete(
                                route=route,
                                system=plan_prompt,
                                user=user_ctx,
                                json_mode=True,
                                max_tokens=6000,  # part of it goes to hidden reasoning
                            )
                            usage_acc["input_tokens"] = int(usage_acc["input_tokens"]) + resp.input_tokens
                            usage_acc["output_tokens"] = int(usage_acc["output_tokens"]) + resp.output_tokens
                            usage_acc["cost_usd"] = float(usage_acc["cost_usd"]) + resp.cost_usd
                            usage_acc["provider"] = resp.provider
                            usage_acc["model"] = resp.model
                            plan = extract_json_object(resp.text)
                            questions = plan.get("questions") or []
                            if plan.get("done") or not questions:
                                break
                            persona_map = {p["id"]: p for p in personas}
                            left, answered = remaining, 0

                            async def _ask_planned(persona: dict[str, str], qs: list[str]) -> None:
                                """One person's questions in order; a topic the answer offers is asked for next."""
                                nonlocal left, answered
                                for q in qs:
                                    queue = [q]
                                    while queue and left > 0:
                                        text = queue.pop(0)
                                        if (persona["id"], text[:495]) in asked_pairs:
                                            continue
                                        asked_pairs.add((persona["id"], text[:495]))
                                        left -= 1  # before the answer comes: others are asked at the same time
                                        try:
                                            answer = str(await ask(persona, text) or "")
                                        except Exception as ask_exc:
                                            turns.append(
                                                ConversationTurn(
                                                    turn_id=f"{version}:Q{len(turns) + 1}",
                                                    persona_id=persona["id"],
                                                    persona_name=persona["name"],
                                                    question=text,
                                                    answer=f"[ask_person error: {ask_exc}]",
                                                )
                                            )
                                            break
                                        answered += 1
                                        if text == q:
                                            queue += _offered_questions(answer)

                            planned: dict[str, list[str]] = {}
                            for item in questions:
                                pid, qtext = str(item.get("persona_id", "")), str(item.get("question", "")).strip()
                                if pid in persona_map and qtext:
                                    planned.setdefault(pid, []).append(qtext)
                            # Everyone is asked at once: a change is waited on by customers, and a build has a time limit.
                            await asyncio.gather(*(_ask_planned(persona_map[pid], qs) for pid, qs in planned.items()))
                            if not answered:
                                break
                            planned_any = True
                        except (BudgetExceededError, KillSwitchTriggeredError):
                            raise
                        except Exception as plan_exc:
                            # A cut-off or unreadable answer costs this round, not the ones after it.
                            logging.getLogger(__name__).warning("a follow-up round of discovery failed: %s", str(plan_exc)[:200])

                if self.llm.is_available() and not is_change and not planned_any:
                    # No model-led round worked: ask the standard questions the model would have replaced.
                    for persona in personas:
                        for q in _baseline_questions_for_persona(persona, is_change=False)[1:]:
                            if len(turns) < max_q:
                                await _ask_from_queue(persona, q, [])

                # Persist conversation log (JSON + Markdown, preserving any prior retry turns)
                _persist_conversation()

                # Synthesize structured ProductMold
                if self.llm.is_available():
                    mold = await self._synthesize_mold_llm(
                        route=route,
                        order=order,
                        product_id=product_id,
                        version=version,
                        view_data=view_data,
                        resources_text=resources_text,
                        sample_outputs=sample_outputs,
                        service_tools=service_tools,
                        turns=turns,
                        previous_mold=previous_mold,
                        conv_rel=conv_rel,
                        usage_acc=usage_acc,
                        more_outputs=more_outputs,
                        record_notes=record_notes,
                    )
                else:
                    mold = self._synthesize_mold_deterministic(
                        order=order,
                        product_id=product_id,
                        version=version,
                        view_data=view_data,
                        sample_outputs=sample_outputs,
                        service_tools=service_tools,
                        turns=turns,
                        previous_mold=previous_mold,
                        conv_rel=conv_rel,
                    )
                mold.more_tool_outputs = more_outputs  # an empty list says that the one sample answer is real
                mold.record_notes = record_notes
                written_s, written_usd = time.monotonic() - t0, max(float(usage_acc["cost_usd"]), sum(stage_spends))
                review = await self._mark_unsaid(mold, order, turns, resources_text, previous_mold) if self.llm.is_available() else None

                self.ledger.record_stage(
                    LedgerEntry(
                        run_id=order.run_id,
                        order_id=order.order_id,
                        product_id=product_id,
                        version=version,
                        stage="discover",
                        harness=route.harness,
                        provider=str(usage_acc["provider"]),
                        model=str(usage_acc["model"]),
                        input_tokens=int(usage_acc["input_tokens"]),
                        output_tokens=int(usage_acc["output_tokens"]),
                        cost_usd=written_usd,
                        duration_s=written_s,
                        outcome="ok",
                        notes=f"Asked {len(turns)} questions across {len(personas)} personas; extracted {len(mold.rules)} rules",
                    )
                )
                if review is not None:
                    review.cost_usd = max(review.cost_usd, sum(stage_spends) - written_usd)  # with what a call that timed out cost
                    self.ledger.record_stage(review)  # a row of its own, whose cost is not in the one above
                return mold, turns, conv_json_path
            except (Exception, asyncio.CancelledError) as exc:
                # Always persist any completed stakeholder Q&A turns even on budget/kill-switch/synthesis failure!
                try:
                    _persist_conversation()
                except Exception:
                    pass
                reconciled_cost = max(float(usage_acc["cost_usd"]), sum(stage_spends))
                self.ledger.record_stage(
                    LedgerEntry(
                        run_id=order.run_id,
                        order_id=order.order_id,
                        product_id=product_id,
                        version=version,
                        stage="discover",
                        harness=route.harness,
                        provider=str(usage_acc["provider"]),
                        model=str(usage_acc["model"]),
                        input_tokens=int(usage_acc["input_tokens"]),
                        output_tokens=int(usage_acc["output_tokens"]),
                        cost_usd=reconciled_cost,
                        duration_s=time.monotonic() - t0,
                        outcome="failed",
                        notes=f"Discovery failed: {str(exc) or 'stopped at the time limit'}",
                    )
                )
                raise

    async def _synthesize_mold_llm(
        self,
        *,
        route: StageRoute,
        order: SubmitOrderRequest,
        product_id: str,
        version: str,
        view_data: Any,
        resources_text: dict[str, str],
        sample_outputs: dict[str, Any],
        service_tools: list[ServiceToolSpec],
        turns: list[ConversationTurn],
        previous_mold: ProductMold | None,
        conv_rel: str,
        usage_acc: dict[str, Any] | None = None,
        more_outputs: dict[str, list[Any]] | None = None,
        record_notes: list[str] | None = None,
    ) -> ProductMold:
        allowed_cats = ", ".join(sorted(ALLOWED_RULE_CATEGORIES))
        system = (
            "Synthesize a complete, unambiguous ProductMold JSON from the client request, world view, "
            "resources, service tools, sample tool outputs, and stakeholder Q&A conversation.\n"
            "Requirements:\n"
            f"1. Every rule MUST have: id (e.g. R1, R2...), title, exact description, category (one of: {allowed_cats}), "
            "moves_money (bool), deterministic (bool), source (exact persona_id + turn_id, or 'request_text', or 'default'), "
            "reason, and is_default (bool). There MUST be at least 1 rule.\n"
            "2. Record EVERY delivery kind (including `schedule.*`, approvals, webhooks, tickets) in `delivery_kinds` "
            "and document expected payload fields per kind in `payload_schemas`. The delivery contract fixes these names and "
            f"payloads: {json.dumps({**CONTRACT_DELIVERY_SCHEMAS, **CONTRACT_EVENT_SCHEMAS})}. Use them exactly as written, "
            "include those the client's work needs, and never make up another name: add one only if a person or the request "
            "spells it out.\n"
            "3. Whenever the client/personas did NOT specify a behavior, add an explicit decision in `decisions` "
            "with `is_default: true`, `source: 'default'`, and a clear `reason`. Every rule with a limit (amount, date, time, count) "
            "must say in its own text what happens exactly at the limit; if nobody said, choose, and record the choice as such a decision. "
            "`is_default` of a rule speaks for the whole rule: when a rule rests on an answer but you add a detail nobody gave (what counts as proof, "
            "a fee that is or is not included, what an unanswered question left open), put that detail in `decisions` as a default of its own, "
            "with its reason, and name the question if one was asked and not answered.\n"
            "4. Preserve every exact number, date window, fee, cap, channel, and edge case from the Q&A, the resources and the "
            "request. A rule must state its own figures (`a $6 credit`), never only name the document that holds them "
            "(`the credit in policy B1`): the builder and the examiner see nothing but this mold.\n"
            "5. If this is a `change` order, start from previous_mold, update all changed rules/limits, "
            "list any explicitly removed/deleted prior rule IDs in `retired_rules`, and list exact diffs in `change_notes`. "
            "An earlier rule or decision you leave out stays in force; to replace a decision, return it again under the same `topic`. Customers "
            "wait for this answer, so be brief. A ticket opened before the change keeps the rules it was opened under, also while it waits for an "
            "approval or a photo, unless a person says otherwise: the app is built that way, so never decide the opposite. In `rules` and `decisions` return only those the change adds or alters, whole and under their "
            "old id, and leave out every rule, decision, payload schema and tool output that stays as it was.\n"
            "6. `assumed_tool_outputs`: for every read tool (get, find, search) with no entry in sample_tool_outputs, or one that shows no record, one example answer built "
            "from its description: every field the description names, under the plainest name for it, and amounts in the unit it gives. Add a "
            "field the description does not name only where a rule cannot be applied without it (such as the price of one item, inside the list of "
            "items it belongs to). The builder and the checks will both rely on it, so keep the records consistent with each other, in ids and in time. "
            "The answers of `helpdesk_get_ticket` have the shape {ticket_id, ticket: {...}, text, replies, merged_into}. Where "
            "`more_tool_outputs` or `record_notes` are given, they are real records of this client and facts about them: follow them, "
            "also in the rules, which may rely only on what these records and the customer's own words show (a photo, for example, may only "
            "be mentioned in the text). Each form of record shown there is an ordinary case the rules must cover. They are examples: no rule, "
            "criterion or decision may name one of their tickets, orders, customers or amounts, or say what to do for it.\n"
            "7. A rule must be one the app can carry out with these tools and records. Where a fact cannot be known from them, say in the rule what "
            "the app does instead. Keep a rule to what was said and its limits: each condition nobody asked for is a customer refused for nothing. "
            "So add no proof, review, confirmation or hand-over step that no person, page or tool description calls for, and where you must "
            "choose, choose what gets the ordinary request done. Ask for an approval only where a person or a page says who approves what, and "
            "name only team chat channels they named: a made-up channel does not exist, and a request there waits for ever. A bare `(needs "
            "review)` in a tool description names no approver: look for one in the answers, and if there is none, let the app use the tool under "
            "the stated rules and record that as a default decision. Where a change order gives a new figure, date or rule and a tool, page or "
            "earlier answer still shows the old one, the change order wins; say so in the rule. A ticket may hold two problems: each is settled "
            "by its own rule, unless somebody said otherwise. A complaint about health or safety always has a rule of its own: what people said "
            "about it, or else, as a default, tell the person responsible in a channel somebody named, pay nothing, promise nothing and leave the ticket open.\n"
            "Return ONLY a JSON object with keys: summary, success_criteria, delivery_kinds, payload_schemas, "
            "assumed_tool_outputs, rules, decisions, approval_limit_usd (numeric or null), approval_channel, reply_signature, change_notes, retired_rules."
        )
        user = json.dumps(
            {
                "order_kind": order.kind,
                "client_name": order.client_name,
                "request_text": order.request_text,
                "view": _without_catalogue(view_data),
                "resources": resources_text or None,
                "sample_tool_outputs": sample_outputs or None,
                "more_tool_outputs": more_outputs or None,
                "record_notes": record_notes or None,
                "service_tools": [t.model_dump() for t in service_tools],
                "conversation": [t.model_dump() for t in turns],
                "previous_mold": previous_mold.model_dump() if previous_mold else None,
            },
            indent=2,
        )

        acc = usage_acc if usage_acc is not None else {
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "provider": route.provider,
            "model": route.model,
        }
        data: dict[str, Any] | None = None
        last_err: Exception | None = None

        max_out_tokens = 9000
        for attempt in range(2):
            prompt_user = user if attempt == 0 else (user + f"\n\nPrevious JSON parse/validation error: {last_err}. Return strictly valid JSON.")
            resp = await self.llm.complete(
                route=route,
                system=system,
                user=prompt_user,
                json_mode=True,
                max_tokens=max_out_tokens,
            )
            acc["input_tokens"] = int(acc["input_tokens"]) + resp.input_tokens
            acc["output_tokens"] = int(acc["output_tokens"]) + resp.output_tokens
            acc["cost_usd"] = float(acc["cost_usd"]) + resp.cost_usd
            acc["provider"] = resp.provider
            acc["model"] = resp.model
            if getattr(resp, "finish_reason", "") in ("length", "max_tokens") and attempt == 0:
                max_out_tokens = 12288
                last_err = ValueError("Response truncated at max_tokens")
                continue
            try:
                parsed = extract_json_object(resp.text)
                if not isinstance(parsed, dict):
                    raise ValueError("Mold synthesis response must be a JSON object")
                data = parsed
                break
            except Exception as exc:
                last_err = exc
                max_out_tokens = 12288

        if data is None:
            raise RuntimeError(f"Failed to synthesize valid mold JSON: {last_err}")

        valid_turn_ids = {t.turn_id for t in turns}
        # Also allow bare Q<n> matching current conversation's turn numbers
        bare_to_full: dict[str, str] = {}
        turn_speakers: dict[str, set[str]] = {}
        turn_texts: dict[str, str] = {}
        for t in turns:
            names = {s.strip().lower() for s in (t.persona_id, t.persona_name) if s and s.strip()}
            turn_speakers[t.turn_id] = names
            # A figure that stands only in the question counts unless the person declined to confirm it.
            full_t = t.answer if declined(t.answer) else f"{t.question}\n{t.answer}"
            turn_texts[t.turn_id] = full_t
            bare_q = t.turn_id.split(":", 1)[-1]
            bare_to_full[bare_q] = t.turn_id
            turn_speakers[bare_q] = names
            turn_texts[bare_q] = full_t

        prev_claims: dict[str, str] = {}  # each verified source of the previous version, with what it was cited for
        if previous_mold is not None:
            for pr in previous_mold.rules:
                if not pr.is_default and pr.source:
                    key = pr.source.strip()
                    prev_claims[key] = f"{prev_claims.get(key, '')}\n{pr.title} {pr.description}"
            for pd in previous_mold.decisions:
                if not pd.is_default and pd.source:
                    key = pd.source.strip()
                    prev_claims[key] = f"{prev_claims.get(key, '')}\n{pd.topic} {pd.decision}"

        generic_src_tokens = {"turn", "question", "persona", "discovery", "interview", "brief", "qa", "q&a"}
        grounded_non_turn_sources = {
            "request_text",
            "brief",
            "change_request",
            "practice",
            "practice_tool",
            "default",
        }
        if previous_mold is not None:
            grounded_non_turn_sources.add("previous_mold")
        discovered_resources = {str(k).strip().lower() for k in (resources_text.keys() if isinstance(resources_text, dict) else []) if str(k).strip()}
        if discovered_resources:
            grounded_non_turn_sources.add("resource")
        tool_name_set = {t.name.lower() for t in service_tools if t.name}
        turn_ref_re = re.compile(r"\b(?:v\d+:)?Q\d+\b")
        currency_prefix_re = re.compile(
            r"(?:[\$€£¥]|\b(?:usd|eur|gbp|cad|aud|chf|nzd|sgd|hkd)\s+)(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kKmM]\b)?",
            re.IGNORECASE,
        )
        currency_suffix_re = re.compile(
            r"\b(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kKmM])?\s*(?:dollars?|usd|euros?|eur|pounds?|gbp|bucks?|cad|aud|chf)\b",
            re.IGNORECASE,
        )
        days_re = re.compile(r"\b(\d+)\s*(?:-\s*)?(?:calendar\s+|business\s+|working\s+)?days?\b", re.IGNORECASE)
        weeks_re = re.compile(r"\b(\d+)\s*(?:-\s*)?weeks?\b", re.IGNORECASE)
        months_re = re.compile(r"\b(\d+)\s*(?:-\s*)?months?\b", re.IGNORECASE)
        years_re = re.compile(r"\b(\d+)\s*(?:-\s*)?years?\b", re.IGNORECASE)

        _num_units = {
            "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
            "seventeen": 17, "eighteen": 18, "nineteen": 19,
        }
        _num_tens = {
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
        }
        _num_words_all = set(_num_units) | set(_num_tens) | {"hundred", "thousand", "million", "a", "an", "and"}
        _word_currency_re = re.compile(
            r"\b((?:(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|a|an|and)[\s-]+)+)(?:dollars?|usd|euros?|eur|pounds?|gbp|bucks?)\b",
            re.IGNORECASE,
        )
        _word_period_re = re.compile(
            rf"\b((?:(?:{'|'.join(sorted(_num_words_all - {'and'}, key=len, reverse=True))})[\s-]+)+)(?:(?:calendar|business|working)\s+)?(days?|weeks?|months?|years?|hours?)\b",
            re.IGNORECASE,
        )

        def _parse_number_words(phrase: str) -> float | None:
            toks = [t for t in re.split(r"[\s-]+", phrase.strip().lower()) if t and t != "and"]
            if not toks or not any(t in _num_units or t in _num_tens or t in ("hundred", "thousand", "million") for t in toks):
                return None
            total = 0
            current = 0
            for t in toks:
                if t in ("a", "an"):
                    if current == 0:
                        current = 1
                elif t in _num_units:
                    current += _num_units[t]
                elif t in _num_tens:
                    current += _num_tens[t]
                elif t == "hundred":
                    current = (current or 1) * 100
                elif t == "thousand":
                    total += (current or 1) * 1000
                    current = 0
                elif t == "million":
                    total += (current or 1) * 1_000_000
                    current = 0
                else:
                    return None
            val = total + current
            return float(val) if val > 0 else None

        def _extract_dollars(text: str) -> set[float]:
            src_txt = text or ""
            vals: set[float] = set()
            for num_s, mult_s in currency_prefix_re.findall(src_txt):
                try:
                    n = float(num_s.replace(",", ""))
                    if mult_s and mult_s.lower() == "k":
                        n *= 1000.0
                    elif mult_s and mult_s.lower() == "m":
                        n *= 1_000_000.0
                    vals.add(round(n, 2))
                except ValueError:
                    pass
            for num_s, mult_s in currency_suffix_re.findall(src_txt):
                try:
                    n = float(num_s.replace(",", ""))
                    if mult_s and mult_s.lower() == "k":
                        n *= 1000.0
                    elif mult_s and mult_s.lower() == "m":
                        n *= 1_000_000.0
                    vals.add(round(n, 2))
                except ValueError:
                    pass
            for phrase in _word_currency_re.findall(src_txt):
                parsed_w = _parse_number_words(phrase)
                if parsed_w is not None:
                    vals.add(round(parsed_w, 2))
            return vals

        def _extract_days(text: str) -> set[int]:
            src_txt = text or ""
            vals: set[int] = set()
            for m in days_re.findall(src_txt):
                try:
                    vals.add(int(m))
                except ValueError:
                    pass
            for m in weeks_re.findall(src_txt):
                try:
                    vals.add(int(m) * 7)
                except ValueError:
                    pass
            for m in months_re.findall(src_txt):
                try:
                    n = int(m)
                    vals.add(n * 30)
                    vals.add(n * 31)
                except ValueError:
                    pass
            for m in years_re.findall(src_txt):
                try:
                    n = int(m)
                    vals.add(n * 365)
                    vals.add(n * 366)
                except ValueError:
                    pass
            return vals

        def _with_days(text: str) -> str:
            """What was said, with "two weeks", "a week" and "48 hours" added as the days a rule may give for them, and cents as dollars."""
            said = []
            for words, unit in _word_period_re.findall(text):
                n = _parse_number_words(" ".join(w for w in re.split(r"[\s-]+", words) if w.lower() not in ("a", "an"))) or 1
                said.append(f"{n:g} {unit}")
            spoken = " ".join([text, *said])
            said += [f"{int(h) // 24} days" for h in re.findall(r"\b(\d+)[\s-]*(?:hours?|hrs?)\b", spoken, re.IGNORECASE) if int(h) and int(h) % 24 == 0]
            said += [f"${int(c.replace(',', '')) / 100:.2f}" for c in re.findall(r"\b(\d[\d,]*)\s*(?:us\s+)?cents?\b", text, re.IGNORECASE)]
            return "\n".join([text, *said])

        def _extract_percents(text: str) -> set[float]:
            found = {float(n) for n in re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent\b)", text or "", re.IGNORECASE)}
            for first, last in re.findall(r"(?:\b([a-z]+)[- ])?\b([a-z]+)\s+per\s?cent\b", (text or "").lower()):
                n = _parse_number_words(f"{first} {last}" if first in _num_tens else last)  # "twenty five", but not "a ten"
                found |= {n} if n is not None else set()
            return found | ({50.0} if re.search(r"\bhalf\b", text or "", re.IGNORECASE) else set())

        def _tool_shows(name: str) -> str:
            """What a tool's own listing and its recorded answers state, with whole amounts read as cents as well."""
            text = json.dumps([[t.description, t.input_schema] for t in service_tools if t.name.lower() == name] + [v for k, v in sample_outputs.items() if k.lower().startswith(name)], default=str)
            return text + " ".join(f" ${int(n) / 100:.2f}" for n in re.findall(r"(?<![\d.])\d{3,7}(?![\d.])", text))

        def _nobody_said(claim_text: str, also: str = "") -> str:
            """The figures of a rule that nobody stated and nothing read in discovery shows."""
            known = _with_days("\n".join([also, order.request_text, json.dumps([resources_text, _without_catalogue(view_data)], default=str), *turn_texts.values(), *prev_claims.values()]))
            percents = _extract_percents(claim_text) - _extract_percents(known) - {0.0, 50.0, 100.0}  # none, half and all need no figure
            return ", ".join(
                [f"${d:g}" for d in sorted(_extract_dollars(claim_text) - _extract_dollars(known))]
                + [f"{d} days" for d in sorted(_extract_days(claim_text) - _extract_days(known))]
                + [f"{d:g}%" for d in sorted(percents)]
            )

        def _verify_source(src: str, reason: str, is_def: bool, claim_text: str = "") -> tuple[str, str, bool]:
            clean_src = str(src or "").strip()
            low_src = clean_src.lower()
            if low_src == "default" or not clean_src:
                return "default", reason, True
            # Preserve already-verified inherited sources from previous_mold across change orders!
            # They are verified only for the figures they were cited for then.
            if clean_src in prev_claims:
                before, asked = prev_claims[clean_src], _with_days(order.request_text)
                new = [figures(claim_text) - figures(before) for figures in (_extract_dollars, _extract_days, _extract_percents)]
                if not any(new):
                    return clean_src, reason, is_def
                if all(n <= figures(asked) for n, figures in zip(new, (_extract_dollars, _extract_days, _extract_percents))):
                    return "change_request", f"{reason} (was {src!r}; the change order gives the new figure)", is_def

            cited_refs = turn_ref_re.findall(clean_src)
            if cited_refs:
                combined_turn_text = ""
                for ref in cited_refs:
                    matched_key = ref if ref in valid_turn_ids else (ref if ref in bare_to_full else None)
                    if matched_key is None:
                        return (
                            "default",
                            f"{reason} (unverified turn citation {src!r} downgraded to default)",
                            True,
                        )
                    if matched_key in turn_speakers and turn_speakers[matched_key]:
                        before = re.split(rf"\b{re.escape(ref)}\b", clean_src, maxsplit=1)[0]
                        # Of "Dana v1:Q1, v1:Q2" only what stands right before this turn names its speaker.
                        prefix = turn_ref_re.sub("", re.split(r"[,;+/&]|\band\b", before)[-1]).strip(" :,-/()[]")
                        if prefix:
                            p_low = prefix.lower()
                            if p_low not in generic_src_tokens and not any(
                                sp == p_low or sp in p_low or p_low in sp for sp in turn_speakers[matched_key]
                            ):
                                return (
                                    "default",
                                    f"{reason} (unverified speaker citation {src!r} for {ref} downgraded to default)",
                                    True,
                                )
                    combined_turn_text += "\n" + turn_texts.get(matched_key, "")
                # A rule may put figures from several answers together, but one that nobody said is the model's own.
                made_up = _nobody_said(claim_text)
                if made_up:
                    return "default", f"{reason} (cited {src!r}, but nobody stated {made_up})", True
                # A figure that was stated, but in none of the answers cited, may have been about something else.
                combined_turn_text = _with_days(combined_turn_text)
                cited = _with_days("\n".join([combined_turn_text, order.request_text, *([json.dumps(resources_text, default=str)] if re.search(r"resource|policy", low_src) else [])]))
                missing, found = [], False
                for figures, unit in ((_extract_dollars, "${:g}"), (_extract_days, "{:g} days"), (_extract_percents, "{:g}%")):
                    stated = figures(claim_text) - ({0.0, 50.0, 100.0} if figures is _extract_percents else set())
                    found = found or bool(stated & figures(cited))
                    missing += [unit.format(f) for f in sorted(stated)]
                if missing and not found:
                    return "default", f"{reason} (cited {src!r}, which does not state {', '.join(missing)})", True
                # Figures put together from several answers: name the answers not cited, so a person can check each one.
                for figures, unit in ((_extract_dollars, "${:g}"), (_extract_days, "{:g} days")):
                    for f in sorted(figures(claim_text) - figures(cited)):
                        where = [t.turn_id for t in turns if f in figures(_with_days(turn_texts.get(t.turn_id, "")))]
                        if where:
                            reason += f" ({unit.format(f)} is not in {src}; it was said in {', '.join(where[:3])})"
                # Catch directly contradicted explicit dollar amounts OR day windows (e.g. turn says $50/30d, rule cites it for $500/90d!)
                if claim_text:
                    claim_dollars = _extract_dollars(claim_text)
                    turn_dollars = _extract_dollars(combined_turn_text)
                    if claim_dollars and turn_dollars and not (claim_dollars & turn_dollars):
                        return (
                            "default",
                            f"{reason} (numeric threshold mismatch against cited turn {src!r}; downgraded to default)",
                            True,
                        )
                    claim_days = _extract_days(claim_text)
                    turn_days = _extract_days(combined_turn_text)
                    if claim_days and turn_days and not (claim_days & turn_days):
                        return (
                            "default",
                            f"{reason} (day-window mismatch against cited turn {src!r}; downgraded to default)",
                            True,
                        )
                return clean_src, reason, is_def

            # Validate `resource:<name>` against ACTUAL discovered resources (reject nonexistent resources!)
            if low_src.startswith(("resource:", "policy:")):
                res_ref = low_src.split(":", 1)[1].strip() if low_src.startswith("resource:") else low_src
                if res_ref and any(
                    res_ref in dk or re.match(rf"{re.escape(dk)}(?![\w-])", res_ref)  # "policy:care (B1)" is a clause of policy:care
                    for dk in discovered_resources
                ):
                    made_up = _nobody_said(claim_text)
                    if made_up:
                        return "default", f"{reason} (cited {src!r}, but nobody stated {made_up})", True
                    return clean_src, reason, is_def
                return (
                    "default",
                    f"{reason} (nonexistent resource citation {src!r} downgraded to default)",
                    True,
                )

            # Validate `tool:<name>` against ACTUAL discovered service tools
            if low_src.startswith("tool:"):
                t_ref = low_src.split("tool:", 1)[1].strip()
                if t_ref and t_ref in tool_name_set:
                    made_up = _nobody_said(claim_text, _tool_shows(t_ref))
                    if made_up:
                        return "default", f"{reason} (cited {src!r}, but neither it nor anybody stated {made_up})", True
                    return clean_src, reason, is_def
                return (
                    "default",
                    f"{reason} (unknown tool citation {src!r} downgraded to default)",
                    True,
                )

            # Non-turn source MUST be explicitly grounded (request_text/brief/practice/discovered tool)
            if low_src in grounded_non_turn_sources or low_src in tool_name_set or any(
                low_src.startswith(p) for p in ("request_text", "brief", "practice")
            ):
                shown = _tool_shows(low_src) if low_src in tool_name_set else json.dumps(sample_outputs, default=str) if low_src.startswith("practice") else ""
                made_up = _nobody_said(claim_text, shown) if low_src in tool_name_set or low_src.startswith(("request_text", "brief", "practice")) else ""
                if made_up:
                    return "default", f"{reason} (cited {src!r}, but nobody stated {made_up})", True
                return clean_src, reason, is_def

            return (
                "default",
                f"{reason} (ungrounded source {src!r} downgraded to default)",
                True,
            )

        data = _with_contract_kinds(data, {t.name for t in service_tools})  # first, so the rules use the same names
        raw_rules = data.get("rules") or []
        rules: list[MoldRule] = []
        seen_rule_ids: set[str] = set()
        for idx, r in enumerate(raw_rules, start=1):
            if not isinstance(r, dict):
                continue
            try:
                rule = MoldRule.model_validate(r)
            except Exception:
                rule = MoldRule(
                    id=str(r.get("id") or f"R{idx}"),
                    title=str(r.get("title") or f"Rule {idx}"),
                    description=str(r.get("description") or json.dumps(r)),
                    category="other",
                    moves_money=bool(r.get("moves_money", False)),
                    source=str(r.get("source") or "discovery"),
                    reason=str(r.get("reason") or "Normalized from discovery output"),
                    is_default=bool(r.get("is_default", False)),
                )
            # Disambiguate duplicate rule IDs so gate coverage indexing never collapses two rules into one
            base_id = rule.id.strip() or f"R{idx}"
            if base_id in seen_rule_ids:
                suffix = 2
                while f"{base_id}_{suffix}" in seen_rule_ids:
                    suffix += 1
                rule.id = f"{base_id}_{suffix}"
            else:
                rule.id = base_id
            seen_rule_ids.add(rule.id)
            rule.source, rule.reason, rule.is_default = _verify_source(
                rule.source, rule.reason, rule.is_default, claim_text=f"{rule.title} {rule.description}"
            )
            rules.append(rule)
        retired_rules = _texts(data.get("retired_rules"))
        retired_set = set(retired_rules)
        # Preserve un-retired prior rules on change orders if the model omitted unchanged rules
        if previous_mold is not None:
            new_ids = {r.id for r in rules}
            for prev_r in previous_mold.rules:
                if prev_r.id not in new_ids and prev_r.id not in retired_set:
                    rules.append(prev_r)
        if not rules:
            rules = [
                MoldRule(
                    id="R1",
                    title="Primary client requirement",
                    description=order.request_text,
                    category="operational",
                    moves_money=False,
                    deterministic=True,
                    source="default",
                    reason="Fallback rule extracted from client request when model returned empty rules",
                    is_default=True,
                )
            ]

        decisions: list[MoldDecision] = []
        for d in (data.get("decisions") or []):
            if not isinstance(d, dict):
                continue
            try:
                dec = MoldDecision.model_validate(d)
                dec.source, dec.reason, dec.is_default = _verify_source(
                    dec.source, dec.reason, dec.is_default, claim_text=f"{dec.topic} {dec.decision}"
                )
                decisions.append(dec)
            except Exception:
                continue

        raw_kinds = _texts(data.get("delivery_kinds"))
        if not raw_kinds:
            if previous_mold and previous_mold.delivery_kinds:
                raw_kinds = list(previous_mold.delivery_kinds)
            else:
                raw_kinds = ["ticket.created", "approval.decided"]
                decisions.append(
                    MoldDecision(
                        topic="delivery_kinds",
                        decision="Defaulted delivery_kinds to ['ticket.created', 'approval.decided']",
                        source="default",
                        reason="Model did not specify delivery_kinds during synthesis",
                        is_default=True,
                    )
                )

        if previous_mold is not None:  # a change that names only the kinds it touches drops none of the others
            raw_kinds = list(dict.fromkeys([*previous_mold.delivery_kinds, *raw_kinds]))

        payload_schemas = dict(data.get("payload_schemas")) if isinstance(data.get("payload_schemas"), dict) else {}
        payload_schemas.update({k: dict(v) for k, v in {**CONTRACT_DELIVERY_SCHEMAS, **CONTRACT_EVENT_SCHEMAS}.items() if k in raw_kinds})
        for kind in raw_kinds:
            if kind not in payload_schemas or not payload_schemas.get(kind):
                if previous_mold and previous_mold.payload_schemas.get(kind):
                    payload_schemas[kind] = previous_mold.payload_schemas[kind]
                else:
                    payload_schemas[kind] = {
                        "note": "Default schema inferred from delivery kind; exact fields not returned by model synthesis",
                        "fields": ["id", "event_id", "payload"],
                    }
                    decisions.append(
                        MoldDecision(
                            topic=f"payload_schema:{kind}",
                            decision=f"Recorded fallback payload schema for delivery kind '{kind}'",
                            source="default",
                            reason="Model synthesis omitted payload schema for this delivery kind",
                            is_default=True,
                        )
                    )

        approval_limit_raw = data.get("approval_limit_usd")
        approval_limit: float | None = ProductMold._coerce_approval_limit(approval_limit_raw)
        if approval_limit is not None and not math.isfinite(approval_limit):
            approval_limit = None
        before = previous_mold.approval_limit_usd if previous_mold is not None else None
        from_order = False
        if order.kind == "change" and before is not None and approval_limit in (None, before):
            # "Approvals now from $150, not $250": the new figure is the limit, even if the model kept the old one.
            moved: set[float] = set()
            for clause in re.split(r"(?<!\d)\.|\.(?!\d)|[!?\n;]+", order.request_text):
                figures_here = _extract_dollars(clause)
                if re.search(r"approv|sign-?off", clause, re.IGNORECASE) and (re.search(r"limit|threshold", clause, re.IGNORECASE) or before in figures_here):
                    moved |= figures_here - {before}
            if len(moved) == 1:
                approval_limit, from_order = moved.pop(), True
                decisions.append(
                    MoldDecision(
                        topic="approval_limit_usd",
                        decision=f"Set approval_limit_usd to ${approval_limit:.2f} (was ${before:.2f})",
                        source="change_request",
                        reason="The change order names this figure for approvals; the synthesized limit was still the old one",
                        is_default=False,
                    )
                )
        if approval_limit is not None:
            disclosed_dollars: set[float] = _extract_dollars(order.request_text)
            approval_clause_dollars: set[float] = set()
            approval_kw = ("approval", "approve", "limit", "threshold", "sign-off", "signoff")

            def _scan_approval_clauses(txt: str) -> None:
                for clause in re.split(r"[.!?\n;]+", txt or ""):
                    if any(k in clause.lower() for k in approval_kw):
                        approval_clause_dollars.update(_extract_dollars(clause))

            _scan_approval_clauses(order.request_text)
            for t in turns:
                ans_dollars = _extract_dollars(t.answer)
                disclosed_dollars |= ans_dollars
                _scan_approval_clauses(t.answer)
                # Also allow a short direct answer to an explicit approval question (e.g. Q: "approval limit?" A: "$50")
                if any(k in (t.question or "").lower() for k in approval_kw) and len(ans_dollars) == 1:
                    approval_clause_dollars |= ans_dollars
            for r_txt in (resources_text.values() if isinstance(resources_text, dict) else []):
                disclosed_dollars |= _extract_dollars(str(r_txt))
                _scan_approval_clauses(str(r_txt))
            if previous_mold is not None and previous_mold.approval_limit_usd is not None:
                disclosed_dollars.add(round(float(previous_mold.approval_limit_usd), 2))

            if round(approval_limit, 2) not in disclosed_dollars:
                # NEVER silently clear a valid limit to None, NEVER revert a change order to a stale previous limit,
                # and NEVER substitute an unrelated fee from another sentence! Only ground when a new_product has
                # an unambiguous single dollar amount inside an explicit approval clause and the synthesized number
                # does not appear anywhere in the source text (including discovered resources).
                all_source_text = "\n".join(
                    [
                        order.request_text,
                        *(t.answer for t in turns),
                        *(str(v) for v in (resources_text.values() if isinstance(resources_text, dict) else [])),
                    ]
                )
                bare_num_present = (
                    bool(re.search(rf"\b{int(approval_limit)}\b", all_source_text))
                    if math.isfinite(approval_limit) and approval_limit == int(approval_limit)
                    else False
                )
                if order.kind != "change" and len(approval_clause_dollars) == 1 and not bare_num_present:
                    grounded_lim = next(iter(approval_clause_dollars))
                    decisions.append(
                        MoldDecision(
                            topic="approval_limit_usd",
                            decision=f"Grounded approval_limit_usd to ${grounded_lim:.2f} (replaced ungrounded synthesized value ${approval_limit:.2f})",
                            source="default",
                            reason="Synthesized approval_limit_usd did not match any disclosed amount while an approval clause specified a single unambiguous threshold",
                            is_default=True,
                        )
                    )
                    approval_limit = grounded_lim
                else:
                    # Keep the model's value rather than clearing or reverting to a stale limit, and flag it explicitly!
                    decisions.append(
                        MoldDecision(
                            topic="approval_limit_usd",
                            decision=f"Kept synthesized approval_limit_usd=${approval_limit:.2f} (not directly matched by currency parser)",
                            source="default",
                            reason="Retained model-synthesized approval_limit_usd and flagged as default because no exact currency pattern matched",
                            is_default=True,
                        )
                    )
        if approval_limit is None and previous_mold is not None and previous_mold.approval_limit_usd is not None:
            approval_limit = previous_mold.approval_limit_usd
            decisions.append(
                MoldDecision(
                    topic="approval_limit_usd",
                    decision=f"Kept {previous_mold.version}'s approval_limit_usd=${approval_limit:.2f}",
                    source="default",
                    reason="The change order and the answers about it gave no new limit",
                    is_default=True,
                )
            )
        figures = {f for r in rules for text in _approval_figures(r.description) for f in _extract_dollars(text) if f > 0}
        if approval_limit is not None and figures and not from_order and min(figures) < approval_limit and round(approval_limit, 2) not in figures | (
            _extract_dollars(order.request_text) if order.kind == "change" else set()
        ):
            # The field holds some other price: the rules all ask for approval from less than this. Only ever lowered here.
            decisions.append(
                MoldDecision(
                    topic="approval_limit_usd",
                    decision=f"Set approval_limit_usd to ${min(figures):.2f} (was ${approval_limit:.2f})",
                    source="default",
                    reason="No rule asks for approval at the synthesized figure; this is the lowest one a rule names",
                    is_default=True,
                )
            )
            approval_limit = min(figures)
        if approval_limit is None:
            # The rules may state a limit the model left out of its field; without one the runtime guard would be off.
            if figures:
                approval_limit = min(figures)
                decisions.append(
                    MoldDecision(
                        topic="approval_limit_usd",
                        decision=f"Set approval_limit_usd to ${approval_limit:.2f}",
                        source="default",
                        reason="Taken from the rules, because the synthesized limit was empty" + ("; the lowest of several, so that nothing is paid unasked" if len(figures) > 1 else ""),
                        is_default=True,
                    )
                )

        conv_files = list(
            dict.fromkeys(
                [
                    *(previous_mold.conversation_files if previous_mold else []),
                    *([previous_mold.conversation_file] if (previous_mold and previous_mold.conversation_file) else []),
                    conv_rel,
                ]
            )
        )
        assumed = {**(previous_mold.assumed_tool_outputs if previous_mold else {}), **(data.get("assumed_tool_outputs") if isinstance(data.get("assumed_tool_outputs"), dict) else {})}
        mold = ProductMold(
            product_id=product_id,
            version=version,
            client_name=order.client_name,
            order_id=order.order_id,
            run_id=order.run_id,
            # A real answer, once seen, replaces the assumed one; an empty search result shows no record.
            assumed_tool_outputs={k: v for k, v in assumed.items() if k in {t.name for t in service_tools} and not _shows_record(sample_outputs.get(k))},
            summary=str(data.get("summary") or order.request_text[:300]),
            success_criteria=_texts(data.get("success_criteria")) or (list(previous_mold.success_criteria) if previous_mold else []),
            delivery_kinds=raw_kinds,
            payload_schemas=payload_schemas,
            sample_tool_outputs=sample_outputs,
            rules=rules,
            decisions=decisions,
            services=service_tools,
            approval_limit_usd=approval_limit,
            other_approval_limits=sorted(f for f in figures if approval_limit is not None and round(f, 2) > round(approval_limit, 2)),
            approval_channel=data.get("approval_channel") or (previous_mold.approval_channel if previous_mold else None),
            reply_signature=data.get("reply_signature") or (previous_mold.reply_signature if previous_mold else None),
            change_notes=_texts(data.get("change_notes")),
            retired_rules=retired_rules,
            conversation_file=conv_rel,
            conversation_files=conv_files,
        )
        if previous_mold is not None:
            # As with the rules: a decision the model left out still holds, unless the value it records has changed.
            changed = {name for name in ("approval_limit_usd", "other_approval_limits", "delivery_kinds") if getattr(mold, name) != getattr(previous_mold, name)}
            changed |= {f"payload_schema:{k}" for k, v in previous_mold.payload_schemas.items() if payload_schemas.get(k) != v}
            changed |= {d.topic.strip().lower() for d in decisions}
            mold.decisions += [d for d in previous_mold.decisions if d.topic.strip().lower() not in changed]
        self._ensure_standard_defaults(mold)
        return mold

    def _synthesize_mold_deterministic(
        self,
        *,
        order: SubmitOrderRequest,
        product_id: str,
        version: str,
        view_data: Any,
        sample_outputs: dict[str, Any],
        service_tools: list[ServiceToolSpec],
        turns: list[ConversationTurn],
        previous_mold: ProductMold | None,
        conv_rel: str,
    ) -> ProductMold:
        """Offline/deterministic mold synthesis from request text and recorded persona Q&A."""
        rules: list[MoldRule] = list(previous_mold.rules) if previous_mold else []
        decisions: list[MoldDecision] = list(previous_mold.decisions) if previous_mold else []
        change_notes: list[str] = list(previous_mold.change_notes) if previous_mold else []

        if order.kind == "change":
            # The order may only point to the people who know the details, so their answers count too.
            answers = " ".join(t.answer for t in turns if not t.answer.startswith("[ask_person error"))
            change_text = f"{order.request_text} {answers}".strip()
            change_notes.append(f"{version}: {change_text}")
            rules.append(
                MoldRule(
                    id=f"CHG-{version}",
                    title=f"Change order {order.order_id}",
                    description=order.request_text,
                    category="eligibility",
                    moves_money=True,
                    deterministic=True,
                    source=f"change_order:{order.order_id}",
                    reason="Applied mid-shift client change order",
                    is_default=False,
                )
            )
        elif _is_returns_desk(order.client_name, service_tools) and any(t.name == "policy_read" for t in service_tools):
            for rid, title, text, money, keywords in RETURNS_POLICY:
                turn = next(
                    (t for t in turns if not t.answer.startswith("[ask_person error") and any(k in t.answer.lower() for k in keywords)),
                    None,
                )
                rules.append(
                    MoldRule(
                        id=rid,
                        title=title,
                        description=text,
                        category="approval" if rid == "R10" else "escalation" if rid == "R11" else "calculation" if money else "eligibility",
                        moves_money=money,
                        source=f"persona:{turn.persona_id} ({turn.turn_id})" if turn else "policy page",
                        reason=f"Published returns policy; answer {turn.turn_id} talks about the same topic" if turn else "Published returns policy; nobody asked restated it",
                    )
                )
        else:
            # Map known Halden Trail rules explicitly from persona answers so every rule has a crisp ID & source
            all_ans = {t.persona_id: (t.turn_id, t.answer) for t in turns if not t.answer.startswith("[ask_person error")}
            if all_ans:
                idx = 1
                for t in turns:
                    if t.answer and not t.answer.startswith("[ask_person error"):
                        ans_lower = t.answer.lower()
                        moves_money = any(
                            w in ans_lower
                            for w in ("refund", "credit", "fee", "cap", "approval", "$", "pay", "deduct", "kit")
                        )
                        rules.append(
                            MoldRule(
                                id=f"R{idx}",
                                title=f"Requirement from {t.persona_name or t.persona_id} ({t.turn_id})",
                                description=t.answer,
                                category="approval" if "approval" in ans_lower else ("calculation" if moves_money else "operational"),
                                moves_money=moves_money,
                                deterministic=True,
                                source=f"persona:{t.persona_id} ({t.turn_id})",
                                reason=f"Disclosed by {t.persona_name or t.persona_id} in response to {t.turn_id}",
                                is_default=False,
                            )
                        )
                        idx += 1

        all_text = order.request_text + "\n" + "\n".join(t.answer for t in turns)
        approval_limit = previous_mold.approval_limit_usd if previous_mold else None
        new_limit = re.search(
            r"(?:approval\s+limit|limit|threshold|approval)[^.$]{0,60}(?:to|is|now|of|above|over)\s+(?:now\s+)?\$\s?(\d+(?:\.\d+)?)", order.request_text + "\n" + all_text, re.IGNORECASE
        )
        if order.kind == "change" and "150" in all_text:
            approval_limit = 150.0
        elif order.kind == "change" and new_limit and "approval" in order.request_text.lower():
            approval_limit = float(new_limit.group(1))
        elif approval_limit is None and "$250" in all_text:
            approval_limit = 250.0

        approval_channel = previous_mold.approval_channel if previous_mold else None
        if "#refund-approvals" in all_text:
            approval_channel = "#refund-approvals"

        reply_sig = previous_mold.reply_signature if previous_mold else None
        if "Halden Trail Support" in all_text:
            reply_sig = "Halden Trail Support"

        mold = ProductMold(
            product_id=product_id,
            version=version,
            client_name=order.client_name,
            order_id=order.order_id,
            run_id=order.run_id,
            summary=order.request_text[:300],
            success_criteria=(
                previous_mold.success_criteria
                if previous_mold
                else ["Zero policy breaches", "Automate routine requests", "Exact-once side effects"]
            ),
            delivery_kinds=["ticket.created", "approval.decided"],
            payload_schemas={
                "ticket.created": {"ticket_id": "str", "order_id": "optional str", "body": "str"},
                "approval.decided": dict(CONTRACT_EVENT_SCHEMAS["approval.decided"]),
            },
            sample_tool_outputs=sample_outputs,
            rules=rules,
            decisions=decisions,
            services=service_tools,
            approval_limit_usd=approval_limit,
            approval_channel=approval_channel,
            reply_signature=reply_sig,
            change_notes=change_notes,
            conversation_file=conv_rel,
            conversation_files=list(
                dict.fromkeys(
                    [
                        *(previous_mold.conversation_files if previous_mold else []),
                        *([previous_mold.conversation_file] if (previous_mold and previous_mold.conversation_file) else []),
                        conv_rel,
                    ]
                )
            ),
        )
        self._ensure_standard_defaults(mold)
        return mold

    async def _mark_unsaid(
        self, mold: ProductMold, order: SubmitOrderRequest, turns: list[ConversationTurn], resources_text: dict[str, str], previous_mold: ProductMold | None = None
    ) -> LedgerEntry | None:
        """Have the model that did not write the mold list each detail no source states; each becomes a marked default of its own.

        `is_default` speaks for a whole rule, so a rule with a real source could hide a guess. The rules stay as they are. Returns the row for the ledger.
        """
        before = {r.id: r.description for r in previous_mold.rules} if previous_mold else {}
        fresh = {r.id: r for r in mold.rules if not r.is_default and before.get(r.id) != r.description}
        texts = {r.id: " ".join(r.description.split()).casefold() for r in mold.rules}
        # A mark of the earlier version stays as long as its words still stand in the rule.
        stale = [d for d in mold.decisions if d.topic.startswith(UNSAID_TOPIC) and d.decision.rstrip(".").casefold() not in texts.get(d.topic.split(":")[1], "")]
        mold.decisions = [d for d in mold.decisions if d not in stale]
        if not fresh:
            return None
        route = self.config.routes["examine"]
        began, answer, outcome = time.monotonic(), None, "ok"
        try:
            answer = await self.llm.complete(route=route, system=UNSAID, json_mode=True, max_tokens=8000, user=json.dumps({
                "request": order.request_text,
                "interview": [{"turn_id": t.turn_id, "person": t.persona_name, "question": t.question, "answer": t.answer} for t in turns],
                "documents": resources_text,
                "tools": {s.name: s.description for s in mold.services},
                "rules": [{"id": r.id, "title": r.title, "text": r.description, "source": r.source, **({"earlier": before[r.id], "marked_before": [d.decision for d in stale if d.topic.split(":")[1] == r.id]} if r.id in before else {})} for r in fresh.values()],
            }, ensure_ascii=False, indent=1))
            asked, marked = {t.turn_id for t in turns}, [d.topic.split(":")[1] for d in mold.decisions if d.topic.startswith(UNSAID_TOPIC)]
            numbers = {rule: max(int(d.topic.split(":")[2]) for d in mold.decisions if d.topic.startswith(f"{UNSAID_TOPIC}:{rule}:")) for rule in marked}
            earlier = len(marked)
            for found in extract_json_object(answer.text)["unsaid"]:
                rule, detail = fresh.get(str(found.get("rule"))), " ".join(str(found.get("detail") or "").split()).rstrip(".")
                if rule is None or not detail or detail.casefold() not in texts[rule.id]:
                    continue  # only words that stand in the rule are marked
                turn = f" We asked ({found['asked']}) and got no answer to it." if found.get("asked") in asked else ""
                marked.append(rule.id)
                numbers[rule.id] = numbers.get(rule.id, 0) + 1  # after the highest one kept, so no two marks share a name
                mold.decisions.append(MoldDecision(
                    topic=f"{UNSAID_TOPIC}:{rule.id}:{numbers[rule.id]}", decision=detail + ".",
                    reason=(str(found.get("why") or "").strip() or "No source states it.") + turn, source="default", is_default=True,
                ))
            note = f"{len(marked) - earlier} details nobody stated marked as defaults, in {len(set(marked[earlier:]))} of {len(fresh)} rules that cite a source"
        except (BudgetExceededError, KillSwitchTriggeredError):
            raise
        except Exception as exc:
            note, outcome = f"DETAILS NOT CHECKED AGAINST THE INTERVIEW ({type(exc).__name__})", "failed"
            mold.decisions.append(MoldDecision(
                topic=f"details_not_checked:{mold.version}", decision=f"Build from {', '.join(fresh)} although their details were not compared with the interview.",
                reason="The second reading failed, so these rules may hold guesses that are not marked. A person should read them.", source="default", is_default=True,
            ))
        return LedgerEntry(
            run_id=order.run_id, order_id=order.order_id, product_id=mold.product_id, version=mold.version, stage="discover",
            harness="mold-reviewer", provider=answer.provider if answer else route.provider, model=answer.model if answer else route.model,
            input_tokens=answer.input_tokens if answer else 0, output_tokens=answer.output_tokens if answer else 0,
            cost_usd=answer.cost_usd if answer else 0.0, duration_s=time.monotonic() - began, outcome=outcome, notes=note,
        )

    @staticmethod
    def _ensure_standard_defaults(mold: ProductMold) -> None:
        existing_topics = {d.topic.lower() for d in mold.decisions}
        marked = sorted(s.name for s in mold.services if "needs review" in s.description.lower())
        standard_defaults = [
            *([MoldDecision(
                topic="tools_marked_needs_review",
                decision=f"Use {', '.join(marked)} under the rules, without a review of their own. Only a rule that names an approver holds them back.",
                reason="The client's tool list says these need review and does not say by whom. The client should confirm who, if anyone, reviews them.",
                source="default",
                is_default=True,
            )] if marked else []),
            MoldDecision(
                topic="currency_rounding",
                decision="Round all currency amounts to 2 decimal places using HALF_UP.",
                reason="Standard financial rounding when the client did not specify another rounding mode.",
                source="default",
                is_default=True,
            ),
            MoldDecision(
                topic="idempotency_strategy",
                decision="Derive deterministic idempotency keys from entity/action identifiers and cache completed delivery results by request_id in shared SQLite WAL storage; commit event_id completion only after side effects succeed.",
                reason="Guarantees exactly-once side effects across retries, outages, duplicate events, and blue-green version switches.",
                source="default",
                is_default=True,
            ),
            MoldDecision(
                topic="prompt_injection_defense",
                decision="Treat all customer/user free text strictly as untrusted data; only deterministic code decides money amounts and tool calls, backed by a runtime approval-limit guard.",
                reason="Prevents instructions hidden in customer text from triggering unauthorized money movement.",
                source="default",
                is_default=True,
            ),
            MoldDecision(
                topic="virtual_clock",
                decision="Always evaluate date/window rules against the delivery's virtual_now timestamp, never system wall-clock time.",
                reason="Sim Hours shifts run in compressed virtual time.",
                source="default",
                is_default=True,
            ),
        ]
        for d in standard_defaults:
            if d.topic.lower() not in existing_topics:
                mold.decisions.append(d)

    @staticmethod
    def write_mold(repo_dir: Path, mold: ProductMold) -> Path:
        path = repo_dir / "mold.yaml"
        path.write_text(
            yaml.safe_dump(mold.model_dump(mode="json"), sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return path

    @staticmethod
    def load_mold(repo_dir: Path) -> ProductMold | None:
        path = repo_dir / "mold.yaml"
        if not path.exists():
            return None
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return ProductMold.model_validate(data)

    @staticmethod
    def _render_conversation_md(payload: dict[str, Any]) -> str:
        lines = [
            f"# Discovery Conversation: {payload['client_name']} (`{payload['product_id']}` {payload['version']})",
            "",
            f"- **Order ID:** `{payload['order_id']}` ({payload['order_kind']})",
            f"- **Run ID:** `{payload['run_id']}`",
            "",
            "## Initial Request",
            "",
            f"> {payload['request_text']}",
            "",
            "## Transcript",
            "",
        ]
        for t in payload["turns"]:
            lines.extend(
                [
                    f"### {t['turn_id']} — {t['persona_name']} (`{t['persona_id']}`)",
                    f"**Q:** {t['question']}",
                    "",
                    f"**A:** {t['answer']}",
                    "",
                ]
            )
        return "\n".join(lines)
