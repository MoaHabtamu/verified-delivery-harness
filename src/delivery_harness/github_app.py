"""The harness's own identity on GitHub: a GitHub App that creates product repositories and tracks their issues.

Nothing here may hold up or fail a delivery. Callers on the build path use `later()` (one background worker, in order)
or a short time limit, and whatever did not get through is made good by the next call or by `publish-github`.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import httpx
import jwt

log = logging.getLogger(__name__)

API = "https://api.github.com"
CALL_S = 10.0


class GitHubError(RuntimeError):
    pass


class GitHubApp:
    def __init__(self, app_id: str, key_file: str | Path, owner: str, transport: httpx.BaseTransport | None = None) -> None:
        self.app_id, self.key_file, self.owner = app_id, Path(key_file), owner
        self._http = httpx.Client(
            base_url=API, timeout=CALL_S, transport=transport,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "delivery-harness"},
        )
        self._lock = threading.Lock()
        self._token, self._token_until = "", 0.0
        self._known: set[str] = set()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="github")

    # --- Signing in ----------------------------------------------------------------------------------

    def token(self) -> str:
        """An installation token, good for an hour and renewed five minutes early. Never written to disk."""
        with self._lock:
            if self._token and time.monotonic() < self._token_until:
                return self._token
            now = int(time.time())
            signed = jwt.encode({"iat": now - 60, "exp": now + 500, "iss": self.app_id}, self.key_file.read_text(), algorithm="RS256")
            as_app = {"Authorization": f"Bearer {signed}"}
            found = self._checked(self._http.get(f"/orgs/{self.owner}/installation", headers=as_app))
            made = self._checked(self._http.post(f"/app/installations/{found['id']}/access_tokens", headers=as_app))
            self._token, self._token_until = made["token"], time.monotonic() + 3300
            return self._token

    @staticmethod
    def _checked(res: httpx.Response) -> Any:
        if res.status_code >= 400:
            raise GitHubError(f"GitHub {res.request.method} {res.request.url.path}: HTTP {res.status_code} {res.text[:200]}")
        return res.json() if res.content else {}

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        return self._checked(self._http.request(method, path, headers={"Authorization": f"Bearer {self.token()}"}, **kwargs))

    def git_env(self) -> dict[str, str]:
        """Sign git in through its environment: a token in the URL would show in the process list, which built apps can read."""
        try:
            basic = base64.b64encode(f"x-access-token:{self.token()}".encode()).decode()
        except Exception as exc:
            log.warning("GitHub sign-in failed: %s", str(exc)[:200])
            return {}
        return {
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
            "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": "",  # never a person's own sign-in
        }

    # --- Background work -----------------------------------------------------------------------------

    def later(self, work: Callable[..., Any], *args: Any) -> Future:
        def run() -> Any:
            try:
                return work(*args)
            except Exception as exc:
                log.warning("GitHub: %s did not get through: %s", work.__name__, str(exc)[:200])
                return None

        return self._worker.submit(run)

    # --- Repositories and issues -----------------------------------------------------------------------

    def url(self, name: str) -> str:
        return f"https://github.com/{self.owner}/{name}"

    def ensure_repo(self, name: str, description: str) -> str:
        if name not in self._known:
            res = self._http.get(f"/repos/{self.owner}/{name}", headers={"Authorization": f"Bearer {self.token()}"})
            if res.status_code == 404:
                self._call("POST", f"/orgs/{self.owner}/repos", json={
                    "name": name, "description": description[:350], "private": False, "has_issues": True, "has_wiki": False,
                })
            else:
                self._checked(res)
            self._known.add(name)
        return self.url(name)

    def sync_issues(self, name: str, description: str, issues: list[dict[str, Any]]) -> dict[str, int]:
        """Make GitHub's issues match the harness's: open the missing ones, then close those whose release is live.

        Each carries a marker naming its id and order, so running this again changes nothing. An id alone is not enough:
        a rejected change leaves its issue open on GitHub, and the next change uses the same id again.
        """
        self.ensure_repo(name, description)
        there: dict[str, dict[str, Any]] = {}
        for page in range(1, 11):
            got = self._call("GET", f"/repos/{self.owner}/{name}/issues", params={"state": "all", "per_page": 100, "page": page})
            for item in got:
                there[(item.get("body") or "").rsplit("\n", 1)[-1].strip()] = item
            if len(got) < 100:
                break
        numbers: dict[str, int] = {}
        for issue in issues:
            marker = f"<!-- harness-issue {issue['issue_id']} {issue['order_id']} -->"
            item = there.get(marker)
            if item is None:
                body = (
                    f"{issue['body'].rstrip()}\n\nOpened by the harness at {issue['created_at']}. "
                    f"Commits name it `Issue: #{issue['issue_id']}`.\n\n{marker}"
                )
                item = self._call("POST", f"/repos/{self.owner}/{name}/issues", json={
                    "title": issue["title"], "body": body, "labels": issue.get("labels") or [],
                })
            numbers[issue["issue_id"]] = item["number"]
            commit = issue.get("released_commit")
            if not commit or item["state"] == "closed":
                continue
            path = f"/repos/{self.owner}/{name}/issues/{item['number']}"
            if issue["status"] == "implemented":
                self._call("POST", f"{path}/comments", json={"body": f"Released in {commit} at {issue['released_at']} (run `{issue['run_id']}`)."})
                self._call("PATCH", path, json={"state": "closed", "state_reason": "completed"})
            elif not item.get("comments"):
                self._call("POST", f"{path}/comments", json={
                    "body": f"The safe fallback was released instead, in {commit} (run `{issue['run_id']}`). What was ordered is not built, so this stays open.",
                })
        return numbers
