#!/usr/bin/env python3
"""Checks the harness's records against each other and writes AUDIT.md. Reads only files in this repository; needs no network and no model.

    python tools/audit_records.py          # writes AUDIT.md; ends with an error if any record does not add up
"""
import collections, json, re, sys
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
KNOWN_ODD = {("01a27fc8-3000-74e9-9a09-2acae14e2976", q) for q in ("TK-120", "TK-121", "TK-136")}  # CLAIMS.md, gap 16
FRIDAY_OPEN = datetime.fromisoformat("2026-12-18T06:00:00+00:00")


def rows(path: str) -> list[dict]:
    return [json.loads(line) for line in (ROOT / path).read_text(encoding="utf-8").splitlines() if line.strip()]


def audit() -> tuple[str, list[str]]:
    bad: list[str] = []
    out = ["# Audit of the records", "", "Written by `python tools/audit_records.py` from the files named in each section. Nothing here is typed by hand.", ""]

    def check(ok: bool, text: str) -> str:
        if not ok:
            bad.append(text)
        return "yes" if ok else "**NO**"

    stages, releases, issues = rows("ledger/stages.jsonl"), rows("ledger/releases.jsonl"), rows("ledger/issues.jsonl")
    commits = {(c["product_id"], c["commit_sha"]): c for c in rows("ledger/product_commits.jsonl")}
    github = {(g["repo"].split("/")[1], g["issue"]): g for g in rows("ledger/github_issues.jsonl")}

    out += ["## Each release, traced", "",
            "`ledger/releases.jsonl` against the product repository's own commit message (`ledger/product_commits.jsonl`), the stage rows, the issue "
            "ledger and the GitHub issue (`ledger/github_issues.jsonl`).", "",
            "| Release | Commit | Commit names issue, run | Stage rows with this commit | Issue closed in ledger | GitHub issue opened by | Friday product dated after Friday 06:00 UTC |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |"]
    for r in releases:
        name, sha = f"{r['product_id']} {r['version']}", r["commit_sha"]
        c = commits.get((r["product_id"], sha), {})
        mine = [s["stage"] for s in stages if s["commit_sha"] == sha and s["run_id"] == r["run_id"]]
        closed = [i for i in issues if i["product_repo"] == r["product_id"] and i["commit_sha"] == sha and i["status"] == "closed"]
        gh = github.get((r["product_id"], int(closed[0]["issue_id"]) if closed else 0), {})
        ok_commit = c.get("run_id") == r["run_id"] and bool(closed) and c.get("issue", "").lstrip("#") == closed[0]["issue_id"]
        late = "not a Friday product" if r["product_id"].startswith("halden") else check(datetime.fromisoformat(r["timestamp"]) > FRIDAY_OPEN and datetime.fromisoformat(c["committed_at"]) > FRIDAY_OPEN, f"{name}: dated before Friday opened")
        out.append(f"| `{name}` | `{sha[:12]}` | {check(ok_commit, f'{name}: commit message does not match')} (#{closed[0]['issue_id'] if closed else '?'}) | "
                   f"{check({'implement', 'evaluate', 'deploy'} <= set(mine), f'{name}: stage rows missing')} ({', '.join(dict.fromkeys(mine))}) | {check(len(closed) == 1, f'{name}: issue not closed')} | "
                   f"{check(gh.get('account_type') == 'Bot', f'{name}: issue not opened by the app')} (`{gh.get('opened_by')}`) | {late} |")

    gates = collections.defaultdict(list)
    for f in sorted((ROOT / "gate_reports").glob("*.attempt-*.json")) + sorted((ROOT / "gate_reports").glob("*.fallback.json")):
        g = json.loads(f.read_text(encoding="utf-8"))
        gates[(g["product_id"], g["commit_sha"])].append((g["timestamp"], f"{g['passed_checks']}/{g['total_checks']}"))
    live = {(r["product_id"], r["commit_sha"]) for r in releases}
    out += ["", "## Every product commit, failed builds included", "",
            "Each commit in the product repositories (`ledger/product_commits.jsonl`) against its one `analyse` or `implement` row in `ledger/stages.jsonl`: "
            "same product, version, run, order and issue. *Checks* is what the gate counted for that commit (`gate_reports/`); two figures mean that the "
            "examiner changed its checks in between. Cost and time are of that one step, not of the whole release. Writing the checks, questions and "
            "gate runs have rows of their own.", "",
            "| Commit | Product, version | Run | Order | Issue | Step | Made by | Cost | Seconds | Checks | Released |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |"]
    for (product, sha), c in commits.items():
        made = [s for s in stages if s["commit_sha"] == sha and s["stage"] in ("analyse", "implement")]
        s = made[0] if made else collections.defaultdict(str, cost_usd=0.0, duration_s=0.0)
        same = len(made) == 1 and (product, c["version"], c["run_id"], c["order_id"], c["issue"].lstrip("#"), c["subject"].split(":")[0]) == (
            s["product_id"], s["version"], s["run_id"], s["order_id"], s["issue_id"], s["stage"])
        check(same, f"{product} {sha[:12]}: commit and stage row differ")
        out.append(f"| `{sha[:12]}` | `{product}` {c['version']} | `{c['run_id'][:8]}…{c['run_id'][-4:]}` | `{c['order_id']}` | {c['issue']} | {c['subject']} | `{s['model']}` | "
                   f"${s['cost_usd']:.7f} | {s['duration_s']:.1f} | {', then '.join(n for _, n in sorted(gates[(product, sha)])) or '-'} | {'yes' if (product, sha) in live else 'no'} |")
    out += ["", f"{len(commits)} commits, {len(live)} released. Every one agrees with its stage row: {check(len(commits) == sum(s['stage'] in ('analyse', 'implement') and bool(s['commit_sha']) for s in stages), 'stage rows name a commit that is not in the export')}."]

    results = (ROOT / "RESULTS.md").read_text(encoding="utf-8")
    cost, secs = sum(s["cost_usd"] for s in stages), sum(s["duration_s"] for s in stages)
    by_release = collections.defaultdict(lambda: [0.0, 0.0])
    for s in stages:
        by_release[(s["product_id"], s["version"])][0] += s["cost_usd"]
        by_release[(s["product_id"], s["version"])][1] += s["duration_s"]
    printed = re.findall(r"^\| `([\w-]+)` \| `(v\d)` \| `[\w-]+` \| `\w+` \| \d+ \| \$([\d.]+) \| ([\d.]+) \|$", results, re.M)
    ok_rel = len(printed) == len(releases) and all(abs(by_release[(p, v)][0] - float(c)) < 1e-9 and abs(by_release[(p, v)][1] - float(t)) < 0.02 for p, v, c, t in printed)
    rel_sum = sum(float(c) for _, _, c, _ in printed)
    out += ["", "## Figures", "", "`RESULTS.md` against sums made here from `ledger/stages.jsonl` and `deliveries/`.", "",
            "| Figure | From the records | Agrees with `RESULTS.md` |", "| :--- | ---: | :--- |",
            f"| Cost of all stages | ${cost:.7f} | {check(f'${cost:.7f}' in results, 'total stage cost')} |",
            f"| Time of all stages | {secs:.2f} s | {check(f'{secs:.2f}s' in results, 'total stage time')} |",
            f"| Cost and time of each of the {len(printed)} releases | sum ${rel_sum:.7f} | {check(ok_rel and abs(rel_sum - cost) < 1e-9, 'release costs')} |"]

    out += ["", "## Every delivery and the version that answered it", "",
            "`deliveries/<run>.jsonl`. A ticket that arrives during a change is *held*: it gets a first answer (`deferred`, logged as `harness-hold`) and is "
            "processed under `<request id>:after-change` once the new version is live.", "",
            "| Run | Product | Rows by version | Held | Held, then processed by the new version | Held and never processed | Rows with no version | Still `deferred` in their last row |",
            "| :--- | :--- | :--- | ---: | :--- | ---: | ---: | ---: |"]
    dcost = 0.0
    for f in sorted((ROOT / "deliveries").glob("*.jsonl")):
        D = rows(f"deliveries/{f.name}")
        dcost += sum(d.get("cost_usd") or 0 for d in D)
        held = {d["request_id"] for d in D if d["served_by_version"] == "harness-hold"}
        after = {d["request_id"].removesuffix(":after-change"): d["status"] for d in D if d["request_id"].endswith(":after-change") and d["served_by_version"].startswith("v")}
        done, last = set(after), {d["request_id"].removesuffix(":after-change").removesuffix(":retry"): d["status"] for d in D}
        how = ", ".join(f"{k} {v}" for k, v in sorted(collections.Counter(after[h] for h in held & done).items()))
        none = sum(not d["served_by_version"] for d in D)
        check(not (held - done) and not none, f"{f.name}: deliveries without a version")
        out.append(f"| `{f.stem}` | `{D[0]['product_id']}` | {', '.join(f'{k} {v}' for k, v in sorted(collections.Counter(d['served_by_version'] or 'none' for d in D).items()))} | {len(held)} | {len(held & done)}{f" ({how})" if how else ""} | {len(held - done)} | {none} | {sum(v == "deferred" for v in last.values())} |")
    out += ["", f"Model cost of all deliveries: ${dcost:.7f}; agrees with `RESULTS.md`: {check(f'${dcost:.7f}' in results, 'delivery cost')}."]

    # What Sim Hours was told, reply by reply, against the rows in deliveries/.
    relay, logged = rows("ledger/relay_traffic.jsonl"), collections.defaultdict(list)
    for f in (ROOT / "deliveries").glob("*.jsonl"):
        for d in rows(f"deliveries/{f.name}"):
            logged[(d["run_id"], d["request_id"])].append((d["status"], d["served_by_version"]))
    run_of = {m["body"]["message_id"]: m["body"].get("run_id") for m in relay if m["dir"] == "item"}
    compared, odd = collections.Counter(), []
    for m in relay:
        told = m["body"].get("output") if m["dir"] == "reply" else None
        run = run_of.get(m["body"].get("message_id"))
        if isinstance(told, dict) and told.get("request_id") and run:
            compared[run] += 1
            if (told["status"], told.get("served_by_version") or "harness-hold") not in logged[(run, told["request_id"])]:
                odd.append((run, told["request_id"]))
    check(set(odd) == KNOWN_ODD, f"replies that differ from deliveries/: {sorted(set(odd) ^ KNOWN_ODD)}")
    out += ["", f"Each of the {sum(compared.values())} replies to a delivery in `ledger/relay_traffic.jsonl` was compared with the rows in `deliveries/`, for status and version. "
            f"{len(odd)} have no matching row: {', '.join(f'`{q}`' for _, q in odd)}, all in interim run 1. Their first answer, `deferred` while the change was put live, was not logged (`CLAIMS.md`, gap 16)."]

    out += ["", "## Gate", "", "The report of each released commit in `gate_reports/`. Which check covers which rule is in its `rule_coverage`.", "",
            "| Release | Checks passed | Rules with a passing check | Rules without | Money checks run | Planted bugs caught | Planted bugs missed |", "| :--- | ---: | ---: | :--- | ---: | ---: | :--- |"]
    for r in releases:
        base = ROOT / "gate_reports" / f"{r['product_id']}-{r['version']}"
        fallback = Path(f"{base}.fallback.json")
        g = json.loads((fallback if fallback.exists() else Path(f"{base}.json")).read_text(encoding="utf-8"))
        name = f"{r['product_id']} {r['version']}"
        check(g["commit_sha"] == r["commit_sha"] and g["passed"], f"{name}: gate report is of another commit or failed")
        if fallback.exists():
            out.append(f"| `{name}` (safe fallback) | {g['passed_checks']}/{g['total_checks']} | 0 | all: it hands every request to a person | - | - | - |")
            continue
        missed = [m["mutant_id"] for m in g["mutations"] if m["status"] == "survived"]
        out.append(f"| `{name}` | {g['passed_checks']}/{g['total_checks']} | {len(g['rule_coverage'])} | {', '.join(g['uncovered_rules']) or 'none'} | {g['money_checks_repeats']} times | {g['killed_mutants']} of {g['killed_mutants'] + len(missed)} | {', '.join(missed) or 'none'} |")

    out += ["", "## Molds", "", "`molds/`, each copied from the released commit. `is_default: true` marks what nobody said; `molds/README.md` lists what those marks miss.", "",
            "| Mold | Rules | Marked as default | Decisions | Marked as default | Rules or decisions without a reason | Without a source | Cites an answer that is not in `conversations/` |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in releases:
        m = yaml.safe_load((ROOT / "molds" / f"{r['product_id']}-{r['version']}.yaml").read_text(encoding="utf-8"))
        turns = {t["turn_id"] for f in (ROOT / "conversations").glob(f"{r['product_id']}-*.json") for t in json.loads(f.read_text(encoding="utf-8"))["turns"]}
        every = m["rules"] + m["decisions"]
        lost = [e for e in every if any(q not in turns for q in re.findall(r"v\d:Q\d+", e["source"]))]
        blank = [sum(not (e.get(k) or "").strip() for e in every) for k in ("reason", "source")]
        check(not lost and not any(blank), f"{r['product_id']} {r['version']}: mold entries without reason, source or conversation")
        out.append(f"| `{r['product_id']}-{r['version']}` | {len(m['rules'])} | {sum(e['is_default'] for e in m['rules'])} | {len(m['decisions'])} | {sum(e['is_default'] for e in m['decisions'])} | {blank[0]} | {blank[1]} | {len(lost)} |")
    out += ["", "## Result", "", f"Everything above adds up, except the first answers to {len(KNOWN_ODD)} tickets of interim run 1 that were not logged (named above)." if not bad else "Does not add up: " + "; ".join(bad), ""]
    return "\n".join(out), bad


if __name__ == "__main__":
    text, problems = audit()
    (ROOT / "AUDIT.md").write_text(text, encoding="utf-8")
    sys.exit("\n".join(problems) if problems else None)
