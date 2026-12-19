"""The GitHub App: repositories and issues made by the harness, and never at the cost of a delivery."""

from __future__ import annotations

import json
import subprocess

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from delivery_harness.config import HarnessConfig
from delivery_harness.github_app import GitHubApp
from delivery_harness.repo_manager import RepoManager


class FakeGitHub:
    def __init__(self) -> None:
        self.repos: set[str] = set()
        self.issues: list[dict] = []
        self.comments: list[str] = []
        self.down = False
        self.sign_ins = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, body = req.url.path, json.loads(req.content or b"{}")
        if self.down:
            return httpx.Response(503, text="down")
        if path == "/orgs/acme/installation":
            return httpx.Response(200, json={"id": 7})
        if path == "/app/installations/7/access_tokens":
            self.sign_ins += 1
            return httpx.Response(201, json={"token": "ghs_secret"})
        assert req.headers["authorization"] == "Bearer ghs_secret"
        if path == "/orgs/acme/repos":
            self.repos.add(body["name"])
            return httpx.Response(201, json={})
        if path.endswith("/comments"):
            self.comments.append(body["body"])
            self.issues[int(path.split("/")[-2]) - 1]["comments"] += 1
            return httpx.Response(201, json={})
        if path.endswith("/issues") and req.method == "GET":
            return httpx.Response(200, json=self.issues)
        if path.endswith("/issues"):
            self.issues.append({**body, "number": len(self.issues) + 1, "state": "open", "comments": 0})
            return httpx.Response(201, json=self.issues[-1])
        if "/issues/" in path:
            self.issues[int(path.rsplit("/", 1)[-1]) - 1].update(body)
            return httpx.Response(200, json={})
        return httpx.Response(200 if path.rsplit("/", 1)[-1] in self.repos else 404, json={})


@pytest.fixture
def rig(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = tmp_path / "app.pem"
    key_file.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    cfg = HarnessConfig(
        base_dir=tmp_path, workdir=tmp_path / "w", products_dir=tmp_path / "w/products", checks_dir=tmp_path / "w/checks",
        state_dir=tmp_path / "w/state", tmp_dir=tmp_path / "w/tmp", ledger_dir=tmp_path / "ledger",
        github_app_id="1", github_app_key_file=str(key_file), github_org_or_user="acme",
    )
    cfg.ensure_dirs()
    repos, hub = RepoManager(cfg), FakeGitHub()
    repos.github = GitHubApp("1", key_file, "acme", transport=httpx.MockTransport(hub))
    return cfg, repos, hub


def settle(repos: RepoManager) -> None:
    repos.github._worker.submit(lambda: None).result(timeout=10)


def product(repos: RepoManager, order: str = "o1"):
    repo = repos.ensure_product_repo("p1", "Client")
    issue = repos.create_issue(repo, title="new_product: Client v1", body="Order: o1", labels=["v1"], run_id="r1", order_id=order)
    return repo, issue


def commit(repos: RepoManager, repo, issue) -> str:
    return repos.commit_all(repo, stage="implement", summary="v1", issue_id=issue.issue_id, run_id="r1", order_id="o1",
                            product_id="p1", version="v1")


def test_an_issue_is_opened_when_planned_and_closed_by_its_release(rig):
    _, repos, hub = rig
    repo, issue = product(repos)
    settle(repos)
    assert hub.repos == {"p1"} and [i["state"] for i in hub.issues] == ["open"]
    assert "Commits name it `Issue: #0001`" in hub.issues[0]["body"]
    repos.mark_issue_implemented(repo, issue.issue_id)
    sha = commit(repos, repo, issue)
    repos.close_issue(repo, issue.issue_id, sha)
    settle(repos)
    assert hub.issues[0]["state"] == "closed" and sha in hub.comments[0]
    repos._sync_github_issues(repo)  # again: nothing new
    settle(repos)
    assert len(hub.issues) == 1 and len(hub.comments) == 1 and hub.sign_ins == 1


def test_the_safe_fallback_does_not_close_the_issue(rig):
    _, repos, hub = rig
    repo, issue = product(repos)
    for _ in range(2):
        repos.close_issue(repo, issue.issue_id, commit(repos, repo, issue))
    settle(repos)
    assert hub.issues[0]["state"] == "open" and len(hub.comments) == 1 and "not built" in hub.comments[0]


def test_a_rejected_change_does_not_hide_the_next_one(rig):
    _, repos, hub = rig
    repo, _ = product(repos, "rejected")
    (repo / ".harness/issues/ISSUE-0001.json").unlink()  # reset out of the tree, so the id is used again
    product(repos, "next")
    settle(repos)
    assert [i["state"] for i in hub.issues] == ["open", "open"]


def test_github_being_down_costs_the_release_only_its_link(rig):
    _, repos, hub = rig
    hub.down = True
    repo, issue = product(repos)
    sha = commit(repos, repo, issue)
    assert repos.push_to_remote(repo, "p1", "v1", sha) == f"file://{repo}"
    repos.close_issue(repo, issue.issue_id, sha)
    settle(repos)


def test_git_signs_in_through_its_environment_only(rig, monkeypatch):
    _, repos, _ = rig
    repo, issue = product(repos)
    sha, seen, real = commit(repos, repo, issue), [], subprocess.run

    def run(args, **kw):
        if any(str(a).startswith("https://github.com/") for a in args):
            seen.append((args, kw["env"]))
            return subprocess.CompletedProcess(args, 0, stdout=f"{sha}\trefs/heads/main\n", stderr="")
        return real(args, **kw)

    monkeypatch.setattr(subprocess, "run", run)
    assert repos.push_to_remote(repo, "p1", "v1", sha) == "https://github.com/acme/p1"
    pushes = [s for s in seen if "push" in s[0]]
    assert pushes and all("ghs_secret" not in " ".join(a) for a, _ in seen)
    assert all(e["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ") for _, e in pushes)
    assert "ghs_secret" not in (repo / ".git/config").read_text()


def test_the_sandbox_remote_comes_first(rig):
    cfg, _, _ = rig
    cfg.git_remote = "https://git.example.org/p.git"
    assert RepoManager(cfg).github is None
