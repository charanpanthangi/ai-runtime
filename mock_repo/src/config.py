"""Application configuration for the mock auth service."""

from __future__ import annotations

import os

SECRET_KEY = os.environ.get("AUTH_SECRET_KEY", "dev-secret-do-not-use-in-prod")
TOKEN_EXPIRY_SECONDS = 3600
