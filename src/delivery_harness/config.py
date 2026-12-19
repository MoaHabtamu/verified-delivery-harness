"""Runtime configuration for the Verified Delivery Harness.

Supports both local/server execution and Sim Hours sandbox environment variables:
  PORT, SIMHOURS_REGISTRATION_SECRET, SIMHOURS_MODEL_OPENAI_BASE_URL,
  SIMHOURS_MODEL_ANTHROPIC_BASE_URL, SIMHOURS_MODEL_API_KEY,
  SIMHOURS_BUDGET_USD, SIMHOURS_GIT_REMOTE, SIMHOURS_WORKDIR.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def normalize_public_url(url: str) -> str:
    """Return `url` if Sim Hours could call it (https, a hostname, port 443 or 8443), else ""."""
    try:
        parts = urlsplit(url.strip().rstrip("/"))
        port = parts.port
    except ValueError:
        return ""
    host = parts.hostname or ""
    if parts.scheme != "https" or port not in (None, 443, 8443) or "." not in host:
        return ""
    if host.replace(".", "").isdigit() or ":" in host or host.endswith((".local", ".localhost", ".internal")):
        return ""
    return f"https://{parts.netloc.rpartition('@')[2]}{parts.path}"


def _public_url_from_env() -> str:
    raw = os.getenv("HARNESS_PUBLIC_URL", "").strip()
    url = normalize_public_url(raw)
    if raw and not url:
        raise ValueError("HARNESS_PUBLIC_URL must be a public https address with a hostname, on port 443 or 8443")
    return url


@dataclass
class StageRoute:
    harness: str
    provider: str  # "openai" | "anthropic" | "deterministic"
    model: str
    reason: str = ""


@dataclass
class HarnessConfig:
    name: str = "verified-delivery-harness"
    version: str = "0.2.0"
    repo_url: str = ""

    host: str = "0.0.0.0"
    port: int = 8080

    # Authentication for Factory contract v1 front door
    registration_secret: str = field(default="", repr=False)
    signature_tolerance_seconds: int = 300
    # "https": Sim Hours calls the public front door. "relay": the harness connects out (`delivery-harness relay`).
    transport: str = "https"
    public_url: str = ""
    relay_url: str = ""
    relay_key: str = field(default="", repr=False)
    relay_pollers: int = 3
    allow_unsigned_dev: bool = False
    # Real runs always have an https world address; Sim Hours' contract check sends a synthetic one
    require_https_world: bool = False
    # Wait for a person's go-ahead file before the one-shot mark_build_complete starts the shift
    review_before_live: bool = False

    # Directories (all writable outputs route under SIMHOURS_WORKDIR when set)
    base_dir: Path = field(default_factory=lambda: Path.cwd())
    workdir: Path = field(default_factory=lambda: Path.cwd() / "workspace")
    products_dir: Path = field(default_factory=lambda: Path.cwd() / "workspace" / "products")
    checks_dir: Path = field(default_factory=lambda: Path.cwd() / "workspace" / "checks")
    state_dir: Path = field(default_factory=lambda: Path.cwd() / "workspace" / "state")
    tmp_dir: Path = field(default_factory=lambda: Path.cwd() / "workspace" / "tmp")

    # Evidence / traceability directories
    ledger_dir: Path = field(default_factory=lambda: Path.cwd() / "ledger")
    conversations_dir: Path = field(default_factory=lambda: Path.cwd() / "conversations")
    deliveries_dir: Path = field(default_factory=lambda: Path.cwd() / "deliveries")
    known_records_dir: Path = field(default_factory=lambda: Path.cwd() / "known_records")  # see records.py
    gate_reports_dir: Path = field(default_factory=lambda: Path.cwd() / "gate_reports")

    # Git remote for product repos (in sandbox: SIMHOURS_GIT_REMOTE)
    git_remote: str = ""
    git_author_name: str = "Delivery Harness"
    git_author_email: str = "harness@verified-delivery.local"
    # The harness's own GitHub identity (github_app.py); used only where no SIMHOURS_GIT_REMOTE is given
    github_org_or_user: str = ""
    github_app_id: str = ""
    github_app_key_file: str = ""

    # Model gateway & provider configuration
    sandbox_model_mode: bool = False
    openai_base_url: str = ""
    anthropic_base_url: str = ""
    model_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    default_openai_model: str = "gpt-4o"
    default_anthropic_model: str = "claude-sonnet-4-6"
    default_openai_fast_model: str = "gpt-4o-mini"
    default_anthropic_fast_model: str = "claude-haiku-4-5"

    # Budget & safety guiderails
    budget_usd: float = 25.0
    max_discovery_questions: int = 55
    max_build_retries: int = 5  # the build's time limit stops it sooner if the attempts are slow
    build_limit_s: float = 2700.0
    change_limit_s: float = 1080.0
    reasoning_effort: str = ""  # see llm.reasoning_effort
    money_check_repeats: int = 3
    delivery_timeout_seconds: float = 50.0
    min_mutation_kill_rate: float = 0.5

    # Routing table per stage
    routes: dict[str, StageRoute] = field(default_factory=dict)

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "HarnessConfig":
        def _is_writable_dir(target: Path) -> bool:
            try:
                target.mkdir(parents=True, exist_ok=True)
                probe = target / f".dh_write_probe_{os.getpid()}"
                probe.touch(exist_ok=True)
                probe.unlink(missing_ok=True)
                return True
            except OSError:
                return False

        sim_workdir = os.getenv("SIMHOURS_WORKDIR")
        if base_dir is not None:
            root = base_dir.resolve()
            workdir = root / "workspace"
            evidence_root = root
        elif sim_workdir:
            candidate_workdir = Path(sim_workdir).resolve()
            if _is_writable_dir(candidate_workdir):
                workdir = candidate_workdir
            else:
                # Explicit SIMHOURS_WORKDIR pointed to a read-only filesystem (e.g. /app/workspace under --read-only)
                workdir = Path("/tmp/simhours-work").resolve()
            root = workdir
            evidence_root = workdir
        else:
            cwd = Path.cwd().resolve()
            # On read-only container filesystems where SIMHOURS_WORKDIR is unset, fall back cleanly to /tmp/simhours-work
            if _is_writable_dir(cwd):
                root = cwd
                workdir = root / "workspace"
                evidence_root = root
            else:
                workdir = Path("/tmp/simhours-work").resolve()
                root = workdir
                evidence_root = workdir

        sim_oai_url = os.getenv("SIMHOURS_MODEL_OPENAI_BASE_URL", "").strip()
        sim_ant_url = os.getenv("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", "").strip()
        sim_key = os.getenv("SIMHOURS_MODEL_API_KEY", "").strip()
        sandbox_model_mode = bool(sim_key or sim_oai_url or sim_ant_url)

        openai_url = sim_oai_url or os.getenv("OPENAI_BASE_URL", "").strip()
        anthropic_url = sim_ant_url or os.getenv("ANTHROPIC_BASE_URL", "").strip()

        # Never leak SIMHOURS_MODEL_API_KEY to a provider whose sandbox base URL wasn't provided
        if sandbox_model_mode:
            openai_key = sim_key if sim_oai_url else os.getenv("OPENAI_API_KEY", "").strip()
            anthropic_key = sim_key if sim_ant_url else os.getenv("ANTHROPIC_API_KEY", "").strip()
        else:
            openai_key = os.getenv("OPENAI_API_KEY", "").strip()
            anthropic_key = os.getenv("ANTHROPIC_API_KEY", "").strip()

        openai_ready = bool(openai_key and (not sandbox_model_mode or openai_url))
        anthropic_ready = bool(anthropic_key and (not sandbox_model_mode or anthropic_url))

        default_oai_model = os.getenv("HARNESS_OPENAI_MODEL", "gpt-4o")
        default_ant_model = os.getenv("HARNESS_ANTHROPIC_MODEL", "claude-sonnet-4-6")
        default_oai_fast = os.getenv("HARNESS_OPENAI_FAST_MODEL", "gpt-4o-mini")
        default_ant_fast = os.getenv("HARNESS_ANTHROPIC_FAST_MODEL", "claude-haiku-4-5")

        default_builder_provider = os.getenv("HARNESS_BUILDER_PROVIDER", "").strip()
        default_examiner_provider = os.getenv("HARNESS_EXAMINER_PROVIDER", "").strip()

        if not default_builder_provider:
            default_builder_provider = "anthropic" if anthropic_ready else "openai"
        if not default_examiner_provider:
            if default_builder_provider == "anthropic" and openai_ready:
                default_examiner_provider = "openai"
            elif default_builder_provider == "openai" and anthropic_ready:
                default_examiner_provider = "anthropic"
            else:
                default_examiner_provider = default_builder_provider

        builder_model = os.getenv(
            "HARNESS_BUILDER_MODEL",
            default_ant_model if default_builder_provider == "anthropic" else default_oai_model,
        )
        examiner_model = os.getenv(
            "HARNESS_EXAMINER_MODEL",
            default_oai_model if default_examiner_provider == "openai" else default_ant_model,
        )
        discovery_model = os.getenv("HARNESS_DISCOVERY_MODEL", builder_model)
        extractor_provider = os.getenv("HARNESS_EXTRACTOR_PROVIDER", "").strip() or default_examiner_provider
        extractor_model = os.getenv(
            "HARNESS_EXTRACTOR_MODEL",
            default_oai_fast if extractor_provider == "openai" else default_ant_fast,
        )

        routes = {
            "discover": StageRoute(
                harness="builtin-discovery-agent",
                provider=default_builder_provider,
                model=discovery_model,
                reason="Strong reasoning for structured stakeholder interviews and mold synthesis",
            ),
            "analyse": StageRoute(
                harness="builtin-coder",
                provider=default_builder_provider,
                model=builder_model,
                reason="Translates mold and world tool schemas into architectural plan and issue breakdown",
            ),
            "implement": StageRoute(
                harness="builtin-coder",
                provider=default_builder_provider,
                model=builder_model,
                reason="Generates deterministic rules engine, bounded extractor, and service workflow",
            ),
            "examine": StageRoute(
                harness="isolated-examiner",
                provider=default_examiner_provider,
                model=examiner_model,
                reason="Independent second-opinion model writing black-box holdout checks outside builder reach",
            ),
            "evaluate": StageRoute(
                harness="deterministic-gate",
                provider="deterministic",
                model="pytest+ast-mutation",
                reason="Process-isolated execution of holdout suite, pass^k checks, and mechanical AST mutation testing",
            ),
            "deploy": StageRoute(
                harness="blue-green-deployer",
                provider="deterministic",
                model="uvicorn-blue-green",
                reason="Immutable snapshot deployment, health gate, atomic switchover, and graceful drain",
            ),
            "runtime_extract": StageRoute(
                harness="app-extractor",
                provider=extractor_provider,
                model=extractor_model,
                reason="Fast, low-cost structured fact extraction for unstructured customer messages only",
            ),
        }

        cfg = cls(
            name=os.getenv("HARNESS_NAME", "verified-delivery-harness"),
            version=os.getenv("HARNESS_VERSION", "0.2.0"),
            repo_url=os.getenv("HARNESS_REPO_URL", ""),
            host=os.getenv("HOST", "0.0.0.0"),
            port=_env_int("PORT", 8080),
            registration_secret=os.getenv("SIMHOURS_SIGNING_SECRET", "") or os.getenv("SIMHOURS_REGISTRATION_SECRET", ""),
            review_before_live=os.getenv("HARNESS_REVIEW_BEFORE_LIVE", "") == "1",
            signature_tolerance_seconds=_env_int("SIMHOURS_SIGNATURE_TOLERANCE", 300),
            public_url=_public_url_from_env(),
            relay_url=os.getenv("SIMHOURS_RELAY_URL", "https://simhours.10academy.org/api/mcp/relay").strip(),
            relay_key=os.getenv("SIMHOURS_RELAY_KEY", "").strip(),
            relay_pollers=max(1, min(4, _env_int("SIMHOURS_RELAY_POLLERS", 3))),
            allow_unsigned_dev=os.getenv("HARNESS_ALLOW_UNSIGNED_DEV", "").lower() in ("1", "true", "yes"),
            base_dir=evidence_root,
            workdir=workdir,
            products_dir=workdir / "products",
            checks_dir=workdir / "checks",
            state_dir=workdir / "state",
            tmp_dir=workdir / "tmp",
            ledger_dir=Path(os.getenv("HARNESS_LEDGER_DIR", str(evidence_root / "ledger"))).resolve(),
            known_records_dir=Path(os.getenv("HARNESS_KNOWN_RECORDS_DIR", str(evidence_root / "known_records"))).resolve(),
            conversations_dir=Path(os.getenv("HARNESS_CONVERSATIONS_DIR", str(evidence_root / "conversations"))).resolve(),
            deliveries_dir=Path(os.getenv("HARNESS_DELIVERIES_DIR", str(evidence_root / "deliveries"))).resolve(),
            gate_reports_dir=Path(os.getenv("HARNESS_GATE_REPORTS_DIR", str(evidence_root / "gate_reports"))).resolve(),
            git_remote=os.getenv("SIMHOURS_GIT_REMOTE", ""),
            git_author_name=os.getenv("HARNESS_GIT_AUTHOR_NAME", "Delivery Harness"),
            git_author_email=os.getenv("HARNESS_GIT_AUTHOR_EMAIL", "harness@verified-delivery.local"),
            github_org_or_user=os.getenv("HARNESS_GITHUB_OWNER", "").strip(),
            github_app_id=os.getenv("HARNESS_GITHUB_APP_ID", "").strip(),
            github_app_key_file=os.getenv("HARNESS_GITHUB_APP_KEY_FILE", "").strip(),
            sandbox_model_mode=sandbox_model_mode,
            openai_base_url=openai_url,
            anthropic_base_url=anthropic_url,
            model_api_key=sim_key,
            openai_api_key=openai_key,
            anthropic_api_key=anthropic_key,
            default_openai_model=default_oai_model,
            default_anthropic_model=default_ant_model,
            default_openai_fast_model=default_oai_fast,
            default_anthropic_fast_model=default_ant_fast,
            budget_usd=_env_float("SIMHOURS_BUDGET_USD", 25.0),
            max_discovery_questions=_env_int("HARNESS_MAX_DISCOVERY_QUESTIONS", 55),
            max_build_retries=_env_int("HARNESS_MAX_BUILD_RETRIES", 5),
            build_limit_s=_env_float("HARNESS_BUILD_LIMIT_S", 2700.0),
            change_limit_s=_env_float("HARNESS_CHANGE_LIMIT_S", 1080.0),
            reasoning_effort=os.getenv("HARNESS_REASONING_EFFORT", "").strip(),
            money_check_repeats=_env_int("HARNESS_MONEY_CHECK_REPEATS", 3),
            delivery_timeout_seconds=_env_float("HARNESS_DELIVERY_TIMEOUT", 50.0),
            min_mutation_kill_rate=_env_float("HARNESS_MIN_MUTATION_KILL_RATE", 0.5),
            routes=routes,
        )
        cfg.ensure_dirs()
        return cfg

    def ensure_dirs(self) -> None:
        for path in (
            self.workdir,
            self.products_dir,
            self.checks_dir,
            self.state_dir,
            self.tmp_dir,
            self.ledger_dir,
            self.conversations_dir,
            self.deliveries_dir,
            self.gate_reports_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        # Keep checks, gate_reports, deliveries, and ledger strictly 0o700 so unprivileged subprocesses
        # (builder verification, holdout candidate apps, and deployed live apps) get kernel EACCES.
        for restricted in (self.checks_dir, self.gate_reports_dir, self.deliveries_dir, self.ledger_dir):
            try:
                os.chmod(restricted, 0o700)
            except OSError:
                pass

    def budget_db_path(self, run_id: str) -> Path:
        """Single canonical path for `SharedBudgetLedger` used by BOTH orchestrator and CLI `kill-run`."""
        import hashlib
        import re

        slug = re.sub(r"[^a-z0-9]+", "-", run_id.lower()).strip("-")[:32] or "run"
        run_hash = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:8]
        filename = f"budget_{slug}_{run_hash}.sqlite"

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            import grp
            import pwd

            pref = self.state_dir / "shared_budget"
            budget_dir: Path | None = None
            try:
                pref.mkdir(parents=True, exist_ok=True)
                os.chmod(pref, 0o755)
                cur = pref.resolve()
                traversable = all(
                    (p == Path("/")) or (not p.exists()) or bool(p.stat().st_mode & 0o001)
                    for p in (cur, *cur.parents)
                )
                if traversable:
                    budget_dir = pref
            except OSError:
                budget_dir = None
            if budget_dir is None:
                state_tag = hashlib.sha256(str(self.state_dir.resolve()).encode("utf-8")).hexdigest()[:12]
                budget_dir = Path("/tmp") / f"dh-budget-{state_tag}"
                budget_dir.mkdir(parents=True, exist_ok=True)
            try:
                live_pw = pwd.getpwnam("dh-live")
                # No setgid needed: when root opens the database, SQLite gives -wal and -shm the owner, group and mode of its file.
                os.chown(budget_dir, 0, live_pw.pw_gid)
                os.chmod(budget_dir, 0o770)
            except (KeyError, OSError):
                os.chmod(budget_dir, 0o777)
            return budget_dir / filename

        return self.state_dir / filename
