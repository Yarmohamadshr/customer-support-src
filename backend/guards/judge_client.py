"""The pipeline's side of the Security Judge (SPEC J-4, P-4; DESIGN §3.2–3.4, §5.2).

`ask_judge(text, turn_id)` sends one A2A `message/send` and returns a validated verdict, or
raises `JudgeError`. The pipeline turns `JudgeError` into an `error` event with step "judge":
the message never passes when the Judge can't be heard.

Timeout and retry (J-4): each attempt has `TIMEOUT_S` (3 s); there are `ATTEMPTS` (2) attempts.
Retried, because the next attempt may succeed:
  timeout · connection refused/reset · HTTP status other than 200 · JSON-RPC -32603
  (the Judge's own "no verdict" / model failure).
Not retried, because the same request would fail the same way:
  a reply that isn't one valid data part (EVALS §7.6, V01–V06) · other JSON-RPC errors
  (our request was wrong) · a reply to a different request id.

The W3C `traceparent` header is sent, so the Judge's spans join this turn's trace (§3.4).
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass

import httpx
from opentelemetry import propagate
from pydantic import ValidationError

from contract.a2a import JudgeVerdict, SendResponse, only_data_part

TIMEOUT_S = 3.0
ATTEMPTS = 2
RETRY_PAUSE_S = 0.2


def judge_url() -> str:
    return os.environ.get("JUDGE_URL", "http://127.0.0.1:10002/")


class JudgeError(Exception):
    """No usable verdict. The text is safe to show in an `error` event (no message content)."""


class _Retryable(Exception):
    pass


@dataclass(frozen=True)
class JudgeResult:
    verdict: JudgeVerdict
    decided_by: str  # "pattern" | "model" (from the reply's metadata; "unknown" if absent)
    attempts: int
    ms: int  # total, including a retry
    tokens_in: int = 0  # the Judge model's usage, from the reply's metadata (0 on a pattern block)
    tokens_out: int = 0


_client: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    """One connection pool per process: no new TCP/TLS handshake per message."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=TIMEOUT_S)
    return _client


async def ask_judge(text: str, turn_id: str, client: httpx.AsyncClient | None = None,
                    url: str | None = None) -> JudgeResult:
    client = client or _shared_client()
    url = url or judge_url()
    rpc_id = f"{turn_id}-judge"
    body = {"jsonrpc": "2.0", "id": rpc_id, "method": "message/send",
            "params": {"message": {"role": "user", "messageId": rpc_id,
                                   "parts": [{"kind": "text", "text": text}]}}}
    began = time.monotonic()
    last = "no attempt made"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            verdict, meta = await _attempt(client, url, body, rpc_id)
            return JudgeResult(verdict, str(meta.get("decided_by", "unknown")), attempt,
                               round((time.monotonic() - began) * 1000),
                               _int(meta.get("tokens_in")), _int(meta.get("tokens_out")))
        except _Retryable as exc:
            last = str(exc)
            if attempt < ATTEMPTS:
                await asyncio.sleep(RETRY_PAUSE_S)
    raise JudgeError(f"Security Judge unavailable after {ATTEMPTS} attempts: {last}")


async def _attempt(client: httpx.AsyncClient, url: str, body: dict, rpc_id: str) -> tuple[JudgeVerdict, dict]:
    headers: dict[str, str] = {}
    propagate.inject(headers)  # traceparent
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
        raise JudgeError("Security Judge reply is not a valid A2A response") from None
    if reply.id != rpc_id:
        raise JudgeError("Security Judge replied to a different request")
    if reply.error is not None:
        if reply.error.code == -32603:
            raise _Retryable(f"Judge error: {reply.error.message[:120]}")
        raise JudgeError(f"Security Judge rejected the request ({reply.error.code})")
    try:
        data = only_data_part(reply)
        verdict = JudgeVerdict.model_validate(data)
    except (ValueError, ValidationError):
        raise JudgeError("Security Judge verdict could not be read") from None
    metadata = getattr(reply.result, "metadata", None)
    return verdict, metadata if isinstance(metadata, dict) else {}


def _int(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0
