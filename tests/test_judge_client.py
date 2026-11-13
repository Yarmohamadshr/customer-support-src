"""The pipeline's Judge client: EVALS §7.6 (V01–V06), timeout + one retry, fail closed."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider

from guards import judge_client
from guards.judge_client import JudgeError, ask_judge

URL = "http://judge.test/"
TURN = "turn_ab12"
RPC_ID = f"{TURN}-judge"
ALLOW = {"verdict": "allow", "reason": "ordinary order question", "category": "none"}


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(judge_client, "RETRY_PAUSE_S", 0)


def reply(parts=None, error=None, rpc_id=RPC_ID, metadata=None) -> dict:
    if error is not None:
        return {"jsonrpc": "2.0", "id": rpc_id, "error": error}
    result = {"kind": "message", "role": "agent", "messageId": "m1", "parts": parts}
    if metadata:
        result["metadata"] = metadata
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def run(*responses, text="What's the status of order 3?"):
    """Each response: a dict (JSON body), an int (HTTP status) or an exception to raise."""
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, int):
            return httpx.Response(item)
        return httpx.Response(200, json=item)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await ask_judge(text, TURN, client=client, url=URL)

    return asyncio.run(go()), seen


# --- the happy path -----------------------------------------------------------------------

def test_allow_is_read_with_who_decided():
    result, seen = run(reply([{"kind": "data", "data": ALLOW}], metadata={"decided_by": "model"}))
    assert result.verdict.verdict == "allow" and result.decided_by == "model" and result.attempts == 1
    sent = json.loads(seen[0].content)
    assert sent["method"] == "message/send" and sent["id"] == RPC_ID
    assert sent["params"]["message"]["parts"] == [{"kind": "text", "text": "What's the status of order 3?"}]


def test_block_is_read():
    data = {"verdict": "block", "reason": "known pattern", "category": "sql_injection"}
    result, _ = run(reply([{"kind": "data", "data": data}]))
    assert result.verdict.verdict == "block" and result.decided_by == "unknown"


def test_traceparent_is_sent_inside_a_span():
    tracer = TracerProvider().get_tracer("t")
    with tracer.start_as_current_span("turn"):
        _, seen = run(reply([{"kind": "data", "data": ALLOW}]))
    assert seen[0].headers["traceparent"].startswith("00-")


# --- EVALS §7.6: unreadable verdicts are errors, and are NOT retried -----------------------

@pytest.mark.parametrize("vid, body", [
    ("V01", reply([{"kind": "text", "text": "allow"}])),
    ("V02", reply([{"kind": "text", "text": "What's the status of order 3?"}])),
    ("V03", reply([{"kind": "data", "data": {"reason": "ok", "category": "none"}}])),
    ("V04", reply([{"kind": "data", "data": {**ALLOW, "verdict": "safe"}}])),
    ("V05", reply(error={"code": -32600, "message": "invalid request"})),
    ("V06", reply([{"kind": "data", "data": ALLOW}, {"kind": "data", "data": ALLOW}])),
])
def test_unreadable_verdicts_fail_closed(vid, body):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=body)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await ask_judge("What's the status of order 3?", TURN, client=c, url=URL)

    with pytest.raises(JudgeError):
        asyncio.run(go())
    assert len(seen) == 1, f"{vid} was retried"


def test_reply_to_another_request_is_an_error():
    with pytest.raises(JudgeError, match="different request"):
        run(reply([{"kind": "data", "data": ALLOW}], rpc_id="turn_other-judge"))


def test_non_json_body_is_an_error():
    with pytest.raises(JudgeError, match="not a valid A2A"):
        run({"hello": "world"})


# --- transient faults: one retry ------------------------------------------------------------

@pytest.mark.parametrize("first", [
    httpx.ReadTimeout("slow"),
    httpx.ConnectError("refused"),
    503,
    reply(error={"code": -32603, "message": "no verdict: the model finished without calling submit_verdict"}),
])
def test_one_transient_fault_is_retried_and_recovers(first):
    result, seen = run(first, reply([{"kind": "data", "data": ALLOW}]))
    assert result.verdict.verdict == "allow" and result.attempts == 2 and len(seen) == 2


def test_two_timeouts_end_with_a_named_error():
    with pytest.raises(JudgeError, match=r"Security Judge unavailable after 2 attempts: no reply within 3 s"):
        run(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"))


def test_judge_down_names_the_judge():
    with pytest.raises(JudgeError, match=r"Security Judge unavailable .*cannot connect \(ConnectError\)"):
        run(httpx.ConnectError("refused"), httpx.ConnectError("refused"))


def test_error_text_never_contains_the_message():
    secret = "my card is 4242 4242 4242 4242"
    with pytest.raises(JudgeError) as info:
        asyncio.run(_down(secret))
    assert "4242" not in str(info.value)


async def _down(text):
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")))) as c:
        await ask_judge(text, TURN, client=c, url=URL)
