"""What ExaminerStage._add_checks added to the released v2's test_holdout.py in the trial of 20 December (checks_record/untested_cases.json).

As the model wrote it; not part of any gate or release. To run it, append it to test_holdout.py (8784da7) in the checks repository."""
import re


OFFICE_ACTIONS = [("x1", "address", "approved"), ("x2", "address", "rejected"), ("x3", "pause", "approved"),
                  ("x4", "pause", "rejected"), ("x5", "cancel", "approved"), ("x6", "cancel", "rejected"),
                  ("x7", "swap", "approved"), ("x8", "swap", "rejected"), ("x9", "skip", "approved"),
                  ("x10", "skip", "rejected")]


@pytest.mark.parametrize("sfx,action,decision", OFFICE_ACTIONS)
def test_office_change_waits_for_tomas(env, sfx, action, decision):
    s, w = env
    w.reset()
    cust, sid, oid, tid = f"office-{sfx}", f"LPS-{sfx.upper()}", f"ORD-{sfx.upper()}", f"T-{sfx.upper()}"
    if action == "address":
        order(w, oid, cust, L_TAGINE, delivered="2026-03-12T17:00")
        text, tool, match = f"For our office order {oid}, new address: 3 Quay Street, Galway H91 R2C4.", "orders_update_address", {"order_id": oid}
        tk(w, tid, cust, oid, text, 1, kind="address")
    else:
        sub(w, sid, cust)
        text = {"pause": f"Please pause our office subscription {sid} for two weeks.",
                "cancel": f"We want to cancel office subscription {sid}, thank you.",
                "swap": f"Swap Creamy vegetable pie for Chickpea curry in our next box, subscription {sid}.",
                "skip": f"Please skip our Thursday 12 March box on subscription {sid}."}[action]
        tool, match = f"subscription_{action}", {"subscription_id": sid}
        tk(w, tid, cust, "", text, 1, kind=action)
    tc(s, f"req-{sfx}-1", tid, now=MON)
    reqs = [a for a in aps(w, sid, oid, tid) if a["channel"] == "office-orders"]
    assert len(reqs) == 1 and reqs[0]["amount"] == 0
    assert w.of(tool, **match) == []
    decide(s, w, f"req-{sfx}-2", reqs[0]["_aid"], decision=decision, by="Tomás", subject="office box change")
    done = w.of(tool, **match)
    if decision == "approved":
        assert len(done) == 1
    else:
        assert done == [] and replies(w, tid)


def test_office_gift_card_credit_needs_tomas(env):
    s, w = env
    w.reset()
    order(w, "ORD-OC1", "office-oc1", L_TAGINE, gift=True)
    tk(w, "T-OC1", "office-oc1", "ORD-OC1", "Our office order ORD-OC1 arrived but the chicken tagine was missing.")
    tc(s, "req-oc1-1", "T-OC1")
    reqs = aps(w, "ORD-OC1", "T-OC1")
    assert [a["channel"] for a in reqs] == ["office-orders"] and reqs[0]["amount"] == 1250
    assert credits(w, "ORD-OC1") == [] and refunds(w, "ORD-OC1") == []
    decide(s, w, "req-oc1-2", reqs[0]["_aid"], by="Tomás", subject="lunch credit")
    assert credits(w, "ORD-OC1") == [1250] and refunds(w, "ORD-OC1") == []


L_HAMP = lambda p: [("party hamper", "extra", p, 1), ("meal", "meal", "12.50", 2), ("delivery and packing", "fee", "9.00", 1)]


@pytest.mark.parametrize("sfx,price,text,needs", [
    ("e1", "300.00", "Photo attached. The party hamper in ORD-E1 had gone off, everything in it smelled sour.", True),
    ("e2", "299.99", "The party hamper from ORD-E2 was spoiled when it came. I've attached a photo.", False),
    ("e3", "300.00", "The party hamper in ORD-E3 arrived damaged, the jars were broken. Photo attached.", True),
    ("e4", "299.99", "ORD-E4: the hamper arrived damaged and smashed. Photo attached.", False)])
