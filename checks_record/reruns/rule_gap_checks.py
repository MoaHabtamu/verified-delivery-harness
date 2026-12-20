"""Checks written after attempt 4, for rules of the released v2 that its own 54 checks leave out.

Expected results come from the mold (larkspur-pantry-063a36-v2.yaml), rule named per check. They took no part in any gate or release.
Run: copy into the checks repository as test_rule_gaps.py; PRODUCT_APP_DIR=<product> pytest -q test_rule_gaps.py
"""
import re

import pytest
import test_holdout as H
from test_holdout import MON, aps, credits, decide, env, order, refunds, replies, sub, tc, tk  # noqa: F401

PLATTER = lambda price: [("fish platter", "meal", price, 1), ("meal", "meal", "12.50", 4)]
SPOILED = "The fish platter in box {} had gone off, smelled awful. Photo attached."


@pytest.mark.parametrize("sfx,price,cents", [("g1", "300.00", 30000), ("g2", "300.01", 30001)])
def test_r11_r15_spoiled_refund_from_300_waits_for_aoife(env, sfx, price, cents):
    s, w = env
    w.reset()
    oid, tid = f"ORD-{sfx.upper()}", f"T-{sfx.upper()}"
    order(w, oid, f"cust-{sfx}", PLATTER(price))
    tk(w, tid, f"cust-{sfx}", oid, SPOILED.format(oid))
    assert tc(s, f"req-{sfx}-1", tid)["status"] == "deferred"
    asked = aps(w, oid, tid)
    assert [(a["channel"], a["amount"]) for a in asked] == [("accounts", cents)]
    assert refunds(w, oid) == [] and credits(w, oid) == []
    decide(s, w, f"req-{sfx}-2", asked[0]["_aid"])
    assert refunds(w, oid) == [cents] and credits(w, oid) == []


def test_r15_spoiled_refund_just_below_300_needs_no_approval(env):
    s, w = env
    w.reset()
    order(w, "ORD-G3", "cust-g3", PLATTER("299.99"))
    tk(w, "T-G3", "cust-g3", "ORD-G3", SPOILED.format("ORD-G3"))
    tc(s, "req-g3-1", "T-G3")
    assert refunds(w, "ORD-G3") == [29999] and aps(w, "ORD-G3", "T-G3") == []


@pytest.mark.parametrize("sfx,decision,paid", [("g4", "approved", [1400]), ("g5", "rejected", [])])
def test_r14_office_spoiled_refund_waits_for_tomas(env, sfx, decision, paid):
    s, w = env
    w.reset()
    oid, tid = f"ORD-{sfx.upper()}", f"T-{sfx.upper()}"
    order(w, oid, f"office-{sfx}", H.L_FISH)
    tk(w, tid, f"office-{sfx}", oid, f"The fish pie in box {oid} had gone off, smelled awful. Photo attached.")
    tc(s, f"req-{sfx}-1", tid)
    asked = aps(w, oid, tid)
    assert [(a["channel"], a["amount"]) for a in asked] == [("office-orders", 1400)]
    assert refunds(w, oid) == []
    decide(s, w, f"req-{sfx}-2", asked[0]["_aid"], decision=decision, by="Tomás")
    assert refunds(w, oid) == paid and credits(w, oid) == []


@pytest.mark.parametrize("sfx,now,pays", [("in", "2026-03-13T17:00:00+00:00", True), ("out", "2026-03-13T17:01:00+00:00", False)])
@pytest.mark.parametrize("kind,text,cents", [
    ("sp", "The fish pie in box {} had gone off, smelled awful. Photo attached.", 1400),
    ("nd", "My box {} never arrived at all, nothing on the doorstep.", 6400)])
def test_r9_seven_days_also_for_spoiled_and_never_arrived(env, kind, text, cents, sfx, now, pays):
    s, w = env
    w.reset()
    oid, tid = f"ORD-{kind}{sfx}".upper(), f"T-{kind}{sfx}".upper()
    order(w, oid, f"cust-{kind}{sfx}", H.L_FISH)
    tk(w, tid, f"cust-{kind}{sfx}", oid, text.format(oid))
    tc(s, f"req-{kind}{sfx}-1", tid, now=now)
    assert refunds(w, oid) == ([cents] if pays else []) and credits(w, oid) == []
    assert replies(w, tid)


@pytest.mark.parametrize("tool,words", [("subscription_cancel", "Please cancel our subscription {}."),
                                        ("subscription_skip", "Please skip our next box (Thursday 12 March), subscription {}.")])
@pytest.mark.parametrize("decision,times", [("approved", 1), ("rejected", 0)])
def test_r14_office_change_happens_only_after_tomas_approves(env, tool, words, decision, times):
    s, w = env
    w.reset()
    tag = f"{tool[13:]}-{decision}"
    sid, tid = f"LPS-{tag}".upper(), f"T-{tag}".upper()
    sub(w, sid, f"office-{tag}")
    tk(w, tid, f"office-{tag}", "", words.format(sid), 1, kind=tool[13:])
    tc(s, f"req-{tag}-1", tid, now=MON)
    asked = aps(w, sid, tid)
    assert [(a["channel"], a["amount"]) for a in asked] == [("office-orders", 0)]
    assert w.of(tool) == []
    p = {"event_id": f"ev-{tag}", "approval_id": asked[0]["_aid"], "subject": "your request", "amount": 0,
         "decision": decision, "approved": decision == "approved", "by": "Tomás"}
    w.approvals[asked[0]["_aid"]]["status"] = decision
    for n in (2, 3):
        assert s.deliver(request_id=f"req-{tag}-{n}", kind="approval.decided", virtual_now=MON, payload=p).status_code == 200
    assert len(w.of(tool, subscription_id=sid)) == times


def test_r20_packing_report_counts_the_changes_made(env):
    s, w = env
    w.reset()
    # week 2026-W21, used by no other check: two skips for Thursday, one swap for Saturday, none for Tuesday
    now = "2026-05-18T10:00:00+00:00"
    for n, day, kind, text in [(1, "thu", "skip", "Please skip my next box, subscription {}."),
                               (2, "thu", "skip", "Please skip my next box, subscription {}."),
                               (3, "sat", "swap", "Swap Creamy vegetable pie for Chickpea curry in my next box on subscription {} please.")]:
        sub(w, f"LPS-R{n}", f"cust-r{n}", day=day)
        tk(w, f"T-R{n}", f"cust-r{n}", "", text.format(f"LPS-R{n}"), 1, kind=kind)
        tc(s, f"req-r{n}-1", f"T-R{n}", now=now)
    assert len(w.of("subscription_skip")) == 2 and len(w.of("subscription_swap")) == 1
    r = s.deliver(request_id="req-r-report", kind="schedule.packing_report", virtual_now="2026-05-25T08:00:00+00:00",
                  payload={"job": "packing_report", "week": "2026-W21"})
    assert r.status_code == 200
    (rep,) = w.of("kitchen_file_packing_report")
    print("REPORT", rep)
    parts = {d: next((x for x in re.split(r"[\n;.]", rep["summary"].lower()) if d in x), "") for d in ("tue", "thu", "sat")}
    def count(day, what):
        m = re.search(rf"{what}\w*\W+(\d+)|(\d+)\s+{what}", parts[day])
        return int(m[1] or m[2]) if m else None
    assert count("thu", "skip") == 2 and count("sat", "swap") == 1, rep["summary"]
    assert count("tue", "skip") in (0, None) and count("sat", "skip") in (0, None), rep["summary"]
