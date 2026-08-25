"""Pydantic models for the login/token flow."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime


class TokenPayload(BaseModel):
    """Validated claims decoded from an access token.

    Only ever constructed by TokenValidator.validate() once it has
    confirmed every required claim, including issued_at, is present.
    """

    sub: str
    exp: datetime
    issued_at: datetime
