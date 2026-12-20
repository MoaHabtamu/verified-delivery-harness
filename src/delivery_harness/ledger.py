"""Append-only JSONL Ledger, Deliveries logger, and exact report generator for RESULTS.md & RELEASES.md."""

from __future__ import annotations

import json
import threading
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from delivery_harness.models import DeliveryLogEntry, LedgerEntry, ReleaseRecord


def _ms_between(start: str, end: str) -> float:
    start_at, end_at = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (start, end))
    return max(0.0, (end_at - start_at).total_seconds() * 1000.0)


EVENT_KINDS = frozenset({"approval.decided", "refund.settled", "teamchat.decided", "payments.settled"})
RETRIED = ":retry"  # added to the request id in the row for a delivery the app finished in the background


def _one_per_delivery(rows: list[DeliveryLogEntry]) -> list[DeliveryLogEntry]:
    """One entry for a delivery however often it was tried: the final outcome, the time until then, and the cost of every try."""
    out: list[DeliveryLogEntry] = []
    place: dict[tuple[str, str, str], int] = {}
    for d in rows:
        if d.cached_replay:
            continue  # a repeat answered from memory is no new work
        key = (d.run_id, d.product_id, d.request_id.removesuffix(RETRIED))
        if key in place and d.served_by_version != "harness-hold":
            first = out[place[key]]
            out[place[key]] = d.model_copy(update={
                "request_id": first.request_id,
                "latency_ms": first.latency_ms + _ms_between(first.timestamp, d.timestamp),
                **{k: getattr(first, k) + getattr(d, k) for k in ("cost_usd", "input_tokens", "output_tokens")},
            })
            continue
        if d.served_by_version != "harness-hold":
            place[key] = len(out)
        out.append(d)
    return out


