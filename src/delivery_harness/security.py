"""Standard Webhooks signing and verification for Factory contract v1.

Sim Hours signs every HTTPS call to the front door, and every webhook to a product, with:
  webhook-id:        unique message id (a retry carries the same id)
  webhook-timestamp: unix seconds
  webhook-signature: space-separated list of "v1,<base64 HMAC-SHA256("<id>.<timestamp>.<raw body>")>"

The key is the `whsec_...` secret: base64 after the prefix, per the Standard Webhooks specification.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

SECRET_PREFIX = "whsec_"
MAX_MESSAGE_ID_LENGTH = 256


@dataclass
class AuthResult:
    ok: bool
    error: str = ""
    message_id: str = ""


def _b64decode(value: str) -> bytes | None:
    normalized = value.strip().replace("-", "+").replace("_", "/").rstrip("=")
    try:
        return base64.b64decode(normalized + "=" * (-len(normalized) % 4), validate=True) or None
    except (binascii.Error, ValueError):
        return None


def _signing_keys(secret: str) -> list[bytes]:
    """Key bytes for `secret`, preferred first.

    A `whsec_` secret is base64 (the specification); the literal string is also accepted when verifying,
    because the contract words it as "keyed with your whsec_... secret". Both need the whole secret.
    """
    literal = secret.encode("utf-8")
    if not secret.startswith(SECRET_PREFIX):
        return [literal]
    decoded = _b64decode(secret[len(SECRET_PREFIX) :])
    return [decoded, literal] if decoded else [literal]


def _signature(key: bytes, message_id: str, timestamp: int | str, raw_body: bytes) -> bytes:
    signed = f"{message_id}.{timestamp}.".encode("utf-8") + raw_body
    return hmac.new(key, signed, hashlib.sha256).digest()


def sign_request(
    secret: str,
    raw_body: bytes,
    timestamp: int | None = None,
    message_id: str | None = None,
) -> dict[str, str]:
    """Generate Standard Webhooks headers for `raw_body`."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    mid = message_id or f"msg_{uuid.uuid4().hex}"
    digest = base64.b64encode(_signature(_signing_keys(secret)[0], mid, ts, raw_body)).decode("ascii")
    return {"webhook-id": mid, "webhook-timestamp": str(ts), "webhook-signature": f"v1,{digest}"}


def verify_simhours_request(
    *,
    secret: str,
    headers: Mapping[str, str],
    raw_body: bytes,
    tolerance_seconds: int = 300,
    now: float | None = None,
    allow_unsigned_dev: bool = False,
) -> AuthResult:
    """Verify Standard Webhooks headers over the exact raw body, including timestamp freshness."""
    if not secret:
        if allow_unsigned_dev:
            # Unsigned, but a repeated webhook-id still gets the first answer.
            sent_id = next((str(v).strip() for k, v in headers.items() if str(k).lower() == "webhook-id"), "")
            return AuthResult(ok=True, message_id=sent_id)
        return AuthResult(ok=False, error="Signing secret is not configured")

    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    message_id = lowered.get("webhook-id", "").strip()
    raw_ts = lowered.get("webhook-timestamp", "").strip()
    signature_header = lowered.get("webhook-signature", "").strip()
    if not message_id or not raw_ts or not signature_header:
        return AuthResult(ok=False, error="Missing webhook-id, webhook-timestamp or webhook-signature header")
    if len(message_id) > MAX_MESSAGE_ID_LENGTH:
        return AuthResult(ok=False, error="Malformed webhook-id header")
    if not (raw_ts.isascii() and raw_ts.isdigit()):
        return AuthResult(ok=False, error="Malformed webhook-timestamp header")

    current_ts = time.time() if now is None else now
    if tolerance_seconds > 0 and abs(current_ts - int(raw_ts)) > tolerance_seconds:
        return AuthResult(ok=False, error="Signature timestamp outside allowed freshness window")

    provided = []
    for part in signature_header.split():
        version, _, value = part.partition(",")
        decoded = _b64decode(value) if version == "v1" else None
        if decoded:
            provided.append(decoded)
    if not provided:
        return AuthResult(ok=False, error="Malformed webhook-signature header")

    expected = [_signature(key, message_id, raw_ts, raw_body) for key in _signing_keys(secret)]
    if not any(hmac.compare_digest(sig, exp) for sig in provided for exp in expected):
        return AuthResult(ok=False, error="Webhook signature mismatch")
    return AuthResult(ok=True, message_id=message_id)
