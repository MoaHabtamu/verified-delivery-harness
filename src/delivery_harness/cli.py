"""CLI entrypoint for the Verified Delivery Harness."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

import uvicorn

from delivery_harness.builder import drop_to_nobody_kwargs
from delivery_harness.config import HarnessConfig
from delivery_harness.github_app import GitHubApp
from delivery_harness.ledger import LedgerStore
from delivery_harness.repo_manager import RepoManager
from delivery_harness.server import create_front_door_app


def _startup_warnings(cfg: HarnessConfig, *, serving_http: bool) -> None:
    """Say loudly, before a graded run is spent, what this process cannot do."""
    log = logging.getLogger("delivery_harness")
    if not (cfg.openai_api_key or cfg.anthropic_api_key):
        log.warning(
            "NO MODEL KEY: unless an order brings a model gateway, only the Halden Trail template can be built; "
            "any other client gets the zero-money safe fallback. Set OPENAI_API_KEY / ANTHROPIC_API_KEY "
            "(or SIMHOURS_MODEL_*) before starting a graded run."
        )
    quoted = sorted(k for k, v in os.environ.items() if k.startswith(("HARNESS_", "SIMHOURS_", "OPENAI_", "ANTHROPIC_")) and v[:1] in ("'", '"') and v[-1:] == v[:1])
    if quoted:
        log.warning("QUOTES IN THE VALUE of %s: docker --env-file keeps them, so write NAME=value without quotes.", ", ".join(quoted))
    if not drop_to_nobody_kwargs():
        log.warning(
            "ONE ACCOUNT FOR EVERYTHING: built code runs under this same account and could read checks/, and the gate reports "
            "will say so. For a graded run use the container as root, with its default capabilities (README, 'docker run')."
        )
    github = (cfg.github_app_id, cfg.github_app_key_file, cfg.github_org_or_user)
    if any(github) and not cfg.git_remote.strip():
        if not all(github):
            log.warning("GITHUB BOT OFF: set all of HARNESS_GITHUB_APP_ID, HARNESS_GITHUB_APP_KEY_FILE and HARNESS_GITHUB_OWNER.")
        else:
            try:
                GitHubApp(*github).token()
                log.info("GitHub bot signed in; products go to https://github.com/%s", cfg.github_org_or_user)
            except Exception as exc:
                log.warning("GITHUB BOT CANNOT SIGN IN, so products stay on this machine: %s", str(exc)[:200])
    if serving_http and not cfg.registration_secret and not cfg.allow_unsigned_dev:
        if cfg.sandbox_model_mode or os.getenv("SIMHOURS_WORKDIR"):
            # The sandbox page documents no signing secret, so an unsigned front door is the only one it can call.
            cfg.allow_unsigned_dev = True
            log.warning(
                "SANDBOX WITHOUT SIGNING SECRET: accepting unsigned front-door calls. "
                "Set SIMHOURS_SIGNING_SECRET to require Standard Webhooks signatures."
            )
        else:
            log.warning("NO SIGNING SECRET: every front-door call will get 401. Set SIMHOURS_SIGNING_SECRET.")


async def _run_relay(cfg: HarnessConfig) -> int:
    """Serve over the relay; the local HTTP server only answers health checks and the products' own events."""
    from delivery_harness.relay import RelayAuthError, RelayRunner

    cfg.transport = "relay"
    cfg.require_https_world = True
    app, orch = create_front_door_app(cfg)
    runner = RelayRunner(cfg, orch)
    orch.event_sender = runner.send_event
    server = uvicorn.Server(uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level="info"))
    serving = asyncio.create_task(server.serve())
    relaying = asyncio.create_task(runner.run())
    try:
        await asyncio.wait({serving, relaying}, return_when=asyncio.FIRST_COMPLETED)
        if relaying.done():
            relaying.result()
        return 0
    except RelayAuthError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        relaying.cancel()
        server.should_exit = True
        await asyncio.gather(relaying, serving, return_exceptions=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="delivery-harness", description="Verified Delivery Harness (Factory contract v1)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start the Factory contract v1 MCP front door server")
    serve_p.add_argument("--host", default=None, help="Bind host (default: $HOST or 0.0.0.0)")
    serve_p.add_argument("--port", type=int, default=None, help="Bind port (default: $PORT or 8080)")
    serve_p.add_argument("--allow-unsigned-dev", action="store_true", help="Allow unsigned calls when no secret is set")

    relay_p = sub.add_parser(
        "relay", help="Connect out to the Sim Hours relay ($SIMHOURS_RELAY_URL, $SIMHOURS_RELAY_KEY); no public address"
    )
    relay_p.add_argument("--host", default="127.0.0.1", help="Local bind host (default: 127.0.0.1)")
    relay_p.add_argument("--port", type=int, default=None, help="Local port (default: $PORT or 8080)")

    sub.add_parser("report", help="Regenerate RELEASES.md and RESULTS.md from ledger/ and deliveries/")

    rc_p = sub.add_parser("record-routing-change", help="Record a stage routing change with reason and measured effect")
    rc_p.add_argument("--stage", required=True)
    rc_p.add_argument("--previous", required=True)
    rc_p.add_argument("--new", required=True)
    rc_p.add_argument("--reason", required=True)
    rc_p.add_argument("--effect", required=True)

    kill_p = sub.add_parser("kill-run", help="Activate the persisted SQLite budget kill switch for a run_id")
    kill_p.add_argument("--run-id", required=True)

    learn_p = sub.add_parser("learn-records", help="Keep the record formats an earlier run's live app saw, for the next order of the same client")
    learn_p.add_argument("run", help="That run's work folder, or its debrief saved as JSON")
    learn_p.add_argument("--client", required=True, help="The client's name, as the order gives it")
    learn_p.add_argument("--source", required=True, help="Which run this was")

    gh_p = sub.add_parser("publish-github", help="Publish products, their issues and their checks as the GitHub App")
    gh_p.add_argument("product_id", nargs="*", help="Default: every product in the work folder")
    gh_p.add_argument("--products-dir", type=Path, default=None)
    gh_p.add_argument("--checks-dir", type=Path, default=None)

    args = parser.parse_args(argv)
    cfg = HarnessConfig.from_env()

    if args.command == "serve":
        if args.host:
            cfg.host = args.host
        if args.port is not None:
            cfg.port = args.port
        if args.allow_unsigned_dev:
            cfg.allow_unsigned_dev = True
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
        _startup_warnings(cfg, serving_http=True)
        # Only a malformed or reserved-domain world address (the contract check's) is skipped; http worlds build.
        cfg.require_https_world = True

        app, _orch = create_front_door_app(cfg)
        uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")
        return 0

    if args.command == "relay":
        if not cfg.relay_url or not cfg.relay_key:
            print("error: set SIMHOURS_RELAY_URL and SIMHOURS_RELAY_KEY", file=sys.stderr)
            return 2
        cfg.host = args.host
        if args.port is not None:
            cfg.port = args.port
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        _startup_warnings(cfg, serving_http=False)
        return asyncio.run(_run_relay(cfg))

    if args.command == "learn-records":
        from delivery_harness import records

        print(f"Wrote {records.learn(Path(args.run), cfg.known_records_dir, args.client, args.source)}")
        return 0

    if args.command == "publish-github":
        repos = RepoManager(cfg)
        if not repos.github:
            print("error: set HARNESS_GITHUB_APP_ID, HARNESS_GITHUB_APP_KEY_FILE and HARNESS_GITHUB_OWNER", file=sys.stderr)
            return 2
        products, checks = args.products_dir or cfg.products_dir, args.checks_dir or cfg.checks_dir
        names = args.product_id or sorted(p.parent.name for p in products.glob("*/.git"))
        for name in names:
            print(repos.publish_product((products / name).resolve()))
            if (checks / name / ".git").exists():
                print(repos.publish_checks((checks / name).resolve()))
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
