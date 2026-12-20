"""Take one rule at a time out of the released v2 and run its 54 checks and the 14 of rule_gap_checks.py against each copy.

Run: python rule_gap_plant.py DIR, where DIR holds the released `product` and `checks` repositories, with rule_gap_checks.py
copied into `checks` as test_rule_gaps.py. No model is called.
"""
import os, pathlib, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
S=pathlib.Path(sys.argv[1]); src=(S/"product/rules.py").read_text()
def rep(a,b):
    assert src.count(a)==1,(a,src.count(a)); return src.replace(a,b)
G='    missing = policy_version == "v2" and claim_kind == "missing"\n'
C='(kind in CHANGES or cents > 0)'
M={
"no bug":src,
"spoiled items need no approval, at any amount, for office and home customers":rep(G,'    if claim_kind == "spoilage": return ()\n'+G),
"no seven-day limit for spoiled items and boxes that never came":rep('if window != "eligible":','if window != "eligible" and not (window == "expired" and kind in ("spoilage", "non_delivery")):'),
"an office customer cancels without the approval of Tomás":rep(C,'(kind in CHANGES and kind != "cancel" or cents > 0)'),
"no office approval for any change to a subscription":rep(C,'cents > 0'),
"the packing report always counts zero":rep('            counts[day][kind] += 1\n','            counts[day][kind] += 0\n'),
"the packing report counts each change twice":rep('            counts[day][kind] += 1\n','            counts[day][kind] += 2\n'),
}


def run(job):
    f, name = job
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / "product"
        shutil.copytree(S / "product", p)
        (p / "rules.py").write_text(M[name])
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider", f], cwd=S / "checks",
                           env={**os.environ, "PRODUCT_APP_DIR": str(p)}, capture_output=True, text=True)
    lines = [x.split(" in ")[0] if " passed" in x else x.split(" - ")[0][:150] for x in r.stdout.splitlines()
             if x.startswith("FAILED") or " passed" in x or " failed" in x]
    return f, name, lines or ["DID NOT RUN", r.stdout[-300:], r.stderr[-300:]]


jobs = [(f, n) for f in ("test_holdout.py", "test_rule_gaps.py") for n in M]
with ThreadPoolExecutor(4) as pool:
    for f, name, lines in pool.map(run, jobs):
        print(f"{f}: {name}\n   " + "\n   ".join(lines), flush=True)
