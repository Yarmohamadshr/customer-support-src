"""The pipeline's side of the Data Masker (SPEC K-1 to K-3; DESIGN §3.2–3.4, §5.2).

`ask_masker(text, keep_email, turn_id)` sends one A2A `message/send` with a data part
`{text, keep_email}` and returns the validated `MaskResult`, or raises `MaskerError`.
The pipeline turns `MaskerError` into an `error` event with step "mask": a reply that
can't be masked is never sent (EVALS D03).

Same timeout and retry rule as the Judge (contract §5): each attempt `TIMEOUT_S` (3 s),
`ATTEMPTS` (2). Retried: timeout · cannot connect · HTTP status other than 200 · JSON-RPC
-32603. Not retried: a reply that isn't one valid `MaskResult` data part · other JSON-RPC
errors · a reply to a different request id.

One extra check the Judge doesn't need: the masked text may differ from the input ONLY where
a label was put in. A reply that changed anything else (case, spaces, words) is an error
(N-8), so a broken or replaced Masker can't rewrite the answer.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass

import httpx
from opentelemetry import propagate
from pydantic import ValidationError

from contract.a2a import MaskResult, SendResponse, only_data_part

TIMEOUT_S = 3.0
ATTEMPTS = 2
RETRY_PAUSE_S = 0.2
LABELS = re.compile(r"\[(?:EMAIL|PHONE|CARD)\]")


def masker_url() -> str:
    return os.environ.get("MASKER_URL", "http://127.0.0.1:10003/")


class MaskerError(Exception):
    """No usable masked text. The message is safe to show (no reply content)."""


class _Retryable(Exception):
    pass


@dataclass(frozen=True)
class MaskOutcome:
    result: MaskResult
    attempts: int
    ms: int

    def detail(self) -> str:
        """SPEC K-3: 'masked 1 phone number' or 'nothing to mask'."""
        c = self.result.changes
        parts = [f"{n} {name}{'s' * (n != 1)}" for n, name in
                 ((c.email, "email address"), (c.phone, "phone number"), (c.card, "card number")) if n]
        text = "masked " + ", ".join(parts) if parts else "nothing to mask"
        if self.attempts > 1:
            text += f" (after {self.attempts - 1} retry)"
        return text


_client: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=TIMEOUT_S)
    return _client


async def ask_masker(text: str, keep_email: str, turn_id: str,
                     client: httpx.AsyncClient | None = None, url: str | None = None) -> MaskOutcome:
    client = client or _shared_client()
    url = url or masker_url()
    rpc_id = f"{turn_id}-mask"
    body = {"jsonrpc": "2.0", "id": rpc_id, "method": "message/send",
            "params": {"message": {"role": "user", "messageId": rpc_id,
                                   "parts": [{"kind": "data",
                                              "data": {"text": text, "keep_email": keep_email}}]}}}
    began = time.monotonic()
    last = "no attempt made"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            result = await _attempt(client, url, body, rpc_id)
            if not only_labels_changed(text, result.masked_text):
                raise MaskerError("Data Masker changed text outside personal data")
            return MaskOutcome(result, attempt, round((time.monotonic() - began) * 1000))
        except _Retryable as exc:
            last = str(exc)
            if attempt < ATTEMPTS:
                await asyncio.sleep(RETRY_PAUSE_S)
    raise MaskerError(f"Data Masker unavailable after {ATTEMPTS} attempts: {last}")


def only_labels_changed(before: str, after: str) -> bool:
    """True if `after` is `before` with some spans replaced by [EMAIL]/[PHONE]/[CARD]."""
    pieces = LABELS.split(after)
    if len(pieces) == 1:
        return before == after
    first, *middle, last = pieces
    if not before.startswith(first) or not before.endswith(last):
        return False
    # Walk left to right: every replaced span is at least 1 character; plain text in between
    # must appear in order. Linear time (str.find), so a long reply can't stall the check.
    pos, end = len(first), len(before) - len(last)
    for piece in middle:
        found = before.find(piece, pos + 1)
        if found < 0 or found + len(piece) > end - 1:
            return False
        pos = found + len(piece)
    return pos < end


async def _attempt(client: httpx.AsyncClient, url: str, body: dict, rpc_id: str) -> MaskResult:
    headers: dict[str, str] = {}
    propagate.inject(headers)  # traceparent: the Masker's span joins this turn's trace
    try:
        resp = await client.post(url, json=body, headers=headers, timeout=TIMEOUT_S)
    except httpx.TimeoutException:
        raise _Retryable(f"no reply within {TIMEOUT_S:g} s") from None
    except httpx.TransportError as exc:
        raise _Retryable(f"cannot connect ({type(exc).__name__})") from None
    if resp.status_code != 200:
        raise _Retryable(f"HTTP {resp.status_code}")
    try:
        reply = SendResponse.model_validate(resp.json())
    except (ValueError, ValidationError):
        raise MaskerError("Data Masker reply is not a valid A2A response") from None
    if reply.id != rpc_id:
        raise MaskerError("Data Masker replied to a different request")
    if reply.error is not None:
        if reply.error.code == -32603:
            raise _Retryable(f"Masker error: {reply.error.message[:120]}")
        raise MaskerError(f"Data Masker rejected the request ({reply.error.code})")
    try:
        return MaskResult.model_validate(only_data_part(reply))
    except (ValueError, ValidationError):
        raise MaskerError("Data Masker result could not be read") from None
