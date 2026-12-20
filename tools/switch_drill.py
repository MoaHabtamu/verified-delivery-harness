#!/usr/bin/env python3
"""A change-over on this machine with tickets sent while it is happening. No Sim Hours, no model, no network.

    PYTHONPATH=src:. python tools/switch_drill.py      # writes rehearsals/switch-drill/record.json

The harness builds its Halden Trail template as v1, takes the change order and builds v2. The client's answer to "v2 is live" is
kept back for a moment, so the harness is between the two versions when three requests arrive: a new ticket, the same request again
at the same time, and a ticket opened before the change. `tests/test_switch_drill.py` runs this and checks the result.
"""
import asyncio, json, subprocess, sys, tempfile, time
from datetime import datetime
from pathlib import Path

import httpx

from delivery_harness.config import HarnessConfig
from delivery_harness.security import sign_request
from delivery_harness.server import create_front_door_app
from tests.mock_simhours import HaldenWorldSimulator

ROOT = Path(__file__).resolve().parents[1]
RUN = "switch-drill"
REPORT_TAKES_S = 1.5
CHANGE = (
    "Our holiday returns policy starts now. Orders delivered from November 15 to December 31 get 45 days for a full refund; other "
    "orders keep 30. Store credit for late returns gets a 10% bonus on the credit amount, after the label fee. And finance wants to "
    "see more of the refunds: the approval limit drops to $150. Everything else stays the same."
)


async def drill(base: Path) -> dict:
    sim = HaldenWorldSimulator().start()
    remote = base / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    cfg = HarnessConfig.from_env(base_dir=base)
    cfg.registration_secret, cfg.public_url, cfg.git_remote = "drill-secret", "https://harness.example.com", str(remote)
    cfg.openai_api_key = cfg.anthropic_api_key = cfg.model_api_key = ""
    app, orch = create_front_door_app(cfg)
    began, wall = time.monotonic(), time.time()
    timeline: list[dict] = []

    def mark(what: str) -> None:
        timeline.append({"at_s": round(time.monotonic() - began, 3), "what": what})

    reporting = asyncio.Event()
    switch = orch.deployer.atomic_switch_with_notify

    async def slow_switch(candidate, notify, **kw):
        async def slow_notify():
            mark("the harness tells the client v2 is live; the switch lock is held")
            reporting.set()
            await asyncio.sleep(REPORT_TAKES_S)
            await notify()
            mark("the client has acknowledged v2")
        return await switch(candidate, slow_notify, **kw)

    orch.deployer.atomic_switch_with_notify = slow_switch
    try:
        async with app.app.router.lifespan_context(app.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://drill", timeout=90.0) as client:
                async def call(tool: str, args: dict) -> dict:
                    raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}).encode()
                    r = await client.post("/mcp", content=raw, headers={
                        **sign_request(cfg.registration_secret, raw), "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
                    res = r.json()["result"]
                    return res.get("structuredContent") or json.loads(res["content"][0]["text"])

                async def order(order_id: str, **more) -> dict:
                    return await call("submit_order", {
                        "order_id": order_id, "run_id": RUN, "client_name": "Halden Trail",
                        "world": {"mcp_url": sim.mcp_url, "factory_token": sim.factory_token, "app_token": sim.app_token,
                                  "webhook_secret": "whsec_d29ybGQtd2ViaG9vay1zZWNyZXQ="}, **more})

                async def live(order_id: str) -> dict:
                    while (s := await call("order_status", {"order_id": order_id}))["state"] not in ("live", "failed"):
                        await asyncio.sleep(0.1)
                    return s

                asked: list[dict] = []

                async def ticket(name: str, request_id: str, opened: str, payload: dict) -> dict:
                    sent = time.monotonic()
                    answer = await call("deliver", {"product_id": product, "request_id": request_id, "kind": "ticket.created",
                                                    "virtual_now": opened, "payload": payload})
                    asked.append({"name": name, "request_id": request_id, "opened": opened, "sent_at_s": round(sent - began, 3),
                                  "answered_at_s": round(time.monotonic() - began, 3), "answer": answer})
                    return answer

                first = await order("drill-v1", kind="new_product", virtual_now="2026-12-14T08:00:00Z", request_text=(
                    "We sell outdoor gear online and want software that reads return/refund requests, applies our returns policy, asks when "
                    "info is missing, requests approval in team chat above our limit, and escalates odd ones."))
                product = first["product_id"]
                assert (await live("drill-v1"))["state"] == "live"
                mark("v1 is live")
                await order("drill-v2", kind="change", product_id=product, virtual_now="2026-12-14T12:00:00Z", request_text=CHANGE)
                mark("the change order is accepted")
                await asyncio.wait_for(reporting.wait(), 120)
                serving = orch.deployer.active_version(product)
                pan = {"ticket_id": "T-NEW", "order_id": "ORD-E9", "body": "Returning the unused pan only"}
                await asyncio.gather(
                    ticket("new ticket", "req-new", "2026-12-14T12:01:00Z", pan),
                    ticket("the same request again, at the same time", "req-new", "2026-12-14T12:01:00Z", pan),
                    ticket("ticket opened before the change", "req-old", "2026-12-14T11:59:00Z",
                           {"ticket_id": "T-OLD", "body": "Where do I find my order number?"}),
                )
                assert (await live("drill-v2"))["state"] == "live"
                await asyncio.sleep(0.5)  # the harness writes a delivery's row just after it has answered
                logged = [json.loads(x) for x in (base / "deliveries" / f"{RUN}.jsonl").read_text(encoding="utf-8").splitlines()]
                released = [json.loads(x) for x in (base / "ledger" / "releases.jsonl").read_text(encoding="utf-8").splitlines()]
                return {
                    "release_recorded_at_s": round(datetime.fromisoformat(released[-1]["timestamp"]).timestamp() - wall, 3),
                    "what": "A change-over on one machine against tests/mock_simhours.py, written by tools/switch_drill.py. Not a Sim Hours run.",
                    "report_kept_back_s": REPORT_TAKES_S,
                    "version_serving_when_the_requests_were_sent": serving,
                    "timeline": timeline,
                    "requests": sorted(asked, key=lambda a: (a["request_id"], a["name"])),
                    "delivery_rows": [{k: d[k] for k in ("request_id", "status", "served_by_version", "latency_ms", "cached_replay")}
                                      for d in logged if d["request_id"].startswith(("req-new", "req-old"))],
                    "refunds_for_the_new_ticket": [r["amount"] for r in sim.refunds if r["order_id"] == "ORD-E9"],
                }
    finally:
        sim.stop()


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as tmp:
        record = asyncio.run(drill(Path(tmp)))
    out = ROOT / "rehearsals" / "switch-drill" / "record.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(out.read_text(encoding="utf-8"))