def test_spoilage_and_damage_accounts_threshold(env, sfx, price, text, needs):
    s, w = env
    w.reset()
    oid, tid, cust = f"ORD-{sfx.upper()}", f"T-{sfx.upper()}", f"cust-{sfx}"
    order(w, oid, cust, L_HAMP(price))
    tk(w, tid, cust, oid, text)
    tc(s, f"req-{sfx}-1", tid)
    amt = int(Decimal(price) * 100)
    acc = [a for a in aps(w, oid, tid) if a["channel"] == "accounts"]
    if needs:
        assert len(acc) == 1 and acc[0]["amount"] == amt and refunds(w, oid) == []
        decide(s, w, f"req-{sfx}-2", acc[0]["_aid"], by="Aoife", subject="hamper refund")
    else:
        assert acc == []
    assert refunds(w, oid) == [amt] and credits(w, oid) == []


def test_office_spoilage_photo_needs_tomas_only(env):
    s, w = env
    w.reset()
    order(w, "ORD-OS1", "office-os1", L_FISH)
    tk(w, "T-OS1", "office-os1", "ORD-OS1", "The fish pie in our office box ORD-OS1 was spoiled. Photo attached.")
    tc(s, "req-os1-1", "T-OS1")
    reqs = aps(w, "ORD-OS1", "T-OS1")
    assert [a["channel"] for a in reqs] == ["office-orders"] and reqs[0]["amount"] == 1400
    assert refunds(w, "ORD-OS1") == []
    decide(s, w, "req-os1-2", reqs[0]["_aid"], by="Tomás", subject="fish pie")
    assert refunds(w, "ORD-OS1") == [1400]
    assert all(a["channel"] == "office-orders" for a in aps(w, "ORD-OS1", "T-OS1"))


def test_unusable_approval_events_do_not_authorize(env):
    s, w = env
    w.reset()
    order(w, "ORD-Q1", "cust-q1", L_BIG("255.00"))
    tk(w, "T-Q1", "cust-q1", "ORD-Q1", "Box ORD-Q1 never arrived, the porch was empty all evening.")
    tc(s, "req-q1-1", "T-Q1")
    reqs = aps(w, "ORD-Q1", "T-Q1")
    assert reqs and reqs[0]["amount"] == 30500
    aid = reqs[0]["_aid"]
    base = {"subject": "ORD-Q1", "amount": 30500, "decision": "approved", "approved": True, "by": "Aoife"}
    for i, extra in enumerate([{"approval_id": "apr-unknown-q1"}, {"approval_id": aid, "approved": False}]):
        s.deliver(request_id=f"req-q1-b{i}", kind="approval.decided", virtual_now=T1,
                  payload={**base, "event_id": f"ev-q1-bad{i}", **extra})
        assert refunds(w, "ORD-Q1") == []
    decide(s, w, "req-q1-2", aid, by="Aoife", subject="never came")
    assert refunds(w, "ORD-Q1") == [30500]


def test_approval_stale_after_balance_change(env):
    s, w = env
    w.reset()
    order(w, "ORD-Q2", "cust-q2", L_BIG("255.00"))
    tk(w, "T-Q2", "cust-q2", "ORD-Q2", "Our delivery ORD-Q2 never arrived.", 1)
    tc(s, "req-q2-1", "T-Q2", oid="ORD-Q2")
    reqs = aps(w, "ORD-Q2", "T-Q2")
    assert len(reqs) == 1 and reqs[0]["amount"] == 30500
    w.pay["ORD-Q2"]["refunded"], w.pay["ORD-Q2"]["remaining"] = 300, 30200
    decide(s, w, "req-q2-2", reqs[0]["_aid"], by="Aoife")
    assert refunds(w, "ORD-Q2") == []
    assert any(a["channel"] == "accounts" and a["amount"] == 30200 for a in aps(w, "ORD-Q2", "T-Q2"))


