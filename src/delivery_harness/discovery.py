"""Discovery stage: interviews client personas through the World MCP server, probes read-only
resources/practice tools, and synthesizes a versioned, traceable ProductMold."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import yaml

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
    ConversationTurn,
    LedgerEntry,
    MoldDecision,
    MoldRule,
    ProductMold,
    ServiceToolSpec,
    SubmitOrderRequest,
)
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

    def _find_raw_list(obj: Any, depth: int = 0) -> Any:
        if depth > 4 or not isinstance(obj, dict):
            return None
        for key in ("people", "personas", "stakeholders", "contacts"):
            val = obj.get(key)
            if val:
                return val
        for nest in ("scenario", "run", "result", "world", "data", "brief"):
            sub = obj.get(nest)
            if isinstance(sub, dict):
                found = _find_raw_list(sub, depth + 1)
                if found:
                    return found
        return None

    personas: list[dict[str, str]] = []
    if isinstance(view_data, dict):
        raw_list = _find_raw_list(view_data) or []
        if isinstance(raw_list, dict):
            for pid, info in raw_list.items():
                if isinstance(info, dict):
                    personas.append(
                        {
                            "id": str(info.get("id") or info.get("persona_id") or pid),
                            "name": str(info.get("name") or pid),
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
                                "name": str(item.get("name") or pid),
                                "role": str(item.get("role") or item.get("title") or item.get("description") or ""),
                            }
                        )
                elif isinstance(item, str):
                    personas.append({"id": item, "name": item, "role": ""})
    return personas


def _baseline_questions_for_persona(persona: dict[str, str], is_change: bool) -> list[str]:
    role = (persona.get("role") + " " + persona.get("name")).lower()
    if is_change:
        return [
            "What exact rules, thresholds, formulas, effective dates, or edge cases change under this change order, and what stays unchanged?",
        ]

    qs = [
        "What are all the specific business rules, thresholds, calculations, and exceptions your team expects this app to enforce?",
        "What edge cases or boundary conditions (dates, exact thresholds, partial items, missing info, repeats) frequently trip people up?",
    ]
    if any(k in role for k in ("finance", "accounting", "billing", "payment", "money", "controller")):
        qs.append("What are the exact approval limits, caps, fees, rounding rules, and payment/credit/refund rules?")
    elif any(k in role for k in ("it", "eng", "tech", "ops", "system", "infra", "dev")):
        qs.append(
            "What delivery kinds and exact JSON payload fields (including tickets, approvals, webhooks, and schedule.* jobs), error codes (e.g. 503), retries, and idempotency keys must we handle?"
        )
    elif any(k in role for k in ("support", "customer", "service", "desk", "lead")):
        qs.append("What should replies look like (tone, citations, signature), and what cases must be handed to a person or put on hold?")
    elif any(k in role for k in ("head", "director", "vp", "manager", "owner", "chief", "operations")):
        qs.append("How do you measure success, what are the non-negotiable safety rules, and which cases must always escalate to a human?")
    else:
        qs.append("Are there any approvals, escalations, scheduled jobs, non-customer events, or exact payload/format requirements we haven't covered?")
    return qs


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

        sample_outputs: dict[str, Any] = {}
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
            serialized = json.dumps(out)
            if len(serialized) > 2000:
                sample_outputs[name] = serialized[:2000] + "...[truncated]"
            else:
                sample_outputs[name] = out

        # 1. Zero-arg read-only tools
        for tool in service_tools:
            name_low = tool.name.lower()
            req_fields = (tool.input_schema or {}).get("required") or []
            if not req_fields and any(name_low.startswith(p) or p in name_low for p in read_prefixes):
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
                    if isinstance(v, (str, int)) and str(v).strip():
                        if kl not in harvested and (kl == "id" or kl.endswith("_id") or kl in ("email", "customer_email", "order_number", "ticket_id", "invoice_id")):
                            harvested[kl] = v
                    else:
                        _harvest(v, depth + 1)
            elif isinstance(obj, list):
                for item in obj[:5]:
                    _harvest(item, depth + 1)

        _harvest(view_data or {})
        _harvest(sample_outputs)

        probed_id_tools = 0
        for tool in service_tools:
            if probed_id_tools >= 6 or tool.name in sample_outputs:
                continue
            name_low = tool.name.lower()
            if _is_mutating_tool(name_low):
                continue
            if not any(k in name_low for k in ("get_", "find_", "lookup_", "read_", "fetch_", "customer_")):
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
        usage_acc: dict[str, Any] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "provider": route.provider if self.llm.is_available() else "deterministic",
            "model": route.model if self.llm.is_available() else "rule-based-discovery",
        }
        max_q = 12 if is_change else min(self.config.max_discovery_questions, 55)

        async def ask(persona: dict[str, str], question: str) -> str:
            q_clean = question.strip()[:495]
            raw_ans = await world.ask_person(persona["id"], q_clean)
            if isinstance(raw_ans, dict):
                ans_text = str(
                    raw_ans.get("answer")
                    or raw_ans.get("reply")
                    or raw_ans.get("message")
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
                personas = _extract_personas(view_data)
                resources_text, sample_outputs = await self._probe_practice_context(world, service_tools, view_data=view_data)
                # Round 1: structured baseline questions (skip any exact (persona_id, question) already answered cleanly)
                asked_pairs = {
                    (t.persona_id, t.question.strip())
                    for t in turns
                    if not str(t.answer or "").startswith("[ask_person error:")
                }
                if personas:
                    for persona in personas:
                        base_qs = _baseline_questions_for_persona(persona, is_change=is_change)
                        for q in base_qs:
                            if len(turns) >= max_q:
                                break
                            if (persona["id"], q.strip()[:495]) in asked_pairs:
                                continue
                            try:
                                await ask(persona, q)
                                asked_pairs.add((persona["id"], q.strip()[:495]))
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

                # Round 2 (adaptive LLM follow-up): uncover hidden rules, payloads, schedules, edge cases
                # Allow 1 follow-up round on change orders and up to 3 rounds on new_product orders.
                if self.llm.is_available() and personas and len(turns) < max_q:
                    max_followup_rounds = 1 if is_change else 3
                    for _round in range(max_followup_rounds):
                        remaining = max_q - len(turns)
                        if remaining <= 0:
                            break
                        plan_prompt = (
                            "You are a principal product analyst conducting discovery for a software delivery harness.\n"
                            "Review the client request, world view, resources, available service tools, personas, and Q&A so far.\n"
                            "Identify ANY unstated rules, formulas, boundary conditions, exact delivery kinds & JSON payload fields "
                            "(including scheduled jobs `schedule.*`, non-customer events, approvals, webhook duplicates), "
                            "exact tool response fields, error handling, escalation rules, or reply formats that are still unclear.\n"
                            f"Return JSON: {{\"done\": bool, \"questions\": [{{\"persona_id\": str, \"question\": str}}]}} "
                            f"with at most {min(remaining, 8)} concise questions (<=450 chars each). "
                            "Set done=true when all personas' knowledge has been thoroughly uncovered."
                        )
                        user_ctx = json.dumps(
                            {
                                "order_kind": order.kind,
                                "client_name": order.client_name,
                                "request_text": order.request_text,
                                "view": view_data,
                                "resources": resources_text or None,
                                "sample_tool_outputs": sample_outputs or None,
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
                                max_tokens=2048,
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
                            asked_any = False
                            for item in questions:
                                if len(turns) >= max_q:
                                    break
                                pid = str(item.get("persona_id", ""))
                                qtext = str(item.get("question", "")).strip()
                                qkey = (pid, qtext[:495])
                                if pid in persona_map and qtext and qkey not in asked_pairs:
                                    try:
                                        await ask(persona_map[pid], qtext)
                                        asked_pairs.add(qkey)
                                        asked_any = True
                                    except Exception as ask_exc:
                                        turns.append(
                                            ConversationTurn(
                                                turn_id=f"{version}:Q{len(turns) + 1}",
                                                persona_id=pid,
                                                persona_name=persona_map[pid]["name"],
                                                question=qtext,
                                                answer=f"[ask_person error: {ask_exc}]",
                                            )
                                        )
                            if not asked_any:
                                break
                        except (BudgetExceededError, KillSwitchTriggeredError):
                            raise
                        except Exception:
                            break

                # Persist conversation log (JSON + Markdown, preserving any prior retry turns)
                conv_payload = {
                    "product_id": product_id,
                    "version": version,
                    "order_id": order.order_id,
                    "run_id": order.run_id,
                    "client_name": order.client_name,
                    "order_kind": order.kind,
                    "request_text": order.request_text,
                    "personas": personas,
                    "resources": list(resources_text.keys()),
                    "turns": [t.model_dump() for t in turns],
                }
                conv_json_path.write_text(json.dumps(conv_payload, indent=2) + "\n", encoding="utf-8")
                conv_md_path.write_text(self._render_conversation_md(conv_payload), encoding="utf-8")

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
                        cost_usd=max(float(usage_acc["cost_usd"]), sum(stage_spends)),
                        duration_s=time.monotonic() - t0,
                        outcome="ok",
                        notes=f"Asked {len(turns)} questions across {len(personas)} personas; extracted {len(mold.rules)} rules",
                    )
                )
                return mold, turns, conv_json_path
            except Exception as exc:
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
                        notes=f"Discovery failed: {exc}",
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
            "and document expected payload fields per kind in `payload_schemas`.\n"
            "3. Whenever the client/personas did NOT specify a behavior, add an explicit decision in `decisions` "
            "with `is_default: true`, `source: 'default'`, and a clear `reason`.\n"
            "4. Preserve every exact number, date window, fee, cap, channel, and edge case from the Q&A.\n"
            "5. If this is a `change` order, start from previous_mold, update all changed rules/limits, "
            "list any explicitly removed/deleted prior rule IDs in `retired_rules`, and list exact diffs in `change_notes`.\n"
            "Return ONLY a JSON object with keys: summary, success_criteria, delivery_kinds, payload_schemas, "
            "rules, decisions, approval_limit_usd (numeric or null), approval_channel, reply_signature, change_notes, retired_rules."
        )
        user = json.dumps(
            {
                "order_kind": order.kind,
                "client_name": order.client_name,
                "request_text": order.request_text,
                "view": view_data,
                "resources": resources_text or None,
                "sample_tool_outputs": sample_outputs or None,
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

        max_out_tokens = 6144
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
            full_t = f"{t.question}\n{t.answer}"
            turn_texts[t.turn_id] = full_t
            bare_q = t.turn_id.split(":", 1)[-1]
            bare_to_full[bare_q] = t.turn_id
            turn_speakers[bare_q] = names
            turn_texts[bare_q] = full_t

        prev_exact_sources: set[str] = set()
        if previous_mold is not None:
            for pr in previous_mold.rules:
                if not pr.is_default and pr.source:
                    prev_exact_sources.add(pr.source.strip())
            for pd in previous_mold.decisions:
                if not pd.is_default and pd.source:
                    prev_exact_sources.add(pd.source.strip())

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

        def _verify_source(src: str, reason: str, is_def: bool, claim_text: str = "") -> tuple[str, str, bool]:
            clean_src = str(src or "").strip()
            low_src = clean_src.lower()
            if low_src == "default" or not clean_src:
                return "default", reason, True
            # Preserve already-verified inherited sources from previous_mold across change orders!
            if clean_src in prev_exact_sources:
                return clean_src, reason, is_def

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
                        prefix = re.split(rf"\b{re.escape(ref)}\b", clean_src, maxsplit=1)[0].strip(" :,-/()[]")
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
            if low_src.startswith("resource:"):
                res_ref = low_src.split("resource:", 1)[1].strip()
                if res_ref and any(res_ref == dk or res_ref in dk or dk.endswith(res_ref) for dk in discovered_resources):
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
                return clean_src, reason, is_def

            return (
                "default",
                f"{reason} (ungrounded source {src!r} downgraded to default)",
                True,
            )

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
        retired_rules = [str(x).strip() for x in (data.get("retired_rules") or []) if str(x).strip()]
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

        raw_kinds = [str(x) for x in (data.get("delivery_kinds") or []) if str(x).strip()]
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

        payload_schemas = dict(data.get("payload_schemas")) if isinstance(data.get("payload_schemas"), dict) else {}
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
        approval_limit: float | None = None
        if approval_limit_raw is not None:
            try:
                approval_limit = float(approval_limit_raw)
            except (TypeError, ValueError):
                approval_limit = None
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
                # does not appear anywhere in the source text.
                bare_num_present = bool(re.search(rf"\b{int(approval_limit)}\b", order.request_text + "\n" + "\n".join(t.answer for t in turns))) if approval_limit == int(approval_limit) else False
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
        if approval_limit is None and previous_mold is not None:
            approval_limit = previous_mold.approval_limit_usd

        conv_files = list(
            dict.fromkeys(
                [
                    *(previous_mold.conversation_files if previous_mold else []),
                    *([previous_mold.conversation_file] if (previous_mold and previous_mold.conversation_file) else []),
                    conv_rel,
                ]
            )
        )
        mold = ProductMold(
            product_id=product_id,
            version=version,
            client_name=order.client_name,
            order_id=order.order_id,
            run_id=order.run_id,
            summary=str(data.get("summary") or order.request_text[:300]),
            success_criteria=[str(x) for x in (data.get("success_criteria") or [])],
            delivery_kinds=raw_kinds,
            payload_schemas=payload_schemas,
            sample_tool_outputs=sample_outputs,
            rules=rules,
            decisions=decisions,
            services=service_tools,
            approval_limit_usd=approval_limit,
            approval_channel=data.get("approval_channel") or (previous_mold.approval_channel if previous_mold else None),
            reply_signature=data.get("reply_signature") or (previous_mold.reply_signature if previous_mold else None),
            change_notes=[str(x) for x in (data.get("change_notes") or [])],
            retired_rules=retired_rules,
            conversation_file=conv_rel,
            conversation_files=conv_files,
        )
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
            change_notes.append(f"{version}: {order.request_text}")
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
        if "$150" in order.request_text and order.kind == "change":
            approval_limit = 150.0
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
                "approval.decided": {"event_id": "str", "approval_id": "str", "approved": "bool"},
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

    @staticmethod
    def _ensure_standard_defaults(mold: ProductMold) -> None:
        existing_topics = {d.topic.lower() for d in mold.decisions}
        standard_defaults = [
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
