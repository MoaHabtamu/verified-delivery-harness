"""Git repository, issue tracking, commit-snapshot export, and verified remote push management."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from delivery_harness.config import HarnessConfig
from delivery_harness.github_app import GitHubApp
from delivery_harness.models import utc_now_iso


def redact_git_url(url: str) -> str:
    """Strip embedded user:token credentials from HTTP(S) git remote URLs before logging/reporting."""
    if not url or "://" not in url:
        return url
    parts = urlsplit(url)
    if parts.username or parts.password:
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
    return url


def redact_secrets_in_text(text: str) -> str:
    """Redact any embedded https://user:token@host OR https://token@host credentials from git stderr/errors."""
    return re.sub(r"(https?://)([^/\s@]+@)", r"\1***@", text)


@dataclass
class IssueRecord:
    issue_id: str
    title: str
    body: str
    status: str
    labels: list[str]
    run_id: str
    order_id: str
    created_at: str
    closed_at: str | None = None
    commit_sha: str | None = None


PUSH_CALL_S = 45.0  # one git call to the remote
PUSH_LIMIT_S = 120.0  # all tries of one release, so a slow remote cannot use up the shift
GITHUB_LIMIT_S = 30.0  # the same for GitHub, which a release does not depend on


class RepoManager:
    """Manages harness-authored product repos and physically isolated checks repos."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.github: GitHubApp | None = None
        if config.github_app_id and config.github_app_key_file and config.github_org_or_user and not config.git_remote.strip():
            self.github = GitHubApp(config.github_app_id, config.github_app_key_file, config.github_org_or_user)

    def _remote_url(self, repo_name: str) -> str:
        """Where this repository is pushed: the sandbox's remote, its own GitHub repository, or nowhere ("")."""
        if self.config.git_remote.strip():
            return self.config.git_remote.strip()
        return f"{self.github.url(repo_name)}.git" if self.github else ""

    def _git(
        self,
        repo_dir: Path,
        *args: str,
        check: bool = True,
        timeout: float = 120.0,
    ) -> subprocess.CompletedProcess[str]:
        git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        if self.github and any(a.startswith(self.github.url("")) for a in args):
            git_env.update(self.github.git_env())
        return subprocess.run(
            ["git", *args],
            cwd=str(repo_dir),
            env=git_env,
            capture_output=True,
            text=True,
            check=check,
            timeout=timeout,
        )

    def product_repo_dir(self, product_id: str) -> Path:
        return (self.config.products_dir / product_id).resolve()

    def checks_repo_dir(self, product_id: str) -> Path:
        return (self.config.checks_dir / product_id).resolve()

    def ensure_repo(self, repo_dir: Path, initial_readme: str | None = None) -> Path:
        """Initialize git repo without creating an untracked commit (first tracked stage creates commit #1)."""
        repo_dir.mkdir(parents=True, exist_ok=True)
        if not (repo_dir / ".git").exists():
            self._git(repo_dir, "init", "-b", "main")
        self._git(repo_dir, "config", "user.name", self.config.git_author_name)
        self._git(repo_dir, "config", "user.email", self.config.git_author_email)
        if initial_readme and not (repo_dir / "README.md").exists():
            (repo_dir / "README.md").write_text(initial_readme, encoding="utf-8")
        return repo_dir

    def ensure_product_repo(self, product_id: str, client_name: str) -> Path:
        repo_dir = self.product_repo_dir(product_id)
        self.ensure_repo(
            repo_dir,
            initial_readme=f"# {client_name} ({product_id})\n\nGenerated and maintained by `{self.config.name}`.\n",
        )
        gi = repo_dir / ".gitignore"
        if not gi.exists():
            gi.write_text("__pycache__/\n*.py[cod]\n.pytest_cache/\n*.sqlite*\n.env\n", encoding="utf-8")
        return repo_dir

    def ensure_checks_repo(self, product_id: str, client_name: str) -> Path:
        repo_dir = self.checks_repo_dir(product_id)
        self.ensure_repo(
            repo_dir,
            initial_readme=(
                f"# Holdout Checks for {client_name} ({product_id})\n\n"
                "Isolated examiner checks repository (physically separate from the product repository).\n"
                "Directory permissions are restricted to `0o700` for the harness user; in the sandbox container, "
                "builder verification and candidate holdout processes run as dedicated unprivileged `dh-candidate` (UID 65501).\n"
            ),
        )
        try:
            os.chmod(self.config.checks_dir, 0o700)
            os.chmod(repo_dir, 0o700)
        except OSError:
            pass
        return repo_dir

    def create_issue(
        self,
        repo_dir: Path,
        *,
        title: str,
        body: str,
        labels: list[str],
        run_id: str,
        order_id: str,
    ) -> IssueRecord:
        issues_dir = repo_dir / ".harness" / "issues"
        issues_dir.mkdir(parents=True, exist_ok=True)
        existing = sorted(issues_dir.glob("ISSUE-*.json"))
        next_num = len(existing) + 1
        issue_id = f"{next_num:04d}"
        issue = IssueRecord(
            issue_id=issue_id,
            title=title,
            body=body,
            status="open",
            labels=labels,
            run_id=run_id,
            order_id=order_id,
            created_at=utc_now_iso(),
        )
        (issues_dir / f"ISSUE-{issue_id}.json").write_text(
            json.dumps(issue.__dict__, indent=2) + "\n", encoding="utf-8"
        )
        self._write_issues_index(issues_dir)
        self._sync_github_issues(repo_dir)
        return issue

    def github_issues(self, repo_dir: Path) -> list[dict]:
        """This product's issues as the harness has them, with the release that closed each one."""
        closed: dict[str, dict] = {}
        log_file = self.config.ledger_dir / "issues.jsonl"
        for line in log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []:
            record = json.loads(line) if line.strip() else {}
            if record.get("product_repo") == repo_dir.name:
                closed[record["issue_id"]] = record
        issues = []
        for f in sorted((repo_dir / ".harness" / "issues").glob("ISSUE-*.json")):
            issue = json.loads(f.read_text(encoding="utf-8"))
            release = closed.get(issue["issue_id"], {})
            issues.append({**issue, "released_commit": release.get("commit_sha"), "released_at": release.get("closed_at")})
        return issues

    def _github_about(self, product_id: str) -> str:
        return f"{product_id}: built, checked and released by {self.config.name}"

    def _sync_github_issues(self, repo_dir: Path) -> None:
        """In the background; read now, because a rejected change is reset out of the working tree."""
        if self.github:
            try:
                issues = self.github_issues(repo_dir)
            except (OSError, ValueError, KeyError) as exc:
                logging.getLogger(__name__).warning("GitHub issues not synced: %s", exc)
                return
            self.github.later(self.github.sync_issues, repo_dir.name, self._github_about(repo_dir.name), issues)

    def mark_issue_implemented(self, repo_dir: Path, issue_id: str, status: str = "implemented") -> None:
        path = repo_dir / ".harness" / "issues" / f"ISSUE-{issue_id}.json"
        if not path.exists():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        data["status"] = status
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self._write_issues_index(path.parent)

    def close_issue(self, repo_dir: Path, issue_id: str, commit_sha: str) -> None:
        """Record authoritative issue closure in `ledger/issues.jsonl` without dirtying the released git tree."""
        closure_log = self.config.ledger_dir / "issues.jsonl"
        closure_log.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "product_repo": repo_dir.name,
            "issue_id": issue_id,
            "status": "closed",
            "commit_sha": commit_sha,
            "closed_at": utc_now_iso(),
        }
        with closure_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        self._sync_github_issues(repo_dir)

    def _write_issues_index(self, issues_dir: Path) -> None:
        rows = [
            "# Harness Issues",
            "",
            "| ID | Status | Title | Labels | Run | Order | Commit |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for f in sorted(issues_dir.glob("ISSUE-*.json")):
            d = json.loads(f.read_text(encoding="utf-8"))
            rows.append(
                f"| #{d['issue_id']} | {d['status']} | {d['title']} | {', '.join(d.get('labels', []))} | `{d['run_id']}` | `{d['order_id']}` | `{d.get('commit_sha') or '-'}` |"
            )
        (issues_dir / "INDEX.md").write_text("\n".join(rows) + "\n", encoding="utf-8")

    def commit_all(
        self,
        repo_dir: Path,
        *,
        stage: str,
        summary: str,
        issue_id: str,
        run_id: str,
        order_id: str,
        product_id: str,
        version: str,
    ) -> str:
        # Strip any stray bytecode/cache directories before staging so commits stay clean
        for cache_dir in list(repo_dir.rglob("__pycache__")) + list(repo_dir.rglob(".pytest_cache")):
            if cache_dir.is_dir():
                shutil.rmtree(cache_dir, ignore_errors=True)
        msg = (
            f"{stage}: {summary}\n\n"
            f"Issue: #{issue_id}\n"
            f"Run: {run_id}\n"
            f"Order: {order_id}\n"
            f"Product: {product_id}\n"
            f"Version: {version}\n"
        )
        # A git command of a stage that the time limit cut off may still be running here: give it a moment.
        for pause in (0.3, 1.0, 2.0, None):
            added = self._git(repo_dir, "add", "-A", check=pause is None)
            if added.returncode == 0:
                if not self._git(repo_dir, "status", "--porcelain").stdout.strip():
                    return self.head_sha(repo_dir)
                if self._git(repo_dir, "commit", "-m", msg, check=pause is None).returncode == 0:
                    break
            time.sleep(pause or 0)
        return self.head_sha(repo_dir)

    def file_at(self, repo_dir: Path, commit: str, name: str) -> str:
        """A file as it was committed; empty if that commit, the file or the repository is not there."""
        res = self._git(repo_dir, "show", f"{commit}:./{name}", check=False)
        return res.stdout if res.returncode == 0 else ""

    def head_sha(self, repo_dir: Path) -> str:
        res = self._git(repo_dir, "rev-parse", "HEAD", check=False)
        return res.stdout.strip() if res.returncode == 0 else ""

    def preserve_failed_and_reset(
        self,
        repo_dir: Path,
        live_sha: str,
        order_id: str,
        *,
        restore_remote: bool = False,
        product_id: str = "",
        release_tag: str = "",
        rejected_sha: str = "",
    ) -> list[str]:
        """Preserve a rejected change commit on `failed/<order_id>`, reset local `main` back to `live_sha`,
        delete the rejected local/remote release tag, and safely restore ONLY remote refs that still point
        to the rejected commit via strict `--force-with-lease=<ref>:<rejected_sha>` (never blind `--force`).
        Returns any non-fatal rollback warnings.
        """
        warnings: list[str] = []
        if not live_sha:
            return warnings
        cur = self.head_sha(repo_dir)
        failed_sha = rejected_sha or cur
        if cur and cur != live_sha:
            branch = f"failed/{order_id}"
            self._git(repo_dir, "branch", "-f", branch, cur, check=False)
        self._git(repo_dir, "reset", "--hard", live_sha, check=False)
        self._git(repo_dir, "clean", "-fd", check=False)
        if release_tag:
            self._git(repo_dir, "tag", "-d", release_tag, check=False)

        remote_url = self._remote_url(repo_dir.name)
        if restore_remote and remote_url:
            # Inspect remote heads using the in-memory remote_url (NEVER persisted with credentials in .git/config)
            ls_heads = self._git(repo_dir, "ls-remote", "--heads", remote_url, check=False)
            if ls_heads.returncode != 0:
                warnings.append(
                    f"remote heads lookup failed during rollback: {redact_secrets_in_text(ls_heads.stderr.strip())}"
                )
            else:
                remote_heads: dict[str, str] = {}
                for line in ls_heads.stdout.splitlines():
                    parts = line.split("\t", 1)
                    if len(parts) == 2:
                        remote_heads[parts[1].strip()] = parts[0].strip()

                pushed_ref = getattr(self, "_last_pushed_ref", {}).get(failed_sha, "")
                candidate_refs: list[str] = []
                if pushed_ref:
                    candidate_refs.append(pushed_ref)
                for ref in ("refs/heads/main", f"refs/heads/{product_id}" if product_id else ""):
                    if ref and ref not in candidate_refs:
                        candidate_refs.append(ref)

                for ref in candidate_refs:
                    rem_sha = remote_heads.get(ref)
                    if not rem_sha or rem_sha == live_sha:
                        continue
                    if failed_sha and rem_sha == failed_sha:
                        res = self._git(
                            repo_dir,
                            "push",
                            f"--force-with-lease={ref}:{failed_sha}",
                            remote_url,
                            f"{live_sha}:{ref}",
                            check=False,
                        )
                        if res.returncode != 0:
                            warnings.append(
                                f"remote {ref} leased restore failed (left intact): {redact_secrets_in_text(res.stderr.strip())}"
                            )
                    elif ref == pushed_ref or (not pushed_ref and ref == "refs/heads/main"):
                        warnings.append(
                            f"remote {ref} moved independently to {rem_sha[:10]} (expected rejected {failed_sha[:10]}); refused blind force-overwrite"
                        )

            # Delete any published release tag for the rejected version; NEVER swallow lookup or delete failures
            if release_tag:
                ls_tag = self._git(repo_dir, "ls-remote", "--tags", remote_url, f"refs/tags/{release_tag}", check=False)
                if ls_tag.returncode != 0:
                    res_tag = self._git(repo_dir, "push", remote_url, f":refs/tags/{release_tag}", check=False)
                    if res_tag.returncode != 0:
                        warnings.append(
                            f"remote tag {release_tag} lookup failed ({redact_secrets_in_text(ls_tag.stderr.strip())}) "
                            f"and cleanup failed ({redact_secrets_in_text(res_tag.stderr.strip())})"
                        )
                    else:
                        warnings.append(
                            f"remote tag {release_tag} lookup failed ({redact_secrets_in_text(ls_tag.stderr.strip())}); attempted direct tag delete"
                        )
                elif ls_tag.stdout.strip():
                    res_tag = self._git(repo_dir, "push", remote_url, f":refs/tags/{release_tag}", check=False)
                    if res_tag.returncode != 0:
                        warnings.append(
                            f"remote tag {release_tag} cleanup failed: {redact_secrets_in_text(res_tag.stderr.strip())}"
                        )
        return warnings

    def tag_release(self, repo_dir: Path, product_id: str, version: str) -> str:
        tag = f"{product_id}-{version}"
        self._git(repo_dir, "tag", "-f", tag, check=True)
        return tag

    def export_commit_snapshot(self, repo_dir: Path, commit_sha: str, dest_dir: Path) -> Path:
        """Extract the exact committed tree of `commit_sha` via `git archive` (no working-tree drift)."""
        if dest_dir.exists():
            shutil.rmtree(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=".tar", dir=str(self.config.tmp_dir), delete=True) as tf:
            subprocess.run(
                ["git", "archive", "--format=tar", "-o", tf.name, commit_sha],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
            )
            with tarfile.open(tf.name, "r") as tar:
                tar.extractall(path=dest_dir, filter="data")
        return dest_dir

    EVIDENCE_BRANCH = "harness-evidence"

    def push_evidence(self) -> str:
        """Push a snapshot of the run's records to SIMHOURS_GIT_REMOTE on its own branch.

        In the sandbox nothing else leaves the container, so without this the ledger, deliveries,
        conversations, gate reports, RELEASES.md and RESULTS.md of that run would be lost. Each push is
        the whole snapshot, so the branch is replaced. Returns the branch pushed, or "" if there is no remote.
        """
        remote_url = self.config.git_remote.strip()
        if not remote_url:
            return ""
        cfg = self.config
        sources = [cfg.ledger_dir, cfg.deliveries_dir, cfg.conversations_dir, cfg.gate_reports_dir,
                   cfg.base_dir / "RELEASES.md", cfg.base_dir / "RESULTS.md"]
        cfg.tmp_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="evidence-", dir=str(cfg.tmp_dir)) as tmp:
            snap = Path(tmp)
            for src in sources:
                if src.is_dir():
                    shutil.copytree(src, snap / src.name, dirs_exist_ok=True)
                elif src.is_file():
                    shutil.copy2(src, snap / src.name)
            self._git(snap, "init", "-q")
            self._git(snap, "add", "-A")
            self._git(
                snap, "-c", "user.name=delivery-harness", "-c", "user.email=harness@localhost",
                "commit", "-q", "--allow-empty", "-m", "Harness run records (ledger, deliveries, conversations, gate reports)",
            )
            # A remote may refuse to have a branch replaced; a branch of its own then keeps this snapshot.
            for branch in (self.EVIDENCE_BRANCH, f"{self.EVIDENCE_BRANCH}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"):
                pushed = self._git(snap, "push", "-f", remote_url, f"HEAD:refs/heads/{branch}", check=False)
                if pushed.returncode == 0:
                    return branch
        raise RuntimeError(f"Evidence push failed: {redact_secrets_in_text(pushed.stderr.strip())}")

    def push_checks(self) -> list[str]:
        """Push each checks repository, history included, to `checks/<product_id>` on the same remote.

        Called only at shutdown, when no build can still run, so no builder can meet the checks there.
        """
        remote_url = self.config.git_remote.strip()
        pushed: list[str] = []
        if self.github:
            return [self.publish_checks(repo.parent) for repo in sorted(self.config.checks_dir.glob("*/.git"))]
        for repo in sorted(self.config.checks_dir.glob("*/.git")) if remote_url else []:
            branch = f"checks/{repo.parent.name}"
            res = self._git(repo.parent, "push", "-f", remote_url, f"HEAD:refs/heads/{branch}", check=False)
            if res.returncode != 0:
                raise RuntimeError(f"Checks push failed: {redact_secrets_in_text(res.stderr.strip())}")
            pushed.append(branch)
        return pushed

    def publish_checks(self, repo_dir: Path) -> str:
        """Push one checks repository to its own GitHub repository, `<product_id>-checks`."""
        assert self.github is not None
        name = f"{repo_dir.name}-checks"
        url = self.github.ensure_repo(name, f"The examiner's checks for {repo_dir.name}, kept apart from the product")
        self._publish(repo_dir, f"{url}.git")
        return url

    def publish_product(self, repo_dir: Path) -> str:
        """Bring a product's GitHub repository up to date: issues first, then main and the release tags as they are."""
        assert self.github is not None
        self.github.sync_issues(repo_dir.name, self._github_about(repo_dir.name), self.github_issues(repo_dir))
        url = self.github.url(repo_dir.name)
        self._publish(repo_dir, f"{url}.git", "--tags")
        return url

    def _publish(self, repo_dir: Path, remote_url: str, *flags: str) -> None:
        res = self._git(repo_dir, "push", *flags, remote_url, "HEAD:refs/heads/main", check=False, timeout=PUSH_LIMIT_S)
        if res.returncode != 0:
            raise RuntimeError(f"Push to {remote_url} failed: {redact_secrets_in_text(res.stderr.strip())}")

    def push_to_remote(self, repo_dir: Path, product_id: str, version: str, commit_sha: str) -> str:
        """Push a release. The sandbox's remote is required; GitHub is not, so a failure there only leaves the link out."""
        if not self.github:
            return self._push_release(repo_dir, self.config.git_remote.strip(), product_id, version, commit_sha, PUSH_LIMIT_S)
        try:
            made = self.github.later(self.github.ensure_repo, product_id, self._github_about(product_id))
            made.result(timeout=GITHUB_LIMIT_S / 2)
            return self._push_release(
                repo_dir, self._remote_url(product_id), product_id, version, commit_sha, GITHUB_LIMIT_S
            ).removesuffix(".git")
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "%s@%s is not on GitHub yet (`delivery-harness publish-github` retries): %s", product_id, version, str(exc)[:300]
            )
            return f"file://{repo_dir}"

    def _push_release(
        self, repo_dir: Path, remote_url: str, product_id: str, version: str, commit_sha: str, limit_s: float
    ) -> str:
        """Push product repo to its remote and verify commit_sha is present there.

        Stores ONLY the redacted URL in `.git/config` (`origin`) with mode `0o600` so embedded
        credentials are never written to disk; passes the live URL directly to git push/ls-remote.
        """
        if not remote_url:
            return f"file://{repo_dir}"

        safe_url = redact_git_url(remote_url)
        existing = self._git(repo_dir, "remote", "get-url", "origin", check=False)
        if existing.returncode == 0:
            res_set = self._git(repo_dir, "remote", "set-url", "origin", safe_url, check=False)
            if res_set.returncode != 0:
                raise RuntimeError(f"Failed to configure remote {safe_url}: {redact_secrets_in_text(res_set.stderr.strip())}")
        else:
            res_add = self._git(repo_dir, "remote", "add", "origin", safe_url, check=False)
            if res_add.returncode != 0:
                raise RuntimeError(f"Failed to add remote {safe_url}: {redact_secrets_in_text(res_add.stderr.strip())}")
        try:
            os.chmod(repo_dir / ".git" / "config", 0o600)
        except OSError:
            pass

        tag = self.tag_release(repo_dir, product_id, version)
        if not hasattr(self, "_last_pushed_ref"):
            self._last_pushed_ref: dict[str, str] = {}

        last_err = ""
        stop_at = time.monotonic() + limit_s

        def git(*args: str) -> subprocess.CompletedProcess[str]:
            left = stop_at - time.monotonic()
            if left <= 1.0:
                raise subprocess.TimeoutExpired("git", limit_s)
            return self._git(repo_dir, *args, check=False, timeout=min(PUSH_CALL_S, left))

        for push_attempt in range(3):
            if push_attempt > 0:
                if time.monotonic() > stop_at - 5.0:
                    break
                time.sleep(min(1.0 * (2 ** (push_attempt - 1)), 4.0))
            try:
                push_main = git("push", remote_url, "HEAD:refs/heads/main")
                if push_main.returncode == 0:
                    self._last_pushed_ref[commit_sha] = "refs/heads/main"
                else:
                    push_branch = git("push", remote_url, f"HEAD:refs/heads/{product_id}")
                    if push_branch.returncode != 0:
                        last_err = (
                            f"Failed to push {product_id}@{version} ({commit_sha}) to {safe_url}: "
                            f"main_err={redact_secrets_in_text(push_main.stderr.strip())} | "
                            f"branch_err={redact_secrets_in_text(push_branch.stderr.strip())}"
                        )
                        continue
                    self._last_pushed_ref[commit_sha] = f"refs/heads/{product_id}"

                push_tag = git("push", "-f", remote_url, f"refs/tags/{tag}")
                if push_tag.returncode != 0:
                    last_err = (
                        f"Failed to push release tag '{tag}' to {safe_url}: {redact_secrets_in_text(push_tag.stderr.strip())}"
                    )
                    if push_attempt == 0:
                        continue
                    logging.getLogger(__name__).warning("%s; the commit itself is what a release needs", last_err)

                # Verify commit_sha actually landed on the remote!
                ls_res = git("ls-remote", remote_url)
                if ls_res.returncode != 0 or commit_sha not in ls_res.stdout:
                    last_err = (
                        f"Git remote {safe_url} verification failed: commit {commit_sha} not found in ls-remote output"
                    )
                    continue
                return safe_url
            except subprocess.TimeoutExpired as exc:
                last_err = f"Git push to {safe_url} timed out after {exc.timeout}s"
        raise RuntimeError(last_err or f"Failed to push {product_id}@{version} ({commit_sha}) to {safe_url}")
