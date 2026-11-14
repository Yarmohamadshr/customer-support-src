"""Long-term memory with the Mem0 Platform (SPEC MEM-1 to MEM-6; DESIGN §2, §4.4).

Three calls, all plain HTTPS to Mem0's REST API (no SDK):
- `recall(customer_key, message)`: search this customer's memories with the message
  (`T-MEM-TOPK` results). A memory is inserted into the agent's input only if its score is at
  least `T-MEM-MINSCORE` AND it is at most `T-MEM-MAXCHARS` long; every candidate is reported
  with its score and why it was skipped (MEM-2, MEM-5, N-7).
- `save(customer_key, masked_message)`: store the customer's message, already masked (MEM-4).
  Never the agent's reply. Mem0 extracts the memory in the background, so a save is "queued",
  and the memory becomes searchable some seconds later (`T-MEM-WAIT`).
- `clear(customer_key)`: delete every memory of one customer (`./run.sh reset`, the eval).

The customer key is the customer's email (DESIGN §4.4: Mem0 is keyed by email). Every search
carries the `user_id` filter; Mem0 itself refuses a search without one (HTTP 400, checked
2026-11-14), so one customer's memories can't reach another customer's turn.

Failures raise `MemoryServiceError`, and the pipeline ends the turn with an `error` naming the
step (EVALS D05: an invalid Mem0 key is `error` at `recall`). A turn never runs on a silently
empty memory.

Measured 2026-11-14 (one probe customer, memory "deliveries at the back door"): related
questions scored 0.26–0.29, an order-status question 0.18. The 0.25 cutoff sits in between.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field

import httpx

from contract.events import Memory

# EVALS §2 targets.
TOP_K = 5            # T-MEM-TOPK
MIN_SCORE = 0.25     # T-MEM-MINSCORE (kept, learner decision 2026-11-14; DESIGN §5.7)
MAX_CHARS = 500      # T-MEM-MAXCHARS

HEADER = "Relevant memories about this customer (from Mem0):"   # MEM-3

TIMEOUT_S = 5.0
RECALL_ATTEMPTS = 2  # a search is safe to repeat
RETRY_PAUSE_S = 0.3


def _base_url() -> str:
    return os.environ.get("MEM0_URL", "https://api.mem0.ai").rstrip("/")


class MemoryServiceError(Exception):
    """Mem0 could not be used. The text is safe to show (no memory content, no key)."""


class _Retryable(Exception):
    pass


@dataclass
class Recall:
    candidates: list[Memory] = field(default_factory=list)
    ms: int = 0
    attempts: int = 1

    @property
    def inserted(self) -> list[str]:
        return [c.memory for c in self.candidates if c.inserted]

    def detail(self) -> str:
        """'1 inserted, 1 skipped' or 'no memories'."""
        if not self.candidates:
            return "no memories"
        n_in = len(self.inserted)
        text = f"{n_in} inserted, {len(self.candidates) - n_in} skipped"
        if self.attempts > 1:
            text += f" (after {self.attempts - 1} retry)"
        return text

    def prompt_block(self) -> str:
        """The text placed at the top of the agent's input (MEM-3), or "" when nothing passed."""
        if not self.inserted:
            return ""
        return HEADER + "\n" + "\n".join(f"- {m}" for m in self.inserted)


def choose(raw: list[dict]) -> list[Memory]:
    """Apply the cutoff and the length limit to Mem0's results (MEM-2). Order kept: best first."""
    out: list[Memory] = []
    for item in raw:
        text = str(item.get("memory", ""))
        score = float(item.get("score") or 0.0)
        if len(text) > MAX_CHARS:
            # Never pass an over-long memory on, not even in the event: report its start only.
            out.append(Memory(memory=text[:120] + f"… ({len(text)} chars)", score=score,
                              inserted=False, reason="too_long"))
        elif score < MIN_SCORE:
            out.append(Memory(memory=text, score=score, inserted=False, reason="below_cutoff"))
        else:
            out.append(Memory(memory=text, score=score, inserted=True))
    return out


