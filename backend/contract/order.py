"""The ordering rules (docs/api-contract.md §3). Used by the pipeline's tests and by the eval
runner for T-EVENT-ORDER. Returns every violation found, so a failing turn says why."""

from __future__ import annotations

from collections.abc import Sequence

from .events import STEP_ORDER, Error, Event, Final, Llm, Stage, Step, ToolCall, ToolResult, Trace


def check_order(events: Sequence[Event]) -> list[str]:
    problems: list[str] = []
    if not events:
        return ["empty stream"]

    # Rule 1: trace first.
    if not isinstance(events[0], Trace):
        problems.append("rule 1: first event is not trace")

    # Rule 5: exactly one terminal event, and it is last.
    terminals = [i for i, e in enumerate(events) if isinstance(e, (Final, Error))]
    if len(terminals) != 1 or terminals[0] != len(events) - 1:
        problems.append("rule 5: need exactly one final/error, as the last event")

    # Rule 2: stages in pipeline order, each closed by its own step before the next stage.
    open_stage: str | None = None
    last_index = -1
    for i, e in enumerate(events):
        if isinstance(e, Stage):
            if open_stage is not None:
                problems.append(f"rule 2: stage {e.key} began before step {open_stage} finished")
            idx = STEP_ORDER.index(e.key)
            if idx <= last_index:
                problems.append(f"rule 2: stage {e.key} out of order")
            last_index = idx
            open_stage = e.key
        elif isinstance(e, Step):
            if e.key != open_stage:
                problems.append(f"rule 2: step {e.key} without its open stage")
            open_stage = None
        elif isinstance(e, (Llm, ToolCall, ToolResult)) and open_stage != "agent":
            problems.append(f"rule 2: {e.type} outside the agent stage (event {i})")

    # Rule 3: every tool_call has exactly one tool_result with the same id, before the end.
    calls = [e.id for e in events if isinstance(e, ToolCall)]
    results = [e.id for e in events if isinstance(e, ToolResult)]
    if len(calls) != len(set(calls)):
        problems.append("rule 3: duplicate tool_call id")
    if sorted(calls) != sorted(results):
        problems.append("rule 3: tool_call ids and tool_result ids do not match one to one")
    for e in events:
        if isinstance(e, ToolResult) and not e.ok and not e.error:
            problems.append(f"rule 3: failed tool_result {e.id} has no error text")

    # Rule 4: a blocked step is followed immediately by final(blocked, same blocked_at).
    for i, e in enumerate(events):
        if isinstance(e, Step) and e.status == "blocked":
            nxt = events[i + 1] if i + 1 < len(events) else None
            if not (isinstance(nxt, Final) and nxt.blocked and nxt.blocked_at == e.key):
                problems.append(f"rule 4: blocked step {e.key} not followed by matching final")
    last = events[-1]
    if isinstance(last, Final):
        if last.blocked != (last.terminated == "blocked"):
            problems.append("rule 4: final.blocked and terminated disagree")
        if last.blocked != (last.blocked_at is not None):
            problems.append("rule 4: final.blocked and blocked_at disagree")

    # Rule 6: save never on a blocked or error turn.
    ended_badly = isinstance(last, Error) or (isinstance(last, Final) and last.blocked)
    if ended_badly and any(isinstance(e, (Stage, Step)) and e.key == "save" for e in events):
        problems.append("rule 6: save appeared on a blocked or error turn")

    # Rule 7: only `save` may fail without ending the turn (D-28); it is then never followed by error.
    for e in events:
        if isinstance(e, Step) and e.status == "failed" and e.key != "save":
            problems.append(f"rule 7: step {e.key} has status failed (only save may)")

    return problems
