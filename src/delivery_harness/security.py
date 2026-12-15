"""Authentication and HMAC-SHA256 request signing/verification (RFC 2104) for Factory contract v1.

Sim Hours sends every call with:
  Authorization: Bearer <registration secret>
  X-SimHours-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass


@dataclass
class AuthResult:
    ok: bool
    error: str = ""


def sign_request(secret: str, raw_body: bytes, timestamp: int | None = None) -> dict[str, str]:
    """Generate Authorization and X-SimHours-Signature headers for testing/clients."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    payload = f"{ts}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return {
        "Authorization": f"Bearer {secret}",
        "X-SimHours-Signature": f"t={ts},v1={digest}",
    }


def _parse_signature_header(header_value: str) -> tuple[int, list[str]] | None:
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header_value.split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, val = part.split("=", 1)
        key = key.strip()
        val = val.strip()
        if key == "t":
            try:
                timestamp = int(val)
            except ValueError:
                return None
        elif key == "v1":
            signatures.append(val)
    if timestamp is None or not signatures:
        return None
    return timestamp, signatures


def verify_simhours_request(
    *,
    secret: str,
    authorization_header: str | None,
    signature_header: str | None,
    raw_body: bytes,
    tolerance_seconds: int = 300,
    now: float | None = None,
    allow_unsigned_dev: bool = False,
) -> AuthResult:
    """Verify Bearer token and HMAC-SHA256 signature with timestamp freshness check."""
    if not secret:
        if allow_unsigned_dev:
            return AuthResult(ok=True)
        return AuthResult(ok=False, error="SIMHOURS_REGISTRATION_SECRET is not configured")

    if not authorization_header or not authorization_header.startswith("Bearer "):
        return AuthResult(ok=False, error="Missing or malformed Authorization header")

    provided_token = authorization_header[len("Bearer ") :].strip()
    if not hmac.compare_digest(provided_token.encode("utf-8"), secret.encode("utf-8")):
        return AuthResult(ok=False, error="Invalid Bearer token")

    if not signature_header:
        return AuthResult(ok=False, error="Missing X-SimHours-Signature header")

    parsed = _parse_signature_header(signature_header)
    if parsed is None:
        return AuthResult(ok=False, error="Malformed X-SimHours-Signature header")

    ts, signatures = parsed
    current_ts = time.time() if now is None else now
    if tolerance_seconds > 0 and abs(current_ts - ts) > tolerance_seconds:
        return AuthResult(ok=False, error="Signature timestamp outside allowed freshness window")

    expected = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.".encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()

    if not any(hmac.compare_digest(sig.lower(), expected.lower()) for sig in signatures):
        return AuthResult(ok=False, error="HMAC signature mismatch")

    return AuthResult(ok=True)