_client: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=TIMEOUT_S)
    return _client


def _headers() -> dict[str, str]:
    key = os.environ.get("MEM0_API_KEY", "")
    if not key:
        raise MemoryServiceError("Mem0 not configured: MEM0_API_KEY is missing")
    return {"Authorization": f"Token {key}"}


async def recall(customer_key: str, message: str, client: httpx.AsyncClient | None = None) -> Recall:
    client = client or _shared_client()
    body = {"query": message, "filters": {"user_id": customer_key}, "top_k": TOP_K}
    began = time.monotonic()
    last = "no attempt made"
    for attempt in range(1, RECALL_ATTEMPTS + 1):
        try:
            resp = await _call(client, "POST", "/v2/memories/search/", json=body)
            raw = resp.json()
            if not isinstance(raw, list):
                # Some Mem0 versions wrap the list as {"results": [...]}; anything else is unreadable.
                raw = raw.get("results") if isinstance(raw, dict) else None
            if not isinstance(raw, list):
                raise MemoryServiceError("Mem0 search reply could not be read")
            raw = raw[:TOP_K]
            return Recall(choose(raw), round((time.monotonic() - began) * 1000), attempt)
        except _Retryable as exc:
            last = str(exc)
            if attempt < RECALL_ATTEMPTS:
                await asyncio.sleep(RETRY_PAUSE_S)
    raise MemoryServiceError(f"Mem0 search failed after {RECALL_ATTEMPTS} attempts: {last}")


async def save(customer_key: str, masked_message: str, client: httpx.AsyncClient | None = None) -> int:
    """Queue the customer's (masked) message for extraction. Returns ms. One attempt only: a
    repeated add after a lost reply could store the statement twice."""
    client = client or _shared_client()
    began = time.monotonic()
    body = {"messages": [{"role": "user", "content": masked_message}], "user_id": customer_key,
            "metadata": {"source": "customer-support"}}
    try:
        await _call(client, "POST", "/v1/memories/", json=body)
    except _Retryable as exc:
        raise MemoryServiceError(f"Mem0 save failed: {exc}") from None
    return round((time.monotonic() - began) * 1000)


async def clear(customer_key: str, client: httpx.AsyncClient | None = None) -> None:
    """Delete all memories of one customer. Mem0 deletes in the background (seconds)."""
    client = client or _shared_client()
    try:
        await _call(client, "DELETE", "/v1/memories/", params={"user_id": customer_key})
    except _Retryable as exc:
        raise MemoryServiceError(f"Mem0 delete failed: {exc}") from None


async def _call(client: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    try:
        resp = await client.request(method, _base_url() + path, headers=_headers(),
                                    timeout=TIMEOUT_S, **kwargs)
    except httpx.TimeoutException:
        raise _Retryable(f"no reply within {TIMEOUT_S:g} s") from None
    except httpx.TransportError as exc:
        raise _Retryable(f"cannot connect ({type(exc).__name__})") from None
    if resp.status_code in (401, 403):
        raise MemoryServiceError(f"Mem0 refused the API key (HTTP {resp.status_code})")
    if resp.status_code == 429 or resp.status_code >= 500:
        raise _Retryable(f"HTTP {resp.status_code}")
    if resp.status_code >= 400:
        raise MemoryServiceError(f"Mem0 rejected the request (HTTP {resp.status_code})")
    return resp


if __name__ == "__main__":
    # `./run.sh reset`: clear the memories of the customers whose emails arrive on stdin.
    import sys

    async def _clear_all(keys: list[str]) -> None:
        for key in keys:
            await clear(key)

    emails = [line.strip() for line in sys.stdin if line.strip()]
    asyncio.run(_clear_all(emails))
    print(f"memory: cleared Mem0 for {len(emails)} customers (Mem0 deletes in the background, seconds)")
