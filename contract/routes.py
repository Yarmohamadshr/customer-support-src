"""Request and response bodies of the API service's routes (docs/api-contract.md §4)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# POST /api/access  (site access key; sets the cs_site cookie)
class AccessRequest(_Body):
    key: str = Field(min_length=1, max_length=200)


# POST /api/login  (sets the cs_session cookie)
class LoginRequest(_Body):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class LoginResponse(_Body):
    user_id: str  # the customer id (email in the seed data)
    full_name: str
    is_premium: bool


# POST /api/chat  -> 200 application/x-ndjson (contract.events), or an ErrorBody before streaming
class ChatRequest(_Body):
    # The customer is identified by the session cookie, never by the body.
    # Length is checked by the route (413), not here, so an over-long message gets 413, not 422.
    message: str


class OkResponse(_Body):
    ok: Literal[True] = True


ErrorCode = Literal[
    "bad_request",  # 400
    "no_site_key",  # 401
    "not_logged_in",  # 401
    "bad_credentials",  # 401
    "too_long",  # 413
    "rate_limited",  # 429
    "spend_cap",  # 429
]


class ErrorBody(_Body):
    """Body of every non-2xx JSON response, sent before any streaming starts."""

    error: str  # human-readable
    code: ErrorCode
    retry_after_s: int | None = None  # 429 only; also sent as the Retry-After header


# GET /health  -> 200 when every dependency is "ok", else 503 with the same shape.
class Health(_Body):
    status: Literal["ok", "degraded"]
    agent_model: str
    guard_model: str
    db: str
    toolbox: str
    judge: str
    masker: str
    mem0: str
    phoenix: str  # each value is "ok" or a free error string, never an enum
