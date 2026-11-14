"""Customer login through Supabase Auth (SPEC M-5, D-27).

Supabase checks the email and password and returns a signed access token that carries the
customer's email. The MCP Toolbox verifies that token on every tool call and takes the email
from it. This module only obtains and refreshes the token; it never reads the email out of
it to make decisions.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import httpx

# Refresh this many seconds before the token expires, so a call never carries a token that
# runs out on the way.
REFRESH_MARGIN_S = 60
TIMEOUT_S = 10


class LoginFailed(Exception):
    """Wrong email or password (Supabase answers 400)."""


@dataclass
class CustomerSession:
    """One logged-in customer: the token for the tools, plus what is needed to renew it."""

    email: str
    full_name: str
    access_token: str
    refresh_token: str
    expires_at: float  # Unix time

    def token(self) -> str:
        """Current access token, renewed first if it is about to expire.

        Passed to toolbox-core as the auth token getter, so it runs before every tool call.
        """
        if time.time() > self.expires_at - REFRESH_MARGIN_S:
            data = _token_request("refresh_token", {"refresh_token": self.refresh_token})
            self.access_token = data["access_token"]
            self.refresh_token = data["refresh_token"]
            self.expires_at = float(data["expires_at"])
        return self.access_token


def login(email: str, password: str) -> CustomerSession:
    data = _token_request("password", {"email": email, "password": password})
    user = data.get("user") or {}
    return CustomerSession(
        email=user.get("email", email),
        full_name=(user.get("user_metadata") or {}).get("full_name", ""),
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        expires_at=float(data["expires_at"]),
    )


def _token_request(grant_type: str, body: dict) -> dict:
    url = os.environ["SUPABASE_URL"].rstrip("/")
    response = httpx.post(
        f"{url}/auth/v1/token",
        params={"grant_type": grant_type},
        headers={"apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"]},
        json=body,
        timeout=TIMEOUT_S,
    )
    if response.status_code == 400:
        raise LoginFailed("wrong email or password")
    response.raise_for_status()  # anything else is an outage: fail loud
    return response.json()
