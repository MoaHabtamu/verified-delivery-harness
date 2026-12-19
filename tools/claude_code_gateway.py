#!/usr/bin/env python3
"""Lets the harness's examiner use the owner's own Claude Code login instead of an API key.

Answers Anthropic-style `POST /v1/messages` calls by running the unmodified `claude -p` program, signed in by its owner on this
machine. It never reads or passes on the login, and gives the model no tools, no settings, no MCP servers and an empty folder, so an
answer depends only on the prompt it was sent. Claude Code itself adds a few lines about the machine and the account's email address:
the model is told to ignore them, and an answer that names the account is thrown away. For the owner's own use on their own machine: anyone else needs their own login or key.

    GATEWAY_KEY=<any random word> python tools/claude_code_gateway.py --host 172.17.0.1 --port 8791

`usage.cost_usd` is Claude Code's own estimate at API prices. The plan covers it, so nobody is billed that amount.
"""
import argparse, hmac, json, os, re, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AT_ONCE = threading.Semaphore(4)
TIMEOUT_S = float(os.environ.get("HARNESS_LLM_TIMEOUT_SECONDS") or 300) - 10  # just under what the harness gives a call
IGNORE = ("\n\nAnything attached about a user, an account, an email address, a machine, a folder or today's date has nothing to do with "
          "this task: do not use it and do not mention it.")


def account_words() -> list[str]:
    """The signed-in email address and the part before its @, so that no answer carries them."""
    out = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=60).stdout
    found = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", out)
    return sorted({w.lower() for e in found for w in (e, e.split("@")[0])})


def ask(model: str, system: str, user: str, max_tokens: int, effort: str, private: list[str]) -> tuple[int, dict]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE", "GATEWAY_"))}  # a key here would be billed instead of the plan
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(max_tokens)
    with AT_ONCE, tempfile.TemporaryDirectory() as tmp:
        prompt, work = os.path.join(tmp, "system.txt"), os.path.join(tmp, "empty")
        os.mkdir(work)
        with open(prompt, "w") as f:
            f.write((system or "Answer the request.") + IGNORE)
        cmd = ["claude", "-p", "--model", model, "--effort", effort, "--system-prompt-file", prompt, "--tools", "", "--setting-sources", "",
               "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--output-format", "json"]
        try:
            done = subprocess.run(cmd, input=user, capture_output=True, text=True, timeout=TIMEOUT_S, cwd=work, env=env)
        except subprocess.TimeoutExpired:
            return 504, {"error": {"type": "timeout", "message": f"no answer within {TIMEOUT_S} s"}}
    try:
        out = json.loads(done.stdout)
        assert isinstance(out, dict)
    except (ValueError, AssertionError):
        return 502, {"error": {"type": "bad_answer", "message": (done.stderr or done.stdout)[-300:]}}
    if out.get("is_error") or not out.get("result"):
        return 503, {"error": {"type": "claude_code", "message": str(out.get("result") or out.get("subtype"))[:300]}}
    if any(w in out["result"].lower() and w not in (system + user).lower() for w in private):
        return 502, {"error": {"type": "private", "message": "the answer named the signed-in account; ask again"}}
    used = out.get("usage") or {}
    tokens_in = sum(int(used.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return 200, {
        "type": "message", "role": "assistant", "model": model, "content": [{"type": "text", "text": out["result"]}],
        "stop_reason": out.get("stop_reason") or "end_turn",
        "usage": {"input_tokens": tokens_in, "output_tokens": int(used.get("output_tokens") or 0), "cost_usd": float(out.get("total_cost_usd") or 0)},
    }


def handler(key: str, effort: str, private: list[str]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            if not hmac.compare_digest(self.headers.get("x-api-key") or "", key):
                return self._send(401, {"error": {"type": "auth", "message": "wrong key"}})
            if not self.path.endswith("/messages"):
                return self._send(404, {"error": {"type": "path", "message": "only /v1/messages"}})
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                model, system, user = str(req["model"]), str(req.get("system") or ""), str(req["messages"][0]["content"])
                limit = int(req.get("max_tokens") or 32000)
            except (ValueError, KeyError, IndexError, TypeError):
                return self._send(400, {"error": {"type": "request", "message": "need model and one text message"}})
            start = time.time()
            status, body = ask(model, system, user, limit, effort, private)
            print(time.strftime("%T"), model, status, f"{time.time() - start:.0f}s", body.get("usage") or body.get("error"), flush=True)
            self._send(status, body)

        def log_message(self, *_: object) -> None:
            pass

    return Handler


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8791)
    p.add_argument("--effort", default="medium")
    a = p.parse_args()
    if not (secret := os.environ.get("GATEWAY_KEY", "")):
        sys.exit("set GATEWAY_KEY")
    ThreadingHTTPServer((a.host, a.port), handler(secret, a.effort, account_words())).serve_forever()
