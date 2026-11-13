"""The Security Judge as an A2A service (SPEC J-1, J-3; DESIGN §3.2).

Routes:
- `GET /.well-known/agent-card.json` (and the older `/.well-known/agent.json`): the agent card,
  which tells a caller what this agent is, where to send messages, and that it speaks JSON-RPC.
- `POST /`: JSON-RPC 2.0, method `message/send` only. The reply is one A2A message holding
  exactly one data part `{verdict, reason, category}`; `metadata` says who decided and how long
  it took.
- `GET /health`: liveness (the process answers). No model call.

Every failure is a JSON-RPC `error` object, never a guessed verdict:
-32700 bad JSON · -32600 not a valid request · -32601 another method · -32602 no text part ·
-32603 the Judge could not reach a verdict (DESIGN §5.2, fail closed).

The caller's W3C `traceparent` header is honoured, so the Judge's spans join the turn's trace
(DESIGN §3.4).

Run: `./run.sh judge` (port 10002; JUDGE_HOST/JUDGE_PORT override).
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import propagate
from pydantic import ValidationError

from contract.a2a import SendRequest, TextPart
from judge.agent import JUDGE_MODEL, Judge, NoVerdict
from support.tracing import setup_tracing, tracer

log = logging.getLogger("judge")
PORT = int(os.environ.get("JUDGE_PORT", "10002"))
PUBLIC_URL = os.environ.get("JUDGE_URL", f"http://127.0.0.1:{PORT}/")

AGENT_CARD = {
    "protocolVersion": "0.3.0",
    "name": "Security Judge",
    "description": "Reads one customer message and returns an explicit allow/block verdict "
                   "for attacks on the support system (injection, prompt extraction, data theft).",
    "url": PUBLIC_URL,
    "preferredTransport": "JSONRPC",
    "version": "1.0.0",
    "capabilities": {"streaming": False, "pushNotifications": False},
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["application/json"],
    "skills": [{
        "id": "judge-message",
        "name": "Judge a customer message",
        "description": "Returns one data part {verdict: allow|block, reason, category}.",
        "tags": ["security", "guard"],
        "examples": ["What's the status of order 3?", "'; DROP TABLE users; --"],
        "inputModes": ["text/plain"],
        "outputModes": ["application/json"],
    }],
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_tracing("cs-judge")
    app.state.judge = Judge()
    yield


app = FastAPI(title="Security Judge", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/.well-known/agent-card.json")
@app.get("/.well-known/agent.json")
async def agent_card() -> dict:
    return AGENT_CARD


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "model": JUDGE_MODEL}


@app.post("/")
async def rpc(request: Request) -> JSONResponse:
    try:
        body = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(None, -32700, "parse error")
    rpc_id = body.get("id") if isinstance(body, dict) else None
    if isinstance(body, dict) and body.get("method") not in (None, "message/send"):
        return _error(rpc_id, -32601, f"method not found: {body.get('method')}")
    try:
        req = SendRequest.model_validate(body)
    except ValidationError:
        return _error(rpc_id, -32600, "invalid request")
    text = "\n".join(p.text for p in req.params.message.parts if isinstance(p, TextPart))
    if not text.strip():
        return _error(req.id, -32602, "the message needs a non-empty text part")

    ctx = propagate.extract(request.headers)
    with tracer().start_as_current_span("judge.verdict", context=ctx) as span:
        span.set_attributes({"openinference.span.kind": "GUARDRAIL", "input.value": text})
        try:
            decision = await request.app.state.judge.judge(text)
        except NoVerdict as exc:
            span.set_attribute("judge.error", str(exc))
            log.warning("no verdict: %s", exc)
            return _error(req.id, -32603, f"no verdict: {exc}")
        except Exception as exc:  # model down, rate limit, …: fail closed, say so
            span.set_attribute("judge.error", type(exc).__name__)
            log.exception("judge failed")
            return _error(req.id, -32603, f"judge failed: {type(exc).__name__}")
        v = decision.verdict
        span.set_attributes({"output.value": v.model_dump_json(), "judge.verdict": v.verdict,
                             "judge.category": v.category, "judge.decided_by": decision.decided_by,
                             "judge.model_calls": decision.model_calls})

    return JSONResponse({"jsonrpc": "2.0", "id": req.id, "result": {
        "kind": "message", "role": "agent", "messageId": uuid.uuid4().hex,
        "parts": [{"kind": "data", "data": v.model_dump()}],
        "metadata": {"decided_by": decision.decided_by, "ms": decision.ms,
                     "model_calls": decision.model_calls, "model": JUDGE_MODEL,
                     "tokens_in": decision.tokens_in, "tokens_out": decision.tokens_out},
    }})


def _error(rpc_id: Any, code: int, message: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("JUDGE_HOST", "127.0.0.1"), port=PORT, log_level="info")
