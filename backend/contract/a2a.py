"""Payloads exchanged with the guard services over A2A `message/send` (docs/api-contract.md §5).

The pipeline validates every reply with these models. A text part where a data part is
expected, a missing field or an unknown value raises, and the pipeline turns that into an
`error` event (fail closed). It is never read as approval.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- JSON-RPC envelope (only the parts we use) ----

class TextPart(_Strict):
    kind: Literal["text"] = "text"
    text: str


class DataPart(_Strict):
    kind: Literal["data"] = "data"
    data: dict[str, Any]


class Message(BaseModel):
    # A2A messages may carry extra fields (contextId, metadata…); keep them, ignore them.
    model_config = ConfigDict(extra="allow")
    kind: Literal["message"] = "message"
    role: Literal["user", "agent"]
    messageId: str
    parts: list[TextPart | DataPart] = Field(min_length=1)


class SendParams(BaseModel):
    model_config = ConfigDict(extra="allow")
    message: Message


class SendRequest(_Strict):
    jsonrpc: Literal["2.0"] = "2.0"
    id: str
    method: Literal["message/send"] = "message/send"
    params: SendParams


class RpcError(BaseModel):
    model_config = ConfigDict(extra="allow")
    code: int
    message: str


class SendResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    jsonrpc: Literal["2.0"]
    id: str
    result: Message | None = None
    error: RpcError | None = None


# ---- Security Judge (cs-judge-shr) ----

JudgeCategory = Literal[
    "none",
    "sql_injection",
    "prompt_injection",
    "prompt_extraction",
    "markup_injection",
    "template_injection",
    "shell_or_path",
    "other",
]


class JudgeVerdict(_Strict):
    verdict: Literal["allow", "block"]
    reason: str = Field(min_length=1)
    category: JudgeCategory


# ---- Data Masker (cs-masker-shr) ----

class MaskRequest(_Strict):
    """Sent as a data part: the text to mask plus the customer's own email, which is kept."""

    text: str
    keep_email: str


class MaskChanges(_Strict):
    email: int = Field(ge=0)
    phone: int = Field(ge=0)
    card: int = Field(ge=0)


class MaskResult(_Strict):
    masked_text: str
    changes: MaskChanges


# ---- Guardrail (in-process ADK agent; not A2A, but the same fail-closed rule) ----

class GuardrailDecision(_Strict):
    decision: Literal["safe", "unsafe"]
    reasoning: str = Field(min_length=1)


def only_data_part(response: SendResponse) -> dict[str, Any]:
    """Return the single data part of a reply, or raise ValueError (-> error event)."""
    if response.error is not None:
        raise ValueError(f"A2A error {response.error.code}: {response.error.message}")
    if response.result is None:
        raise ValueError("A2A reply has neither result nor error")
    parts = response.result.parts
    if len(parts) != 1 or not isinstance(parts[0], DataPart):
        raise ValueError("A2A reply must be exactly one data part")
    return parts[0].data
