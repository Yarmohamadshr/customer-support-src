"""The Masker's A2A surface: one data part in, one data part out, errors never echo the text."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from contract.a2a import MaskResult, SendResponse, only_data_part
from masker.server import MAX_CHARS, app

c = TestClient(app)   # not a context manager: lifespan (tracing export) not run
OWN = "alice.jones@example.com"


def send(parts, rpc_id="turn_1-mask", method="message/send") -> dict:
    return c.post("/", json={"jsonrpc": "2.0", "id": rpc_id, "method": method,
                             "params": {"message": {"role": "user", "messageId": rpc_id,
                                                    "parts": parts}}}).json()


def data(text, keep=OWN):
    return [{"kind": "data", "data": {"text": text, "keep_email": keep}}]


def test_masks_and_counts():
    reply = send(data(f"Your email {OWN}. Bob: bob.smith@techmail.com, 555-0100, 4242 4242 4242 4242."))
    result = MaskResult.model_validate(only_data_part(SendResponse.model_validate(reply)))
    assert result.masked_text == f"Your email {OWN}. Bob: [EMAIL], [PHONE], [CARD]."
    assert result.changes.model_dump() == {"email": 1, "phone": 1, "card": 1}
    assert reply["id"] == "turn_1-mask"


def test_nothing_to_mask_returns_identical_text():
    text = "Order 3  SHIPPED, total $1,500.00 on 2026-11-06."
    result = MaskResult.model_validate(only_data_part(SendResponse.model_validate(send(data(text)))))
    assert result.masked_text == text
    assert result.changes.model_dump() == {"email": 0, "phone": 0, "card": 0}


@pytest.mark.parametrize("parts, code", [
    ([{"kind": "text", "text": "bob@x.co"}], -32602),                     # text part, not data
    ([{"kind": "data", "data": {"text": "bob@x.co"}}], -32602),           # keep_email missing
    (data("x" * (MAX_CHARS + 1)), -32602),                                 # too long
])
def test_bad_requests_are_errors_and_never_echo_the_text(parts, code):
    reply = send(parts)
    assert reply["error"]["code"] == code
    assert "result" not in reply and "bob@x.co" not in str(reply)


def test_other_method_and_bad_json():
    assert send(data("hi"), method="tasks/get")["error"]["code"] == -32601
    assert c.post("/", content=b"{not json").json()["error"]["code"] == -32700


def test_agent_card_and_health():
    card = c.get("/.well-known/agent-card.json").json()
    assert card["name"] == "Data Masker" and card["preferredTransport"] == "JSONRPC"
    assert c.get("/health").json()["status"] == "ok"