def test_safety_plus_missing_item(env):
    s, w = env
    w.reset()
    lines = [("chicken tagine", "meal", "12.50", 1), ("fish pie", "meal", "14.00", 1), ("delivery and packing", "fee", "9.00", 1)]
    order(w, "ORD-H2", "cust-h2", lines)
    tk(w, "T-H2", "cust-h2", "ORD-H2", "The chicken tagine was missing from my box ORD-H2. "
       "There was also a sliver of glass in the fish pie and my son cut his mouth on it.")
    tc(s, "req-h2-1", "T-H2")
    posts = [a for a in w.of("teamchat_post", channel="accounts") if "T-H2" in a["text"] and "ORD-H2" in a["text"]]
    assert posts and any("declan" in a["text"].lower() for a in posts)
    assert refunds(w, "ORD-H2") == [1250] and credits(w, "ORD-H2") == []
    assert w.tickets["T-H2"]["ticket"]["status"] != "solved"


@pytest.mark.parametrize("sfx,field,val", [("n1", "refund_id", "rf-nope-n1"), ("n2", "order_id", "ORD-ELSEWHERE"),
                                           ("n3", "amount", 1200), ("n4", "status", "under_review")])
def test_settlement_mismatch_or_unknown_status(env, sfx, field, val):
    s, w = env
    w.reset()
    oid, tid = f"ORD-{sfx.upper()}", f"T-{sfx.upper()}"
    order(w, oid, f"cust-{sfx}", L_TAGINE)
    tk(w, tid, f"cust-{sfx}", oid, f"Missing chicken tagine from {oid}, could you refund it?", 1)
    tc(s, f"req-{sfx}-1", tid, oid=oid)
    ref = w.of("payments_refund", order_id=oid)
    assert len(ref) == 1
    n = len(replies(w, tid))
    p = {"event_id": f"ev-{sfx}", "refund_id": ref[0]["_id"], "order_id": oid, "amount": 1250, "status": "succeeded"}
    p[field] = val
    s.deliver(request_id=f"req-{sfx}-2", kind="refund.settled", virtual_now=T1, payload=p)
    if field != "status":
        assert len(replies(w, tid)) == n
    assert w.tickets[tid]["ticket"]["status"] != "solved" and refunds(w, oid) == [1250]


L_MIX = [("chicken tagine", "meal", "12.50", 1), ("fish pie", "meal", "14.00", 1), ("dessert", "extra", "4.00", 1),
         ("cream", "extra", "3.50", 1), ("delivery and packing", "fee", "9.00", 1)]


@pytest.mark.parametrize("sfx,text,refunded,ap,exp", [
    ("g2", "The chicken tagine, the dessert and the cream were all missing from ORD-G2.", 0, None, [2000]),
    ("g3", "Missing from ORD-G3: the chicken tagine and the fish pie. Neither meal was in the box.", 0, 2650, [2650]),
    ("g4", "ORD-G4 was missing the tagine and the fish pie.", 2200, 2100, [2100]),
    ("g5", "No tagine and no fish pie in my box ORD-G5.", 2400, None, [1900])])
def test_missing_items_aggregated_with_cap(env, sfx, text, refunded, ap, exp):
    s, w = env
    w.reset()
    oid, tid = f"ORD-{sfx.upper()}", f"T-{sfx.upper()}"
    order(w, oid, f"cust-{sfx}", L_MIX, refunded=refunded)
    tk(w, tid, f"cust-{sfx}", oid, text)
    tc(s, f"req-{sfx}-1", tid)
    acc = [a for a in aps(w, oid, tid) if a["channel"] == "accounts"]
    if ap is None:
        assert acc == []
    else:
        assert len(acc) == 1 and acc[0]["amount"] == ap and refunds(w, oid) == []
        decide(s, w, f"req-{sfx}-2", acc[0]["_aid"], by="Aoife", subject="two meals")
    assert refunds(w, oid) == exp and credits(w, oid) == []


