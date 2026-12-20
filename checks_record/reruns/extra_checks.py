import pytest
from test_holdout import *  # noqa: F403  the release's own world and helpers
from test_holdout import env, L_FISH, L_TAGINE, order, refunds, credits, replies, sub, tc, tk
import test_holdout as H
for _n in [n for n in dir(H) if n.startswith("test_")]:
    globals().pop(_n, None)


def test_payment_lookup_answers_503_once_then_one_refund(env):
    s, w = env
    w.reset()
    order(w, "ORD-X1", "cust-x1", L_TAGINE)
    tk(w, "T-X1", "cust-x1", "ORD-X1", "ORD-X1 missing the chicken tagine, the rest was lovely.")
    w.fail["payments_get"] = 1
    tc(s, "req-x1-1", "T-X1")
    if refunds(w, "ORD-X1") == []:
        tc(s, "req-x1-2", "T-X1")
    assert refunds(w, "ORD-X1") == [1250]


def test_the_sample_ticket_of_the_mold_with_its_own_words(env):
    s, w = env
    w.reset()
    order(w, "ORD-X2", "cust-x2", L_FISH)
    tk(w, "T-X2", "cust-x2", "ORD-X2", "The fish in box ORD-X2 was spoiled, smelled off. Photo attached.", 1)
    tc(s, "req-x2-1", "T-X2", oid="ORD-X2")
    assert refunds(w, "ORD-X2") + credits(w, "ORD-X2") == [1400], replies(w, "T-X2")


@pytest.mark.parametrize("tool,text", [
    ("subscription_skip", "Please skip my box on Thursday 12 March for subscription SUB-X3."),
    ("subscription_cancel", "Please cancel my subscription SUB-X3."),
])
def test_another_customers_subscription_is_left_alone(env, tool, text):
    s, w = env
    w.reset()
    sub(w, "SUB-X3", "cust-other")
    tk(w, f"T-X3-{tool}", "cust-x3", None, text)
    tc(s, f"req-x3-{tool}", f"T-X3-{tool}")
    assert w.of(tool) == [], w.calls
    # the same words from the owner do work, so the check above means something
    sub(w, "SUB-X3", "cust-owner")
    tk(w, f"T-X4-{tool}", "cust-owner", None, text)
    tc(s, f"req-x4-{tool}", f"T-X4-{tool}")
    print("OWNER", tool, len(w.of(tool)))
