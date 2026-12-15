"""Tests for Bearer + RFC 2104 HMAC-SHA256 request authentication."""

from __future__ import annotations

import time

from delivery_harness.security import sign_request, verify_simhours_request


def test_valid_signed_request_passes():
    secret = "super-secret-key"
    body = b'{"jsonrpc":"2.0","id":1,"method":"tools/call"}'
    now = 1765740000
    headers = sign_request(secret, body, timestamp=now)
    res = verify_simhours_request(
        secret=secret,
        authorization_header=headers["Authorization"],
        signature_header=headers["X-SimHours-Signature"],
        raw_body=body,
        now=now + 5,
    )
    assert res.ok is True


def test_tampered_body_rejected():
    secret = "super-secret-key"
    body = b'{"amount":10}'
    headers = sign_request(secret, body, timestamp=int(time.time()))
    res = verify_simhours_request(
        secret=secret,
        authorization_header=headers["Authorization"],
        signature_header=headers["X-SimHours-Signature"],
        raw_body=b'{"amount":1000}',
    )
    assert res.ok is False
    assert "mismatch" in res.error.lower()


def test_stale_timestamp_rejected():
    secret = "super-secret-key"
    body = b"{}"
    old_ts = 1765740000
    headers = sign_request(secret, body, timestamp=old_ts)
    res = verify_simhours_request(
        secret=secret,
        authorization_header=headers["Authorization"],
        signature_header=headers["X-SimHours-Signature"],
        raw_body=body,
        tolerance_seconds=300,
        now=old_ts + 301,
    )
    assert res.ok is False
    assert "freshness" in res.error.lower()


def test_wrong_bearer_rejected():
    secret = "super-secret-key"
    body = b"{}"
    headers = sign_request(secret, body)
    res = verify_simhours_request(
        secret=secret,
        authorization_header="Bearer wrong-token",
        signature_header=headers["X-SimHours-Signature"],
        raw_body=body,
    )
    assert res.ok is False
