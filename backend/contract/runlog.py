"""One run log per turn (docs/api-contract.md §6).

Stored as one `turn_log` row in Supabase before the terminal event is emitted. The eval job
exports the rows of its run to `runs/<turn_id>.json` (and the deliberately failed turn to
`runs/failing/`) in exactly this shape.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .events import StepKey, StepStatus, Terminated, Tokens


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class RunStep(_Strict):
    key: StepKey
    status: StepStatus
    ms: int = Field(ge=0)
    inserted: int | None = None  # recall only
    skipped: int | None = None  # recall only


class RunToolCall(_Strict):
    name: str
    ok: bool
    ms: int = Field(ge=0)
    error: str | None = None  # non-empty when ok is False


class RunLog(_Strict):
    turn_id: str = Field(pattern=r"^turn_[A-Za-z0-9]+$")
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    user: str
    message: str
    terminated: Terminated  # set explicitly at the call site, never inferred
    blocked_at: StepKey | None
    error_step: StepKey | Literal["pipeline"] | None = None
    wall_clock_ms: int = Field(ge=0)
    tokens: Tokens
    cost_usd: float = Field(ge=0)
    steps: list[RunStep]
    tool_calls: list[RunToolCall]
    llm_calls: int = Field(ge=0)
    source: Literal["web", "cli", "eval"]
