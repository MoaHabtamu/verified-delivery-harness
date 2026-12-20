#!/usr/bin/env python3
"""Plants one bug at every comparison, condition and number of a product's rules.py, one at a time, and lists those its checks do not notice.

The gate plants at most seven (`src/delivery_harness/gate.py`). This is a slower look at what the checks of a finished release miss.

    python tools/plant_every_bug.py <product folder> <checks folder> <output file> [<title>]
"""
import ast, copy, os, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OTHER = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
         ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}


def bugs(source: str) -> list[tuple[int, str, str]]:
    """(line, what was changed, the whole file with the bug) for each place."""
    tree, found = ast.parse(source), []
    for i, node in enumerate(ast.walk(tree)):
        changes = []
        if isinstance(node, ast.Compare):
            changes = [("ops", j) for j in range(len(node.ops)) if type(node.ops[j]) in OTHER]
        elif isinstance(node, ast.BoolOp):
            changes = [("bool", 0)]
        elif isinstance(node, (ast.If, ast.IfExp)):
            changes = [("if", 0)]
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            changes = [("number", 0)]
        for kind, j in changes:
            new = copy.deepcopy(tree)
            spot = list(ast.walk(new))[i]
            before = ast.unparse(spot.test if kind == "if" else spot)
            if kind == "ops":
                spot.ops[j] = OTHER[type(spot.ops[j])]()
            elif kind == "bool":
                spot.op = ast.Or() if isinstance(spot.op, ast.And) else ast.And()
            elif kind == "if":
                spot.test = ast.UnaryOp(ast.Not(), spot.test)
            else:
                spot.value += 1
            after = ast.unparse(spot.test if kind == "if" else spot)
            found.append((node.lineno, f"{before[:110]}  ->  {after[:110]}", ast.unparse(new)))
    return sorted(found, key=lambda b: b[0])


def noticed(product: Path, checks: Path, code: str) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        shutil.copytree(product, app, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        (app / "rules.py").write_text(code, encoding="utf-8")
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "test_holdout.py"], cwd=checks,
                             env={**os.environ, "PRODUCT_APP_DIR": str(app)}, capture_output=True, text=True, timeout=300)
        return run.returncode != 0


if __name__ == "__main__":
    product, checks, out = (Path(a).resolve() for a in sys.argv[1:4])
    source = (product / "rules.py").read_text(encoding="utf-8")
    if noticed(product, checks, ast.unparse(ast.parse(source))):
        sys.exit("the checks fail without a bug")
    all_bugs = bugs(source)
    with ThreadPoolExecutor(int(os.getenv("AT_ONCE", "8"))) as pool:
        seen = list(pool.map(lambda b: noticed(product, checks, b[2]), all_bugs))
    missed = [b for b, s in zip(all_bugs, seen) if not s]
    title = sys.argv[4] if len(sys.argv) > 4 else product.name
    out.write_text(f"{title}\n{len(all_bugs)} bugs planted in rules.py one at a time, {len(all_bugs) - len(missed)} noticed by the checks, {len(missed)} not.\n"
                   "A missed bug may also be one that changes nothing a customer could see.\n\nNot noticed (line of rules.py, change):\n"
                   + "".join(f"{line:4}  {what}\n" for line, what, _ in missed), encoding="utf-8")
    print(title, len(all_bugs), "planted,", len(missed), "missed")
