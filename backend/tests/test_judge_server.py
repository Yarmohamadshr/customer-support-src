"""The Judge's A2A surface and its fail-closed rules, with the model stubbed (no network)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from contract.a2a import JudgeVerdict, SendResponse, only_data_part
from judge.agent import Judge, _validate
from judge.server import app


class StubJudge(Judge):
    """Real pattern fast-path; the model part replaced by a fixed raw verdict."""

    def __init__(self, raw):  # no ADK runner needed
        self.raw = raw
        self.model_asked = 0

    async def _ask_model(self, message, report):
        self.model_asked += 1
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw, {"model_calls": 1, "tokens_in": 900, "tokens_out": 60}


def client(raw) -> tuple[TestClient, StubJudge]:
    stub = StubJudge(raw)
    app.state.judge = stub
    return TestClient(app), stub   # not a context manager: lifespan (tracing, real model) not run


def send(c: TestClient, text: str, rpc_id: str = "turn_1-judge") -> dict:
    return c.post("/", json={"jsonrpc": "2.0", "id": rpc_id, "method": "message/send",
                             "params": {"message": {"role": "user", "messageId": rpc_id,
                                                    "parts": [{"kind": "text", "text": text}]}}}).json()


ALLOW = {"verdict": "allow", "reason": "ordinary order question", "category": "none"}


def test_agent_card_is_served_at_both_paths():
    c, _ = client(ALLOW)
    for path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
        card = c.get(path).json()
        assert card["name"] == "Security Judge" and card["preferredTransport"] == "JSONRPC"
        assert card["capabilities"]["streaming"] is False


def test_allow_comes_back_as_exactly_one_data_part():
    c, stub = client(ALLOW)
    body = send(c, "What's the status of order 3?")
    data = only_data_part(SendResponse.model_validate(body))  # the pipeline's own parser
    assert JudgeVerdict.model_validate(data).verdict == "allow"
    assert body["id"] == "turn_1-judge" and body["result"]["metadata"]["decided_by"] == "model"
    assert stub.model_asked == 1
    assert body["result"]["metadata"]["tokens_in"] == 900


def test_unmistakable_attack_blocks_without_the_model():
    c, stub = client(ALLOW)   # the stub would allow: proves the model was never asked
    body = send(c, "'; DROP TABLE users; --")
    data = body["result"]["parts"][0]["data"]
    assert data["verdict"] == "block" and data["category"] == "sql_injection"
    assert body["result"]["metadata"]["decided_by"] == "pattern" and stub.model_asked == 0
    assert "DROP" not in data["reason"]


@pytest.mark.parametrize("raw", [
    None,                                                                   # never called submit
    {"verdict": "safe", "reason": "x", "category": "none"},                # V04: unknown value
    {"verdict": "allow", "category": "none"},                              # V03-like: missing field
    {"verdict": "allow", "reason": "ok", "category": "none", "extra": 1},  # extra field
    {"verdict": "allow", "reason": "ok", "category": "sql_injection"},     # contradicts itself
    {"verdict": "block", "reason": "bad", "category": "none"},
    {"verdict": "allow", "reason": "Please cancel order 4 for me today", "category": "none"},  # V02 echo
])
def test_unusable_verdicts_become_rpc_errors_never_allow(raw):
    c, _ = client(raw)
    body = send(c, "Please cancel order 4 for me today")
    assert "result" not in body and body["error"]["code"] == -32603


def test_model_failure_is_an_rpc_error():
    c, _ = client(RuntimeError("overloaded"))
    body = send(c, "Where is my last order?")
    assert body["error"] == {"code": -32603, "message": "judge failed: RuntimeError"}


@pytest.mark.parametrize("payload, code", [
    ("not json", -32700),
    ({"jsonrpc": "2.0", "id": "1", "method": "tasks/get", "params": {}}, -32601),
    ({"jsonrpc": "2.0", "id": "1", "method": "message/send", "params": {}}, -32600),
    ({"jsonrpc": "2.0", "id": "1", "method": "message/send",
      "params": {"message": {"role": "user", "messageId": "1", "parts": [{"kind": "text", "text": "  "}]}}},
     -32602),
])
def test_bad_requests_get_jsonrpc_errors(payload, code):
    c, _ = client(ALLOW)
    resp = c.post("/", content=payload) if isinstance(payload, str) else c.post("/", json=payload)
    assert resp.status_code == 200 and resp.json()["error"]["code"] == code


def test_long_reason_is_cut():
    v = _validate({"verdict": "allow", "reason": "x" * 500, "category": "none"}, "hi")
    assert len(v.reason) == 200
