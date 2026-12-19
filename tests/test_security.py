"""Tests for Standard Webhooks request authentication."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import pytest

from delivery_harness.product_template.runtime_lib import sign_webhook
from delivery_harness.security import sign_request, verify_simhours_request

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
BODY = b'{"test": 2432232314}'
NOW = 1614265330


def _verify(headers, body=BODY, secret=SECRET, now=NOW):
    return verify_simhours_request(secret=secret, headers=headers, raw_body=body, now=now)


def test_matches_the_published_standard_webhooks_vector():
    """The example used by the Standard Webhooks reference libraries."""
    headers = {
        "webhook-id": "msg_p5jXN8AQM9LWM0D4loKWxJek",
        "webhook-timestamp": str(NOW),
        "webhook-signature": "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=",
    }
    res = _verify(headers)
    assert res.ok, res.error
    assert res.message_id == "msg_p5jXN8AQM9LWM0D4loKWxJek"
    assert sign_request(SECRET, BODY, NOW, headers["webhook-id"]) == headers


def test_key_may_be_the_literal_secret():
    signed = f"m1.{NOW}.".encode() + BODY
    digest = base64.b64encode(hmac.new(SECRET.encode(), signed, hashlib.sha256).digest()).decode()
    assert _verify({"webhook-id": "m1", "webhook-timestamp": str(NOW), "webhook-signature": f"v1,{digest}"}).ok


def test_any_signature_in_the_list_may_match_and_header_case_is_ignored():
    h = sign_request(SECRET, BODY, NOW)
    other = sign_request("whsec_AAAA", BODY, NOW, h["webhook-id"])["webhook-signature"]
    assert _verify(
        {
            "Webhook-Id": h["webhook-id"],
            "Webhook-Timestamp": h["webhook-timestamp"],
            "Webhook-Signature": f"v1a,xyz {other} {h['webhook-signature']}",
        }
    ).ok


@pytest.mark.parametrize("skew,ok", [(300, True), (-300, True), (301, False), (-301, False)])
def test_timestamp_window(skew, ok):
    assert _verify(sign_request(SECRET, BODY, NOW), now=NOW + skew).ok is ok


@pytest.mark.parametrize(
    "change",
    [
        {"webhook-id": "another"},
        {"webhook-id": ""},
        {"webhook-timestamp": str(NOW + 1)},
        {"webhook-timestamp": "soon"},
        {"webhook-signature": "v1,"},
        {"webhook-signature": "v2,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="},
        {"webhook-signature": ""},
    ],
)
def test_tampered_headers_rejected(change):
    assert not _verify({**sign_request(SECRET, BODY, NOW), **change}).ok


def test_tampered_body_wrong_secret_and_old_scheme_rejected():
    headers = sign_request(SECRET, BODY, NOW)
    assert not _verify(headers, body=BODY + b" ").ok
    assert not _verify(headers, secret="whsec_AAAA").ok
    assert not _verify({"authorization": f"Bearer {SECRET}", "x-simhours-signature": f"t={NOW},v1=abc"}).ok


def test_missing_secret_is_refused_unless_unsigned_dev():
    assert not verify_simhours_request(secret="", headers={}, raw_body=b"").ok
    assert verify_simhours_request(secret="", headers={}, raw_body=b"", allow_unsigned_dev=True).ok


def test_product_signer_agrees_with_the_verifier():
    assert _verify(sign_webhook(SECRET, "evt-1", BODY), now=time.time()).ok