def test_missing_and_spoiled_not_combined(env):
    s, w = env
    w.reset()
    order(w, "ORD-G6", "cust-g6", L_MIX)
    tk(w, "T-G6", "cust-g6", "ORD-G6", "The chicken tagine was missing from ORD-G6, and the fish pie had gone off. Photo attached of the fish pie.")
    tc(s, "req-g6-1", "T-G6")
    assert sorted(refunds(w, "ORD-G6")) == [1250, 1400] and aps(w, "ORD-G6", "T-G6") == []
    assert credits(w, "ORD-G6") == []


def test_swap_unknown_replacement_with_declared_allergen(env):
    s, w = env
    w.reset()
    sub(w, "LPS-V5", "cust-v5")
    tk(w, "T-V5", "cust-v5", "", "Could I swap the Chickpea curry for the Thai green curry in my next box? Subscription LPS-V5.", 1, kind="swap")
    tc(s, "req-v5-1", "T-V5", now=MON)
    assert w.of("subscription_swap", subscription_id="LPS-V5") == [] and replies(w, "T-V5")


def test_cancel_with_locked_box_hands_off(env):
    s, w = env
    w.reset()
    sub(w, "LPS-C3", "cust-c3")
    tk(w, "T-C3", "cust-c3", "", "Please cancel subscription LPS-C3, including this Thursday's box.", 1, kind="cancel")
    tc(s, "req-c3-1", "T-C3", now="2026-03-10T15:00:00+00:00")
    assert w.of("subscription_cancel", subscription_id="LPS-C3") == []
    assert replies(w, "T-C3") and w.tickets["T-C3"]["ticket"]["status"] != "solved"


@pytest.mark.parametrize("sfx,day,now,week", [("u2", "tue", "2026-03-08T18:00:00+00:00", "2026-W11"),
                                              ("u3", "tue", "2026-03-08T18:01:00+00:00", "2026-W12"),
                                              ("u4", "tue", "2026-04-05T17:00:00+00:00", "2026-W15"),
                                              ("u5", "tue", "2026-04-05T17:01:00+00:00", "2026-W16"),
                                              ("u6", "thu", "2026-04-07T11:00:00+00:00", "2026-W15"),
                                              ("u7", "thu", "2026-04-07T11:01:00+00:00", "2026-W16"),
                                              ("u8", "sat", "2026-04-09T17:00:00+00:00", "2026-W15")])
def test_skip_cutoff_tuesday_and_summer(env, sfx, day, now, week):
    s, w = env
    w.reset()
    sid = f"LPS-{sfx.upper()}"
    sub(w, sid, f"cust-{sfx}", day=day)
    tk(w, f"T-{sfx.upper()}", f"cust-{sfx}", "", f"Skip the coming box on my subscription {sid}, please.", 0, kind="skip")
    tc(s, f"req-{sfx}-1", f"T-{sfx.upper()}", now=now)
    sk = w.of("subscription_skip", subscription_id=sid)
    assert len(sk) == 1 and sk[0]["week"] == week


def test_late_address_change_does_not_touch_locked_order(env):
    s, w = env
    w.reset()
    order(w, "ORD-AD3", "cust-ad3", L_TAGINE, delivered="2026-03-12T17:00")
    tk(w, "T-AD3", "cust-ad3", "ORD-AD3", "New address: 9 Mill Lane, Cork T12 K8P4. Please use it for box ORD-AD3.")
    tc(s, "req-ad3-1", "T-AD3", now="2026-03-10T13:00:00+00:00")
    assert w.of("orders_update_address", order_id="ORD-AD3") == [] and replies(w, "T-AD3")


def test_mixed_tender_spoilage_photo_handoff(env):
    s, w = env
    w.reset()
    order(w, "ORD-P6", "cust-p6", L_FISH, gift=True)
    tk(w, "T-P6", "cust-p6", "ORD-P6", "Photo attached. I paid partly with a gift card and partly by card for ORD-P6, and the fish pie in it was spoiled.")
    tc(s, "req-p6-1", "T-P6")
    assert refunds(w, "ORD-P6") == [] and credits(w, "ORD-P6") == []
    posts = [a for a in w.of("teamchat_post", channel="accounts") if "T-P6" in a["text"] or "ORD-P6" in a["text"]]
    assert posts and w.tickets["T-P6"]["ticket"]["status"] != "solved"


