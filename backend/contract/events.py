"""The event stream: what one turn emits, one JSON object per line (NDJSON).

The CLI's `--events` output and the body of `POST /api/chat` are both exactly a sequence of
`Event` objects. Field names and literals match docs/api-contract.md §2.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

StepKey = Literal["sanitize", "judge", "guardrail", "recall", "agent", "mask", "save"]
STEP_ORDER: tuple[StepKey, ...] = ("sanitize", "judge", "guardrail", "recall", "agent", "mask", "save")
GUARD_KEYS: tuple[StepKey, ...] = ("sanitize", "judge", "guardrail", "mask")

# "failed" is allowed only for `save` (D-28): the reply was already masked and is shown.
StepStatus = Literal["passed", "blocked", "failed"]
StepKind = Literal["A2A", "in-process", "Python fn"]
Terminated = Literal["done", "blocked", "cap", "error"]


class _Event(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Trace(_Event):
    """First event of every turn."""

    type: Literal["trace"] = "trace"
    turn_id: str = Field(pattern=r"^turn_[A-Za-z0-9]+$")
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    url: str  # opens this trace in Phoenix Cloud


class Stage(_Event):
    """A step started."""

    type: Literal["stage"] = "stage"
    key: StepKey
    label: str


class Memory(_Event):
    """One Mem0 candidate considered by the recall step."""

    memory: str
    score: float
    inserted: bool
    reason: Literal["below_cutoff", "too_long"] | None = None  # set only when inserted is False


class Step(_Event):
    """A step finished."""

    type: Literal["step"] = "step"
    key: StepKey
    status: StepStatus
    detail: str
    ms: int = Field(ge=0)
    span: str
    kind: StepKind
    memories: list[Memory] | None = None  # recall step only


class Llm(_Event):
    """One model call made by the support agent (guard model calls are not streamed)."""

    type: Literal["llm"] = "llm"
    model: str
    decision: str  # "call <tool name>" or "final answer"
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    ms: int = Field(ge=0)
    span: Literal["call_llm"] = "call_llm"


class ToolInfo(_Event):
    kind: Literal["MCP"] = "MCP"
    access: Literal["READ", "WRITE"]
    statement: str  # the SQL the Toolbox runs, with $n placeholders
    params: list[str]  # parameter names in $n order
    bound: list[str] = []  # parameters filled from the login, never by the model


class ToolCall(_Event):
    type: Literal["tool_call"] = "tool_call"
    id: int = Field(ge=1)  # unique within the turn
    name: str
    args: dict[str, Any]  # JSON-string values already decoded; bound params never appear here
    info: ToolInfo
    span: str  # "execute_tool <name>"


class ToolResult(_Event):
    type: Literal["tool_result"] = "tool_result"
    id: int = Field(ge=1)  # same id as its ToolCall
    name: str
    ok: bool
    ms: int = Field(ge=0)
    result: Any = None  # decoded Toolbox output; only data the customer may see
    error: str | None = None  # required when ok is False


class Tokens(_Event):
    in_: int = Field(alias="in", ge=0)
    out: int = Field(ge=0)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Final(_Event):
    """Terminal event of a turn that was answered, blocked or capped."""

    type: Literal["final"] = "final"
    blocked: bool
    blocked_at: StepKey | None
    response: str
    terminated: Literal["done", "blocked", "cap"]
    wall_clock_ms: int = Field(ge=0)
    tokens: Tokens
    cost_usd: float = Field(ge=0)


class Error(_Event):
    """Terminal event of a turn that broke. Never treated as a pass."""

    type: Literal["error"] = "error"
    step: StepKey | Literal["pipeline"]
    status: Literal[502] = 502  # always 502 inside the stream (fixed status set)
    error: str
    terminated: Literal["error"] = "error"


Event = Annotated[
    Union[Trace, Stage, Step, Llm, ToolCall, ToolResult, Final, Error],
    Field(discriminator="type"),
]
EventAdapter: TypeAdapter[Event] = TypeAdapter(Event)


def parse_event(line: str) -> Event:
    """Parse one NDJSON line. Raises pydantic.ValidationError on any shape mismatch."""
    return EventAdapter.validate_json(line)


def dump_event(event: Event) -> str:
    """Serialise one event as an NDJSON line (no trailing newline).

    Optional fields that are None are left out, except `final.blocked_at`, which is always
    present (null on an unblocked turn) because the ordering rules read it.
    """
    data = event.model_dump(mode="json", by_alias=True, exclude_none=True)
    if isinstance(event, Final):
        data["blocked_at"] = event.blocked_at
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)
