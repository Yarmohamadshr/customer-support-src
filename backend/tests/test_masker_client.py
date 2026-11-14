"""The pipeline's Masker client: fail closed, one retry, and 'only labels changed' (N-8)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from guards import masker_client
from guards.masker_client import MaskerError, ask_masker, only_labels_changed

URL = "http://masker.test/"
TURN = "turn_ab12"
RPC_ID = f"{TURN}-mask"
OWN = "alice.jones@example.com"


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(masker_client, "RETRY_PAUSE_S", 0)


def ok(masked, email=0, phone=0, card=0, rpc_id=RPC_ID):
    return {"jsonrpc": "2.0", "id": rpc_id, "result": {"kind": "message", "role": "agent", "messageId": "m",
            "parts": [{"kind": "data", "data": {"masked_text": masked,
                                                "changes": {"email": email, "phone": phone, "card": card}}}]}}


def call(text, *responses):
    """Each response: a dict (JSON reply), an int (HTTP status) or an exception."""
    seen = []
    queue = list(responses)

    def handler(request):
        seen.append(json.loads(request.content))
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, int):
            return httpx.Response(r)
        return httpx.Response(200, json=r)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await ask_masker(text, OWN, TURN, client=c, url=URL)

    return asyncio.run(go()), seen


def test_sends_one_data_part_and_reads_the_result():
    out, seen = call("Bob: bob@x.co", ok("Bob: [EMAIL]", email=1))
    assert out.result.masked_text == "Bob: [EMAIL]" and out.attempts == 1
    assert out.detail() == "masked 1 email address"
    part = seen[0]["params"]["message"]["parts"][0]
    assert part == {"kind": "data", "data": {"text": "Bob: bob@x.co", "keep_email": OWN}}
    assert seen[0]["id"] == RPC_ID


def test_retry_once_then_succeed():
    out, seen = call("hi", httpx.ConnectError("refused"), ok("hi"))
    assert out.attempts == 2 and len(seen) == 2
    assert out.detail() == "nothing to mask (after 1 retry)"


@pytest.mark.parametrize("responses, says", [
    ((httpx.ConnectError("x"), httpx.ConnectError("x")), "unavailable after 2 attempts"),
    ((503, 503), "unavailable after 2 attempts"),
    (({"jsonrpc": "2.0", "id": RPC_ID, "result": {"kind": "message", "role": "agent", "messageId": "m",
       "parts": [{"kind": "text", "text": "Bob: bob@x.co"}]}},), "could not be read"),   # echoed text
    ((ok("Bob: [EMAIL]", email=1, rpc_id="other"),), "different request"),
    (({"jsonrpc": "2.0", "id": RPC_ID, "error": {"code": -32602, "message": "bad"}},), "rejected"),
    ((ok("bob: [EMAIL]", email=1),), "changed text outside"),                          # lower-cased
])
def test_every_failure_is_an_error(responses, says):
    with pytest.raises(MaskerError, match=says):
        call("Bob: bob@x.co", *responses)


@pytest.mark.parametrize("before, after, expected", [
    ("Bob: bob@x.co.", "Bob: [EMAIL].", True),
    ("a@b.co 555-0100", "[EMAIL] [PHONE]", True),
    ("same text", "same text", True),
    ("Bob: bob@x.co.", "bob: [EMAIL].", False),       # case changed
    ("Order  3", "Order 3", False),                   # spacing changed
    ("x", "[EMAIL]x", False),                         # label replaced nothing
    ("Bob: bob@x.co.", "Bob: [EMAIL]. Extra", False),
])
def test_only_labels_changed(before, after, expected):
    assert only_labels_changed(before, after) is expected