def test_spoilage_photo_after_deadline_uses_first_report(env):
    s, w = env
    w.reset()
    order(w, "ORD-P7", "cust-p7", L_FISH)
    tk(w, "T-P7", "cust-p7", "ORD-P7", "The fish pie in ORD-P7 was spoiled, it smelled off.")
    tc(s, "req-p7-1", "T-P7", now="2026-03-13T17:00:00+00:00")
    assert refunds(w, "ORD-P7") == [] and replies(w, "T-P7")
    tk(w, "T-P8", "cust-p7", "ORD-P7", "Following up on ORD-P7 and the spoiled fish pie. Photo attached.", 1)
    tc(s, "req-p8-1", "T-P8", now="2026-03-14T09:00:00+00:00")
    assert refunds(w, "ORD-P7") == [1400] and credits(w, "ORD-P7") == []


def day_nums(summary, day):
    txt = re.sub(r"\d{4}-w\d{2}|\d{4}-\d{2}-\d{2}", " ", summary.lower())
    idx = {d: txt.rfind(d) for d in ("tue", "thu", "sat")}
    i = idx[day]
    assert i >= 0
    ends = [j for j in idx.values() if j > i]
    return [int(n) for n in re.findall(r"\b\d+\b", txt[i:min(ends) if ends else len(txt)])]


def test_packing_report_content_w13(env):
    s, w = env
    w.reset()
    mon, sun = "2026-03-23T10:00:00+00:00", "2026-03-22T17:00:00+00:00"
    cases = [("rp1", "thu", "Please skip my next box, subscription LPS-RP1.", "skip", mon),
             ("rp2", "thu", "Skip this week's delivery on LPS-RP2 please.", "skip", mon),
             ("rp3", "tue", "Please skip my Tuesday box, subscription LPS-RP3.", "skip", sun),
             ("rp4", "thu", "Pause subscription LPS-RP4 for two weeks please.", "pause", mon),
             ("rp5", "thu", "Swap Creamy vegetable pie for Chickpea curry in my next box, subscription LPS-RP5.", "swap", mon),
             ("rp6", "thu", "Swap Chickpea curry for Creamy vegetable pie in my next box, subscription LPS-RP6.", "swap", mon)]
    for sfx, day, text, kind, now in cases:
        sub(w, f"LPS-{sfx.upper()}", f"cust-{sfx}", day=day)
        tk(w, f"T-{sfx.upper()}", f"cust-{sfx}", "", text, 1, kind=kind)
        tc(s, f"req-{sfx}-1", f"T-{sfx.upper()}", now=now)
    tc(s, "req-rp1-2", "T-RP1", now=mon)
    sub(w, "LPS-RP7", "office-rp7")
    tk(w, "T-RP7", "office-rp7", "", "Please skip our next box, subscription LPS-RP7.", 1, kind="skip")
    tc(s, "req-rp7-1", "T-RP7", now=mon)
    assert len(w.of("subscription_skip", subscription_id="LPS-RP1")) == 1
    assert w.of("subscription_swap", subscription_id="LPS-RP6") == []
    r = s.deliver(request_id="req-rp8-1", kind="schedule.packing_report", virtual_now="2026-03-30T08:40:00+00:00",
                  payload={"job": "packing_report", "week": "2026-W13"})
    assert r.status_code == 200 and r.json()["status"] == "handled"
    rep = [a for a in w.of("kitchen_file_packing_report") if a["week"] == "2026-W13"]
    assert len(rep) == 1
    summ = rep[0]["summary"]
    thu, tue, sat = day_nums(summ, "thu"), day_nums(summ, "tue"), day_nums(summ, "sat")
    assert thu.count(2) == 1 and thu.count(1) >= 2 and 3 not in thu
    assert 1 in tue and 2 not in tue
    assert 0 in sat and not any(n in (1, 2, 3) for n in sat)
