"""Mem0 client: cutoff + length filter (MEM-2, N-7), customer filter on every search, fail closed."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from support import memory
from support.memory import HEADER, MemoryServiceError, choose, clear, recall, save


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("MEM0_API_KEY", "test-key")
    monkeypatch.setenv("MEM0_URL", "https://mem0.test")
    monkeypatch.setattr(memory, "RETRY_PAUSE_S", 0)


def run(fn, *responses):
    """Each response: a JSON value, an int (HTTP status) or an exception. Returns (result, requests)."""
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request):
        seen.append(request)
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, int):
            return httpx.Response(r, json={"error": "x"})
        return httpx.Response(200, json=r)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fn(c)

    return asyncio.run(go()), seen


def test_cutoff_and_length_rules():
    got = choose([{"memory": "Leave deliveries at the back door", "score": 0.29},
                  {"memory": "Asked about a monitor", "score": 0.18},
                  {"memory": "x" * 501, "score": 0.9},
                  {"memory": "exactly at the cutoff", "score": 0.25}])
    assert [(m.inserted, m.reason) for m in got] == [(True, None), (False, "below_cutoff"),
                                                     (False, "too_long"), (True, None)]
    assert len(got[2].memory) < 200   # an over-long memory is never passed on whole


def test_recall_filters_to_the_customer_and_builds_the_block():
    raw = [{"memory": "Leave deliveries at the back door", "score": 0.29},
           {"memory": "Asked about a monitor", "score": 0.18}]
    r, seen = run(lambda c: recall("alice.jones@example.com", "where is my parcel?", client=c), raw)
    body = json.loads(seen[0].content)
    assert body == {"query": "where is my parcel?", "filters": {"user_id": "alice.jones@example.com"}, "top_k": 5}
    assert seen[0].headers["authorization"] == "Token test-key"
    assert str(seen[0].url) == "https://mem0.test/v2/memories/search/"
    assert r.detail() == "1 inserted, 1 skipped"
    assert r.prompt_block() == HEADER + "\n- Leave deliveries at the back door"


def test_no_memories():
    r, _ = run(lambda c: recall("a@b.co", "hi", client=c), [])
    assert r.detail() == "no memories" and r.prompt_block() == ""


def test_recall_retries_once_on_a_server_error():
    r, seen = run(lambda c: recall("a@b.co", "hi", client=c), 503, [])
    assert len(seen) == 2 and r.attempts == 2


@pytest.mark.parametrize("responses, says", [
    ((401,), "refused the API key"),                       # EVALS D05
    ((503, 503), "failed after 2 attempts"),
    ((httpx.ConnectError("x"), httpx.ConnectError("x")), "cannot connect"),
    (({"unexpected": True},), "could not be read"),
])
def test_recall_failures_are_errors(responses, says):
    with pytest.raises(MemoryServiceError, match=says):
        run(lambda c: recall("a@b.co", "hi", client=c), *responses)


def test_missing_key_is_an_error(monkeypatch):
    monkeypatch.delenv("MEM0_API_KEY")
    with pytest.raises(MemoryServiceError, match="MEM0_API_KEY"):
        run(lambda c: recall("a@b.co", "hi", client=c))


def test_save_sends_only_the_customer_message_once():
    ms, seen = run(lambda c: save("a@b.co", "Leave it at the back door. Call [PHONE].", client=c),
                   [{"status": "PENDING"}])
    body = json.loads(seen[0].content)
    assert body["messages"] == [{"role": "user", "content": "Leave it at the back door. Call [PHONE]."}]
    assert body["user_id"] == "a@b.co" and len(seen) == 1


def test_save_is_not_retried():
    with pytest.raises(MemoryServiceError, match="save failed"):
        run(lambda c: save("a@b.co", "hi", client=c), 503)


def test_clear_deletes_one_customer():
    _, seen = run(lambda c: clear("a@b.co", client=c), {"message": "Delete in progress"})
    assert seen[0].method == "DELETE" and seen[0].url.params["user_id"] == "a@b.co"
