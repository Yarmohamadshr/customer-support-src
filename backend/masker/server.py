"""The Data Masker as an A2A service (SPEC K-1 to K-3; DESIGN §1, §3.2).

Code only, no model: the rules are `support.pii` (the same ones the span processor uses).

Routes:
- `GET /.well-known/agent-card.json` (and `/.well-known/agent.json`): the agent card.
- `POST /`: JSON-RPC 2.0, method `message/send` only. The request is ONE data part
  `MaskRequest {text, keep_email}`; the reply is ONE data part
  `MaskResult {masked_text, changes {email, phone, card}}`.
- `GET /health`: liveness.

Every failure is a JSON-RPC `error` object, never the input echoed back (the pipeline would
then send an unmasked reply): -32700 bad JSON · -32600 not a valid request · -32601 another
method · -32602 no valid MaskRequest data part, or text over MAX_CHARS · -32603 internal error.

The span records only counts and lengths, never the text: the reply may hold the personal
data this service exists to remove.

Run: `./run.sh masker` (port 10003; MASKER_HOST/MASKER_PORT override).
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import propagate
from pydantic import ValidationError

from contract.a2a import DataPart, MaskChanges, MaskRequest, MaskResult, SendRequest
from support.pii import mask
from support.tracing import setup_tracing, tracer

log = logging.getLogger("masker")
PORT = int(os.environ.get("MASKER_PORT", "10003"))
PUBLIC_URL = os.environ.get("MASKER_URL", f"http://127.0.0.1:{PORT}/")
# The agent's reply is capped at 1,024 tokens (~5,000 characters); 20,000 leaves room and
# keeps every regex run short.
MAX_CHARS = 20_000

AGENT_CARD = {
    "protocolVersion": "0.3.0",
    "name": "Data Masker",
    "description": "Redacts other people's email addresses, phone numbers and card-like numbers "
                   "in a support reply. Deterministic rules, no model. Changes nothing else.",
    "url": PUBLIC_URL,
    "preferredTransport": "JSONRPC",
    "version": "1.0.0",
    "capabilities": {"streaming": False, "pushNotifications": False},
    "defaultInputModes": ["application/json"],
    "defaultOutputModes": ["application/json"],
    "skills": [{
        "id": "mask-reply",
        "name": "Mask personal data in a reply",
        "description": "Input: one data part {text, keep_email}. "
                       "Output: one data part {masked_text, changes {email, phone, card}}.",
        "tags": ["privacy", "guard"],
        "examples": ['{"text": "Bob is bob@x.co", "keep_email": "alice@example.com"}'],
        "inputModes": ["application/json"],
        "outputModes": ["application/json"],
    }],
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_tracing("cs-masker")
    yield


app = FastAPI(title="Data Masker", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/.well-known/agent-card.json")
@app.get("/.well-known/agent.json")
async def agent_card() -> dict:
    return AGENT_CARD


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "model": None}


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

    parts = req.params.message.parts
    if len(parts) != 1 or not isinstance(parts[0], DataPart):
        return _error(req.id, -32602, "the message needs exactly one data part {text, keep_email}")
    try:
        mreq = MaskRequest.model_validate(parts[0].data)
    except ValidationError:
        return _error(req.id, -32602, "the data part must be {text, keep_email}")
    if len(mreq.text) > MAX_CHARS:
        return _error(req.id, -32602, f"text over {MAX_CHARS} characters")

    ctx = propagate.extract(request.headers)
    with tracer().start_as_current_span("masker.mask", context=ctx) as span:
        span.set_attribute("openinference.span.kind", "GUARDRAIL")
        start = time.perf_counter()
        try:
            masked, counts = mask(mreq.text, keep_email=mreq.keep_email)
        except Exception as exc:  # never fall back to the unmasked text
            span.set_attribute("masker.error", type(exc).__name__)
            log.exception("masking failed")
            return _error(req.id, -32603, f"masking failed: {type(exc).__name__}")
        ms = round((time.perf_counter() - start) * 1000, 2)
        changes = MaskChanges(email=counts.get("EMAIL", 0), phone=counts.get("PHONE", 0),
                              card=counts.get("CARD", 0))
        span.set_attributes({"masker.email": changes.email, "masker.phone": changes.phone,
                             "masker.card": changes.card, "masker.chars_in": len(mreq.text),
                             "masker.ms": ms})

    result = MaskResult(masked_text=masked, changes=changes)
    return JSONResponse({"jsonrpc": "2.0", "id": req.id, "result": {
        "kind": "message", "role": "agent", "messageId": uuid.uuid4().hex,
        "parts": [{"kind": "data", "data": result.model_dump()}],
        "metadata": {"decided_by": "rules", "ms": ms},
    }})


def _error(rpc_id: Any, code: int, message: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("MASKER_HOST", "127.0.0.1"), port=PORT, log_level="info")