class LedgerStore:
    """Persists stage-run ledger entries, routing decisions, deliveries, and releases."""

    def __init__(
        self,
        ledger_dir: Path,
        deliveries_dir: Path,
        base_dir: Path,
    ) -> None:
        self.ledger_dir = ledger_dir
        self.deliveries_dir = deliveries_dir
        self.base_dir = base_dir
        self._lock = threading.RLock()
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        self.deliveries_dir.mkdir(parents=True, exist_ok=True)

    @property
    def ledger_file(self) -> Path:
        return self.ledger_dir / "stages.jsonl"

    @property
    def routing_changes_file(self) -> Path:
        return self.ledger_dir / "routing_changes.jsonl"

    @property
    def releases_file(self) -> Path:
        return self.ledger_dir / "releases.jsonl"

    def record_stage(self, entry: LedgerEntry) -> None:
        with self._lock:
            with self.ledger_file.open("a", encoding="utf-8") as f:
                f.write(entry.model_dump_json() + "\n")

    def load_stages(self) -> list[LedgerEntry]:
        with self._lock:
            if not self.ledger_file.exists():
                return []
            entries: list[LedgerEntry] = []
            for line in self.ledger_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    entries.append(LedgerEntry.model_validate_json(line))
            return entries

    def record_routing_change(
        self,
        *,
        timestamp: str,
        stage: str,
        previous: str,
        new: str,
        reason: str,
        measured_effect: str,
    ) -> None:
        record = {
            "timestamp": timestamp,
            "stage": stage,
            "previous": previous,
            "new": new,
            "reason": reason,
            "measured_effect": measured_effect,
        }
        with self._lock:
            with self.routing_changes_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")

    def load_routing_changes(self) -> list[dict]:
        with self._lock:
            if not self.routing_changes_file.exists():
                return []
            out = []
            for line in self.routing_changes_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    out.append(json.loads(line))
            return out

    def record_delivery(self, entry: DeliveryLogEntry) -> None:
        path = self.deliveries_dir / f"{entry.run_id}.jsonl"
        with self._lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(entry.model_dump_json() + "\n")

    def load_deliveries(self, run_id: str | None = None) -> list[DeliveryLogEntry]:
        with self._lock:
            files = (
                [self.deliveries_dir / f"{run_id}.jsonl"]
                if run_id
                else sorted(self.deliveries_dir.glob("*.jsonl"))
            )
            entries: list[DeliveryLogEntry] = []
            for path in files:
                if not path.exists():
                    continue
                for line in path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line:
                        entries.append(DeliveryLogEntry.model_validate_json(line))
            return entries

    def record_release(self, release: ReleaseRecord) -> None:
        with self._lock:
            with self.releases_file.open("a", encoding="utf-8") as f:
                f.write(release.model_dump_json() + "\n")
            self.write_releases_md()

    def load_releases(self) -> list[ReleaseRecord]:
        with self._lock:
            if not self.releases_file.exists():
                return []
            out = []
            for line in self.releases_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    out.append(ReleaseRecord.model_validate_json(line))
            return out

    def write_releases_md(self) -> Path:
        with self._lock:
            releases = self.load_releases()
            lines = [
                "# Releases",
                "",
                "Generated directly from `ledger/releases.jsonl`.",
                "",
                "| Product | Version | Commit SHA | Timestamp (UTC) | Sim Hours Run | Order ID | Notes |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
            for r in releases:
                lines.append(
                    f"| `{r.product_id}` | `{r.version}` | `{r.commit_sha}` | {r.timestamp} | `{r.run_id}` | `{r.order_id}` | {r.notes} |"
                )
            if not releases:
                lines.append("| *(none yet)* | - | - | - | - | - | - |")
            out_path = self.base_dir / "RELEASES.md"
            tmp_path = out_path.with_suffix(".md.tmp")
            tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp_path.replace(out_path)
            return out_path

    def write_results_md(self) -> Path:
        with self._lock:
            return self._write_results_md_locked()

    def _write_results_md_locked(self) -> Path:
        stages = self.load_stages()
        releases = self.load_releases()
        logged = self.load_deliveries()
        rows = _one_per_delivery(logged)
        repeats = Counter((d.run_id, d.product_id) for d in logged if d.cached_replay)
        # A delivery held during a change has a second row, from the version that served it. Count it once, from arrival to completion;
        # if that row never came, the held row is the delivery.
        holds = {(d.run_id, d.product_id, d.request_id): d for d in rows if d.served_by_version == "harness-hold"}
        deliveries, held, finished = [], len(holds), []
        for d in rows:
            hold = holds.pop((d.run_id, d.product_id, d.request_id.removesuffix(":after-change")), None) if d.request_id.endswith(":after-change") else None
            if d.served_by_version != "harness-hold":
                deliveries.append(d.model_copy(update={"latency_ms": hold.latency_ms + _ms_between(hold.timestamp, d.timestamp)}) if hold else d)
                if hold:
                    finished.append((hold, deliveries[-1]))
        deliveries += holds.values()
        events = sum(d.kind in EVENT_KINDS or d.request_id.startswith("event:") for d in deliveries)
        routing_changes = self.load_routing_changes()

        accepted_keys = {(r.product_id, r.version, r.order_id) for r in releases}
        by_stage: dict[str, list[LedgerEntry]] = defaultdict(list)
        by_order: dict[tuple[str, str, str], list[LedgerEntry]] = defaultdict(list)
        total_stage_cost = 0.0
        total_stage_time = 0.0
        total_in = 0
        total_out = 0

        for s in stages:
            by_stage[s.stage].append(s)
            by_order[(s.product_id, s.version, s.order_id)].append(s)
            total_stage_cost += s.cost_usd
            total_stage_time += s.duration_s
            total_in += s.input_tokens
            total_out += s.output_tokens

        total_delivery_cost = sum(d.cost_usd for d in deliveries)
        avg_cost_per_delivery = (total_delivery_cost / len(deliveries)) if deliveries else 0.0

        lines = [
            "# Results",
            "",
            "Computed directly from `ledger/stages.jsonl`, `ledger/releases.jsonl` and `deliveries/*.jsonl`; the routing changes are from `ledger/routing_changes.jsonl`.",
            "",
            "## Totals",
            "",
            f"- **Stage runs recorded:** {len(stages)}",
            f"- **Accepted releases:** {len(releases)}",
            f"- **Total build tokens:** {total_in:,} input / {total_out:,} output",
            f"- **Total build/stage cost (USD):** ${total_stage_cost:.7f}",
            f"- **Total build/stage time (s):** {total_stage_time:.2f}s",
            f"- **Total deliveries served:** {len(deliveries)}" + (f" ({held} of them held first, during a change)" if held else "")
            + f". Each is counted once however often it was tried; {sum(repeats.values())} repeats answered from memory are left out, and {events} are events (an approval decided, a refund settled).",
            f"- **Total delivery model cost (USD):** ${total_delivery_cost:.7f}",
            f"- **Avg cost per delivery (USD):** ${avg_cost_per_delivery:.7f}",
            "",
            "Costs have seven decimals, as fine as the ledger's own, so the rows add up to the totals exactly. Times are rounded row by row, so a column of them can add up to a few hundredths of a second more or less than its total. An average is rounded too.",
            "",
            "## Cost and Time per Stage",
            "",
            "| Stage | Runs | Input Tokens | Output Tokens | Total Cost (USD) | Avg Cost (USD) | Total Time (s) | Avg Time (s) |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for stage_name in sorted(by_stage):
            items = by_stage[stage_name]
            n = len(items)
            c = sum(i.cost_usd for i in items)
            t = sum(i.duration_s for i in items)
            it = sum(i.input_tokens for i in items)
            ot = sum(i.output_tokens for i in items)
            lines.append(
                f"| `{stage_name}` | {n} | {it:,} | {ot:,} | ${c:.7f} | ${c / n:.7f} | {t:.2f} | {t / n:.2f} |"
            )

        if stages:
            lines.append(f"| **All** | {len(stages)} | {total_in:,} | {total_out:,} | ${total_stage_cost:.7f} | ${total_stage_cost / len(stages):.7f} | {total_stage_time:.2f} | {total_stage_time / len(stages):.2f} |")

        lines.extend(
            [
                "",
                "## Cost and Time per Accepted Release / Change",
                "",
                "| Product | Version | Order ID | Commit SHA | Stages | Cost (USD) | Time (s) |",
                "| :--- | :--- | :--- | :--- | ---: | ---: | ---: |",
            ]
        )
        for rel in releases:
            key = (rel.product_id, rel.version, rel.order_id)
            items = by_order.get(key, [])
            c = sum(i.cost_usd for i in items)
            t = sum(i.duration_s for i in items)
            lines.append(
                f"| `{rel.product_id}` | `{rel.version}` | `{rel.order_id}` | `{rel.commit_sha[:12]}` | {len(items)} | ${c:.7f} | {t:.2f} |"
            )
        if not releases:
            lines.append("| *(no accepted releases yet)* | - | - | - | 0 | $0.0000000 | 0.00 |")

        # Also list rejected/failed orders transparently if any exist
        rejected_keys = [k for k in sorted(by_order) if k not in accepted_keys]
        if rejected_keys:
            lines.extend(
                [
                    "",
                    "## Unaccepted / In-Progress Orders",
                    "",
                    "| Product | Version | Order ID | Stages | Cost (USD) | Time (s) |",
                    "| :--- | :--- | :--- | ---: | ---: | ---: |",
                ]
            )
            for key in rejected_keys:
                pid, ver, oid = key
                items = by_order[key]
                c = sum(i.cost_usd for i in items)
                t = sum(i.duration_s for i in items)
                lines.append(f"| `{pid}` | `{ver}` | `{oid}` | {len(items)} | ${c:.7f} | {t:.2f} |")

        lines.extend(
            [
                "",
                "## Deliveries Summary (with Cost per Delivery)",
                "",
                "| Run ID | Product | Deliveries | Handled | Deferred | Rejected | Errors | Avg Latency (ms) | Replays Cached | Total Cost (USD) | Cost / Delivery (USD) |",
                "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        by_run: dict[tuple[str, str], list[DeliveryLogEntry]] = defaultdict(list)
        for d in deliveries:
            by_run[(d.run_id, d.product_id)].append(d)
        for (rid, pid), items in sorted(by_run.items()):
            handled = sum(1 for i in items if i.status == "handled")
            deferred = sum(1 for i in items if i.status == "deferred")
            rejected = sum(1 for i in items if i.status == "rejected")
            errors = sum(1 for i in items if i.status == "error")
            replays = repeats[(rid, pid)]
            avg_lat = sum(i.latency_ms for i in items) / len(items) if items else 0.0
            tot_c = sum(i.cost_usd for i in items)
            cpd = tot_c / len(items) if items else 0.0
            lines.append(
                f"| `{rid}` | `{pid}` | {len(items)} | {handled} | {deferred} | {rejected} | {errors} | {avg_lat:.1f} | {replays} | ${tot_c:.7f} | ${cpd:.7f} |"
            )
        if not by_run:
            lines.append("| *(no deliveries yet)* | - | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | $0.0000000 | $0.0000000 |")
        note = self.ledger_dir / "results_note.md"  # corrections to past records, which are never rewritten
        if note.exists():
            lines += ["", note.read_text(encoding="utf-8").strip()]

        routes = self.ledger_dir / "routing_note.md"  # changes made in code or settings, with effects summed from the stage rows
        lines += ["", "## Routing Changes"]
        if routing_changes or not routes.exists():
            lines += ["", "| Logged at | Stage | Previous | New | Reason | Measured Effect |", "| :--- | :--- | :--- | :--- | :--- | :--- |"]
            lines += [
                f"| {rc['timestamp']} | `{rc['stage']}` | `{rc['previous']}` | `{rc['new']}` | {rc['reason']} | {rc['measured_effect']} |"
                for rc in routing_changes
            ] or ["| *(none recorded yet)* | - | - | - | - | - |"]
        if routes.exists():
            lines += ["", routes.read_text(encoding="utf-8").strip()]
        if (self.base_dir / "REHEARSALS.md").exists():
            lines += ["", "Earlier model changes between rehearsals, with their effects, are in `REHEARSALS.md`. They are not from a Sim Hours run."]

        if held:
            lines += ["", "## Deliveries Held During a Change, and the Version That Served Each", "",
                      f"{held} deliveries got a first answer from the harness while a change was being built; {len(finished)} of them were then served by the version named here. Both times count from arrival.", "",
                      "| Product | Request | First answer | After (s) | Served by | Final status | After (s) |", "| :--- | :--- | :--- | ---: | :--- | :--- | ---: |"]
            lines += [f"| `{h.product_id}` | `{h.request_id}` | {h.status}, by the harness | {h.latency_ms / 1000:.1f} | `{d.served_by_version}` | {d.status} | {d.latency_ms / 1000:.1f} |" for h, d in finished]
            lines += [f"| `{h.product_id}` | `{h.request_id}` | {h.status}, by the harness | {h.latency_ms / 1000:.1f} | none | {h.status} | - |" for h in holds.values()]

        lines += ["", "## Each Delivery", "", "One row per delivery, with every try added up: the rows give the totals above.", "",
                  "| Product | Request | Kind | Version | Status | Time (ms) | Cost (USD) |", "| :--- | :--- | :--- | :--- | :--- | ---: | ---: |"]
        lines += [f"| `{d.product_id}` | `{d.request_id}` | `{d.kind}` | `{d.served_by_version}` | {d.status} | {d.latency_ms:.1f} | ${d.cost_usd:.7f} |" for d in deliveries]

        out_path = self.base_dir / "RESULTS.md"
        content = "\n".join(lines) + "\n"
        tmp_path = out_path.with_suffix(".md.tmp")
        tmp_path.write_text(content, encoding="utf-8")
        tmp_path.replace(out_path)
        return out_path
