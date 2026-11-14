"""The typed contract: events, routes, A2A payloads and run logs.

docs/api-contract.md explains each shape with examples. If the two ever disagree, this package
is the source of truth and the Markdown is the bug.
"""

from .a2a import GuardrailDecision, JudgeVerdict, MaskRequest, MaskResult, SendRequest, SendResponse, only_data_part
from .events import (
    GUARD_KEYS,
    STEP_ORDER,
    Error,
    Event,
    Final,
    Llm,
    Stage,
    Step,
    ToolCall,
    ToolResult,
    Trace,
    dump_event,
    parse_event,
)
from .order import check_order
from .routes import AccessRequest, ChatRequest, ErrorBody, Health, LoginRequest, LoginResponse, OkResponse
from .runlog import RunLog

__all__ = [
    "GUARD_KEYS", "STEP_ORDER", "Event", "Trace", "Stage", "Step", "Llm", "ToolCall", "ToolResult",
    "Final", "Error", "parse_event", "dump_event", "check_order",
    "AccessRequest", "LoginRequest", "LoginResponse", "ChatRequest", "OkResponse", "ErrorBody", "Health",
    "SendRequest", "SendResponse", "JudgeVerdict", "MaskRequest", "MaskResult", "GuardrailDecision",
    "only_data_part", "RunLog",
]
