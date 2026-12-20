#!/usr/bin/env python3
"""Trial: let the step added after the runs (`DiscoveryStage._mark_unsaid`) read Friday's submitted molds against their own interviews.

    OPENAI_BASE_URL=... OPENAI_API_KEY=... HARNESS_...=... python tools/mark_molds.py v1|v2 TRY

One call to the examiner's model. Writes molds/marked-afterwards/VERSION-try-TRY.json: the ledger row it would have written and the details it marks.
v2 starts, as in a real change, from the marks of v1 (try 1). `python tools/mark_molds.py write` puts try 1 of both into full copies of the molds."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from delivery_harness.config import HarnessConfig  # noqa: E402
from delivery_harness.discovery import UNSAID_TOPIC, DiscoveryStage  # noqa: E402
from delivery_harness.llm import MeteredLLMClient  # noqa: E402
from delivery_harness.models import ConversationTurn, MoldDecision, ProductMold  # noqa: E402

OUT = ROOT / "molds" / "marked-afterwards"
NAME = "larkspur-pantry-063a36"
HEAD = ("# Made after the run, on 20 December 2026, by tools/mark_molds.py. NOT the mold that was released: that is ../{name}.yaml, which is unchanged.\n"
        "# The rules are the released ones, word for word. Added are the decisions whose topic starts with `detail_nobody_stated`.\n")


def mold(version: str) -> ProductMold:
    return ProductMold.model_validate(yaml.safe_load((ROOT / "molds" / f"{NAME}-{version}.yaml").read_text(encoding="utf-8")))


def marks(version: str) -> list[MoldDecision]:
    return [MoldDecision.model_validate(d) for d in json.loads((OUT / f"{version}-try-1.json").read_text(encoding="utf-8"))["marked"]]


async def read(version: str, n: str) -> None:
    order = {"v1": "order", "v2": "change"}[version]
    talk = json.loads((ROOT / "conversations" / f"{NAME}-larkspur-{order}-1.json").read_text(encoding="utf-8"))
    this, before = mold(version), None
    if version == "v2":
        before = mold("v1")
        before.decisions += marks("v1")
        this.decisions += marks("v1")
    with tempfile.TemporaryDirectory() as tmp:
        cfg = HarnessConfig.from_env(base_dir=Path(tmp))
        row = await DiscoveryStage(cfg, MeteredLLMClient(cfg), None)._mark_unsaid(  # type: ignore[arg-type]
            this, SimpleNamespace(**{k: talk[k] for k in ("request_text", "run_id", "order_id")}),  # type: ignore[arg-type]
            [ConversationTurn.model_validate(t) for t in talk["turns"]], talk["resources"], before)
    found = [d.model_dump() for d in this.decisions if d.topic.startswith(UNSAID_TOPIC)]
    (OUT / f"{version}-try-{n}.json").write_text(json.dumps({"row": row.model_dump(mode="json"), "marked": found}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(version, n, row.notes, f"${row.cost_usd:.4f}", f"{row.duration_s:.0f} s")


def write() -> None:
    for version in ("v1", "v2"):
        whole = mold(version)
        whole.decisions += marks(version)
        text = yaml.safe_dump(whole.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
        (OUT / f"{NAME}-{version}.yaml").write_text(HEAD.format(name=f"{NAME}-{version}") + text, encoding="utf-8")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    write() if sys.argv[1] == "write" else asyncio.run(read(sys.argv[1], sys.argv[2]))
