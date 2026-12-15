"""CLI entrypoint for the Verified Delivery Harness."""

from __future__ import annotations

import argparse
import sys

import uvicorn

from delivery_harness.config import HarnessConfig
from delivery_harness.ledger import LedgerStore
from delivery_harness.server import create_front_door_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="delivery-harness", description="Verified Delivery Harness (Factory contract v1)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start the Factory contract v1 MCP front door server")
    serve_p.add_argument("--host", default=None, help="Bind host (default: $HOST or 0.0.0.0)")
    serve_p.add_argument("--port", type=int, default=None, help="Bind port (default: $PORT or 8080)")
    serve_p.add_argument("--allow-unsigned-dev", action="store_true", help="Allow unsigned calls when no secret is set")

    sub.add_parser("report", help="Regenerate RELEASES.md and RESULTS.md from ledger/ and deliveries/")

    rc_p = sub.add_parser("record-routing-change", help="Record a stage routing change with reason and measured effect")
    rc_p.add_argument("--stage", required=True)
    rc_p.add_argument("--previous", required=True)
    rc_p.add_argument("--new", required=True)
    rc_p.add_argument("--reason", required=True)
    rc_p.add_argument("--effect", required=True)

    kill_p = sub.add_parser("kill-run", help="Activate the persisted SQLite budget kill switch for a run_id")
    kill_p.add_argument("--run-id", required=True)

    args = parser.parse_args(argv)
    cfg = HarnessConfig.from_env()

    if args.command == "serve":
        if args.host:
            cfg.host = args.host
        if args.port is not None:
            cfg.port = args.port
        if args.allow_unsigned_dev:
            cfg.allow_unsigned_dev = True

        app, _orch = create_front_door_app(cfg)
        uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")
        return 0

    if args.command == "report":
        ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
        rel = ledger.write_releases_md()
        res = ledger.write_results_md()
        print(f"Wrote {rel} and {res}")
        return 0

    if args.command == "record-routing-change":
        from delivery_harness.models import utc_now_iso

        ledger = LedgerStore(cfg.ledger_dir, cfg.deliveries_dir, cfg.base_dir)
        ledger.record_routing_change(
            timestamp=utc_now_iso(),
            stage=args.stage,
            previous=args.previous,
            new=args.new,
            reason=args.reason,
            measured_effect=args.effect,
        )
        res = ledger.write_results_md()
        print(f"Recorded routing change and updated {res}")
        return 0

    if args.command == "kill-run":
        import os
        from delivery_harness.llm import SharedBudgetLedger

        db_path = cfg.budget_db_path(args.run_id)
        ledger_db = SharedBudgetLedger(db_path, cfg.budget_usd)
        ledger_db.trigger_kill_switch()
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            import pwd

            try:
                live_gid = pwd.getpwnam("dh-live").pw_gid
            except KeyError:
                live_gid = None
            for suffix in ("", "-wal", "-shm"):
                sf = db_path.parent / (db_path.name + suffix)
                if sf.exists():
                    try:
                        if live_gid is not None:
                            os.chown(sf, 0, live_gid)
                            os.chmod(sf, 0o660)
                        else:
                            os.chmod(sf, 0o666)
                    except OSError:
                        pass
        print(f"Activated persisted kill switch for run_id={args.run_id} ({db_path})")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
