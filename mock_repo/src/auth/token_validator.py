"""Token encoding and validation for access tokens issued by AuthService.

Recent change: TokenValidator now requires every token to carry an
`issued_at` claim, so that downstream services can detect stale or replayed
tokens. Any code that mints tokens (see AuthService.login) must be updated
to emit this claim — TokenValidator will reject tokens that omit it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone

from src.auth.models import TokenPayload
from src.config import SECRET_KEY


class TokenValidationError(Exception):
    """Raised when an access token fails validation."""


def _sign(data: bytes) -> str:
    signature = hmac.new(SECRET_KEY.encode("utf-8"), data, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(signature).decode("utf-8").rstrip("=")


def _encode_segment(claims: dict) -> str:
    raw = json.dumps(claims, default=str, sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")


def _decode_segment(segment: str) -> dict:
    padding = "=" * (-len(segment) % 4)
    raw = base64.urlsafe_b64decode(segment + padding)
    return json.loads(raw)


def encode_token(claims: dict) -> str:
    """Encode a claims dict into a signed access token string."""
    payload_segment = _encode_segment(claims)
    signature = _sign(payload_segment.encode("utf-8"))
    return f"{payload_segment}.{signature}"


class TokenValidator:
    """Validates access tokens issued by AuthService."""

    def validate(self, token: str) -> TokenPayload:
        payload_segment, _, signature = token.partition(".")
        if not payload_segment or not signature:
            raise TokenValidationError("Malformed access token.")

        expected_signature = _sign(payload_segment.encode("utf-8"))
        if not hmac.compare_digest(signature, expected_signature):
            raise TokenValidationError("Access token signature is invalid.")

        claims = _decode_segment(payload_segment)

        if "issued_at" not in claims or claims["issued_at"] is None:
            raise TokenValidationError(
                "Access token is missing the required 'issued_at' claim. "
                "Tokens must be minted with an issued_at timestamp so "
                "replay and staleness checks can run."
            )

        exp = datetime.fromisoformat(claims["exp"])
        if exp < datetime.now(timezone.utc):
            raise TokenValidationError("Access token has expired.")

        return TokenPayload(
            sub=claims["sub"],
            exp=exp,
            issued_at=datetime.fromisoformat(claims["issued_at"]),
        )
