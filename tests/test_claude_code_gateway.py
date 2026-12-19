"""The gateway that lets the examiner use the owner's own Claude Code login, against a stand-in for the `claude` program."""

import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("gateway", Path(__file__).parents[1] / "tools" / "claude_code_gateway.py")
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    def install(answer: dict) -> Path:
        exe = tmp_path / "claude"
        exe.write_text(f"""#!/usr/bin/env python3
import json, os, sys
if sys.argv[1:3] == ["auth", "status"]:
    print('{{"email": "some.one@mail.example"}}'); sys.exit()
seen = {{"argv": sys.argv, "stdin": sys.stdin.read(), "env": sorted(os.environ), "cwd": os.listdir(".")}}
open({str(tmp_path / 'seen.json')!r}, "w").write(json.dumps(seen))
print({json.dumps(answer)!r})
""")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
        return tmp_path / "seen.json"
    return install


def test_an_answer_comes_back_as_the_api_gives_it_and_no_key_or_tool_reaches_the_program(fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "would-be-billed")
    seen = fake({"result": "checks", "usage": {"input_tokens": 2, "cache_read_input_tokens": 5, "output_tokens": 3}, "total_cost_usd": 0.5})
    status, body = gateway.ask("m", "sys", "the task", 900, "medium", [])
    assert status == 200 and body["content"][0]["text"] == "checks"
    assert body["usage"] == {"input_tokens": 7, "output_tokens": 3, "cost_usd": 0.5}
    got = json.loads(seen.read_text())
    assert got["stdin"] == "the task" and got["cwd"] == []
    assert got["argv"][got["argv"].index("--tools") + 1] == ""
    assert "ANTHROPIC_API_KEY" not in got["env"]


def test_an_answer_that_names_the_account_is_thrown_away(fake):
    fake({"result": "# written for Some.One"})
    private = gateway.account_words()
    assert private == ["some.one", "some.one@mail.example"]
    assert gateway.ask("m", "s", "u", 900, "medium", private)[0] == 502


def test_a_used_up_plan_is_an_error_the_harness_tries_again(fake):
    fake({"is_error": True, "result": "limit reached"})
    assert gateway.ask("m", "s", "u", 900, "medium", [])[0] == 503
