"""Record formats learned from an earlier run for the same client.

The practice copy often holds no ticket or order, so discovery can only guess what a record looks like. An app that ran
live has seen real ones, and the run's debrief lists every answer it was sent. `learn-records` keeps a few of those answers per tool in `known_records/<client>.json`, and the next
order for that client starts from them. `notes` in the same file are facts a person gave about the records, with who said so.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from delivery_harness.product_template.runtime_lib import ProductWorldClient, unwrap_world_result

KEPT_PER_TOOL = 16


def client_file(folder: Path, client_name: str) -> Path:
    return folder / (re.sub(r"[^a-z0-9]+", "-", client_name.lower()).strip("-") + ".json")


def field_tree(value: Any) -> Any:
    """The field names of an answer: a dict of fields, a one-item list for a list, None for a plain value."""
    if isinstance(value, dict):
        return {k: field_tree(v) for k, v in value.items()}
    if isinstance(value, list):
        tree: Any = None
        for item in value:
            tree = merge_trees(tree, field_tree(item))
        return [tree]
    return None


def merge_trees(a: Any, b: Any) -> Any:
    """Every field either answer has."""
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: merge_trees(a.get(k), b.get(k)) for k in [*a, *(k for k in b if k not in a)]}
    if isinstance(a, list) and isinstance(b, list):
        return [merge_trees(a[0], b[0])]
    return b if a is None else a


def _size(tree: Any) -> int:
    parts = tree.values() if isinstance(tree, dict) else tree if isinstance(tree, list) else ()
    return len(parts) + sum(_size(p) for p in parts)


def _other_ids(value: Any) -> Any:
    """The same record with other numbers in its ids (LK-1 becomes LK-901, always the same way), so that a build can learn
    what records look like and not which tickets to expect."""
    if isinstance(value, dict):
        return {k: _other_ids(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_other_ids(v) for v in value]
    return re.sub(r"\b([A-Za-z]{2,}-?)(\d{1,4})\b", lambda m: f"{m[1]}{900 + int(m[2])}", value) if isinstance(value, str) else value


def _answers_in_debrief(path: Path) -> Iterator[tuple[str, Any]]:
    for step in json.loads(path.read_text(encoding="utf-8")).get("steps") or []:
        call = step.get("tool") if isinstance(step, dict) else None
        if isinstance(call, dict) and call.get("status") == "ok" and not str(call.get("component")).startswith("practice"):
            yield str(call.get("tool")), call.get("result")


def _answers_in_folder(run_folder: Path) -> Iterator[tuple[str, Any]]:
    for path in sorted(run_folder.glob("state/sandbox_live/product_state/*/app_calls-*.jsonl")):
        if "-practice-" in path.name:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                raw = json.loads(row["result"])
            except (ValueError, KeyError, TypeError):
                continue  # cut off, or no answer
            if isinstance(raw, dict) and not raw.get("isError"):
                answer, refused = unwrap_world_result(raw.get("structuredContent"))
                if refused is None:
                    yield str(row.get("tool")), answer


def collect(run: Path) -> dict[str, list[Any]]:
    """Real answers of the read tools an app called live, from its work folder or the run's debrief: first one of each
    format, the fullest first, then others. Of records with the same text (tickets in the same words) one is enough."""
    seen: dict[str, dict[str, Any]] = {}
    for tool, answer in _answers_in_folder(run) if run.is_dir() else _answers_in_debrief(run):
        if isinstance(answer, dict) and answer and not answer.get("error") and ProductWorldClient._is_read_only_tool(tool):
            words = answer.get("text")
            same = re.sub(r"\d+", "0", words) if isinstance(words, str) and words else json.dumps(answer, sort_keys=True)
            seen.setdefault(tool, {}).setdefault(same, _other_ids(answer))
    out: dict[str, list[Any]] = {}
    for tool, answers in seen.items():
        by_format: dict[str, list[Any]] = {}
        for answer in answers.values():
            by_format.setdefault(json.dumps(field_tree(answer), sort_keys=True), []).append(answer)
        groups = sorted(by_format.values(), key=lambda g: -_size(field_tree(g[0])))
        turns = [g[i] for i in range(KEPT_PER_TOOL) for g in groups if i < len(g)]
        out[tool] = turns[:KEPT_PER_TOOL]
    return out


def learn(run: Path, folder: Path, client_name: str, source: str) -> Path:
    """Write what a run showed, keeping the notes and the answers of tools this run did not call."""
    known = load(folder, client_name)
    path = client_file(folder, client_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "client_name": client_name,
        "sources": list(dict.fromkeys([*known.get("sources", []), source])),
        "notes": known.get("notes", []),
        "answers": {**known.get("answers", {}), **collect(run)},
    }
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def load(folder: Path, client_name: str) -> dict[str, Any]:
    """What is known of this client's records, or {}."""
    try:
        data = json.loads(client_file(folder, client_name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or str(data.get("client_name", "")).lower() != client_name.lower():
        return {}
    answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    return {
        "sources": [str(s) for s in data.get("sources") or []],
        "notes": [n for n in data.get("notes") or [] if isinstance(n, dict) and n.get("text")],
        "answers": {str(k): v for k, v in answers.items() if isinstance(v, list) and v},
    }
