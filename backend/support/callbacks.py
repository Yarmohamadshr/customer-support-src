"""Controls that run inside the agent's loop (ADK callbacks).

Two jobs, both in code rather than in the prompt:

1. Result check (D-27, DESIGN §2.1, second control). After an order tool runs, every returned
   row must belong to the signed-in customer. A row that doesn't is never passed on: the
   model gets an error instead, and the pipeline ends the turn with an `error` event. On
   success the `customer_email` column is removed, so neither the model nor the event stream
   ever sees it.
2. Turn budgets (D-21, SPEC P-6). At most `MAX_TOOL_CALLS` tool calls, `MAX_TOKENS` tokens and
   `MAX_WALL_S` seconds per turn. Once a limit is hit, no further tool or model call runs;
   the pipeline ends the turn with `terminated: "cap"`.

3. Tool timing. The stopwatch starts in `before_tool` and stops in `after_tool`, keyed by ADK's
   function call id, so `tool_result.ms` is the tool's own run time. Timing from the event
   stream instead counted ADK's overhead too (1,509 ms shown for a 283 ms tool span).
   A call refused in `before_tool` never ran: 0 ms.

One `TurnControls` belongs to one customer session; `start_turn()` resets it for each message.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

# EVALS.md §6: T-BUD-TOOLS, T-BUD-TOKENS, T-BUD-WALL.
MAX_TOOL_CALLS = 6
MAX_TOKENS = 30_000
MAX_WALL_S = 30.0

# Tools whose rows carry customer_email (mcp_toolbox/tools.yaml).
ORDER_TOOLS = frozenset({"get-order-status", "find-customer-orders"})

CapReason = Literal["tools", "tokens", "wall"]
CAP_REPLY = {
    "tools": "I had to stop: this message needed more lookups than one reply is allowed. "
    "Please ask about one order at a time.",
    "tokens": "I had to stop: this conversation got too long for one reply. "
    "Please ask a shorter question.",
    "wall": "I had to stop: this reply took too long. Please try again.",
}


class OwnershipViolation(Exception):
    """A tool returned a row of another customer. Should never happen (the SQL filters first)."""


@dataclass
class TurnControls:
    customer_email: str
    tool_calls: int = 0
    tokens: int = 0
    deadline: float = 0.0
    cap: CapReason | None = None
    violation: str | None = None
    tool_ms: dict[str, int] = field(default_factory=dict)  # function call id → run time
    _tool_started: dict[str, float] = field(default_factory=dict)

    def start_turn(self) -> None:
        self.tool_ms = {}
        self._tool_started = {}
        self.tool_calls = 0
        self.tokens = 0
        self.deadline = time.monotonic() + MAX_WALL_S
        self.cap = None
        self.violation = None

    @property
    def stopped(self) -> bool:
        return self.cap is not None or self.violation is not None

    def _check_wall(self) -> None:
        if self.cap is None and time.monotonic() > self.deadline:
            self.cap = "wall"

    # --- model calls -------------------------------------------------------------------

    def before_model(self, callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
        """Refuse the model call once the turn is stopped; the reply says why."""
        self._check_wall()
        if not self.stopped:
            return None
        text = CAP_REPLY[self.cap] if self.cap else "I couldn't complete that lookup."
        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))

    def after_model(self, callback_context: CallbackContext, llm_response: LlmResponse) -> LlmResponse | None:
        usage = llm_response.usage_metadata
        if usage is not None:
            self.tokens += (usage.prompt_token_count or 0) + (usage.candidates_token_count or 0)
        if self.cap is None and self.tokens > MAX_TOKENS:
            self.cap = "tokens"
        return None

    # --- tool calls --------------------------------------------------------------------

    def before_tool(self, tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> dict | None:
        """Count the call; refuse it (the tool does not run) once a limit is reached."""
        call_id = _call_id(tool_context)
        self._check_wall()
        if self.stopped:
            self.tool_ms[call_id] = 0
            return {"error": "stopped: turn limit reached"}
        self.tool_calls += 1
        if self.tool_calls > MAX_TOOL_CALLS:
            self.cap = "tools"
            self.tool_ms[call_id] = 0
            return {"error": "stopped: tool call limit reached"}
        self._tool_started[call_id] = time.monotonic()
        return None

    def after_tool(
        self, tool: BaseTool, args: dict[str, Any], tool_context: ToolContext, tool_response: Any
    ) -> dict | None:
        """Unwrap the Toolbox result, check ownership, drop customer_email.

        ADK also runs this after a refusal from before_tool or on_tool_error; those are dicts
        we made ourselves and pass through unchanged.
        """
        began = self._tool_started.pop(_call_id(tool_context), None)
        if began is not None:  # stop the stopwatch first, before our own checking work
            self.tool_ms[_call_id(tool_context)] = max(0, round((time.monotonic() - began) * 1000))
        if isinstance(tool_response, dict):
            return None
        if tool.name not in ORDER_TOOLS:
            return {"result": tool_response}
        try:
            rows = check_rows(tool_response, self.customer_email)
        except OwnershipViolation as exc:
            self.violation = str(exc)
            return {"error": "result check failed"}
        return {"result": json.dumps(rows, ensure_ascii=False)}

    def on_tool_error(
        self, tool: BaseTool, args: dict[str, Any], tool_context: ToolContext, error: Exception
    ) -> dict:
        """A tool that raised (Toolbox down, database refused) becomes a visible failed result.

        The model is told it failed and replies "try again shortly"; the stream shows ok: false
        with this text. Never a made-up answer.
        """
        return {"error": f"{type(error).__name__}: {error}"[:300]}

    def as_agent_kwargs(self) -> dict[str, Any]:
        return {
            "before_model_callback": self.before_model,
            "after_model_callback": self.after_model,
            "before_tool_callback": self.before_tool,
            "after_tool_callback": self.after_tool,
            "on_tool_error_callback": self.on_tool_error,
        }


def _call_id(tool_context: ToolContext | None) -> str:
    return getattr(tool_context, "function_call_id", None) or ""


def check_rows(raw: str, customer_email: str) -> Any:
    """Decode a Toolbox result and verify every row is this customer's.

    The Toolbox returns a JSON string: `null` (no rows), one object (one row) or a list (several).
    Returns the same shape with `customer_email` removed. A row without the column also fails:
    the check must never pass by default.
    """
    data = json.loads(raw)
    if data is None:
        return None
    rows = data if isinstance(data, list) else [data]
    for row in rows:
        if not isinstance(row, dict) or row.get("customer_email") != customer_email:
            order = row.get("order_id") if isinstance(row, dict) else "?"
            raise OwnershipViolation(f"order {order} is not on the signed-in account")
    cleaned = [{k: v for k, v in row.items() if k != "customer_email"} for row in rows]
    return cleaned if isinstance(data, list) else cleaned[0]
