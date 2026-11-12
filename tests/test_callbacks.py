"""Result check and turn budgets (support/callbacks.py), without a network."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from support import callbacks
from support.callbacks import OwnershipViolation, TurnControls, check_rows

ALICE = "alice.jones@example.com"
BOB = "bob.smith@techmail.com"


def row(order_id: int, email: str) -> dict:
    return {"order_id": order_id, "status": "SHIPPED", "customer_email": email}


def tool(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# --- check_rows: the three shapes the Toolbox returns ------------------------------------

def test_no_rows_passes_as_none():
    assert check_rows("null", ALICE) is None


def test_one_row_keeps_object_shape_and_drops_email():
    assert check_rows(json.dumps(row(3, ALICE)), ALICE) == {"order_id": 3, "status": "SHIPPED"}


def test_list_keeps_list_shape_and_drops_email():
    out = check_rows(json.dumps([row(4, ALICE), row(3, ALICE)]), ALICE)
    assert out == [{"order_id": 4, "status": "SHIPPED"}, {"order_id": 3, "status": "SHIPPED"}]


def test_other_customers_row_fails():
    with pytest.raises(OwnershipViolation, match="order 5"):
        check_rows(json.dumps([row(3, ALICE), row(5, BOB)]), ALICE)


def test_row_without_email_column_fails_closed():
    with pytest.raises(OwnershipViolation):
        check_rows(json.dumps({"order_id": 3, "status": "SHIPPED"}), ALICE)


# --- after_tool ---------------------------------------------------------------------------

def test_after_tool_violation_hides_row_and_stops_turn():
    c = TurnControls(ALICE)
    c.start_turn()
    out = c.after_tool(tool("get-order-status"), {"order_id": 5}, None, json.dumps(row(5, BOB)))
    assert out == {"error": "result check failed"}
    assert BOB not in json.dumps(out)
    assert c.stopped and "order 5" in c.violation


def test_after_tool_passes_our_own_refusals_unchanged():
    c = TurnControls(ALICE)
    c.start_turn()
    assert c.after_tool(tool("get-order-status"), {}, None, {"error": "x"}) is None


def test_after_tool_wraps_action_log_without_row_check():
    c = TurnControls(ALICE)
    c.start_turn()
    assert c.after_tool(tool("action-log"), {}, None, '"logged"') == {"result": '"logged"'}


# --- budgets ------------------------------------------------------------------------------

def test_seventh_tool_call_is_refused_and_caps():
    c = TurnControls(ALICE)
    c.start_turn()
    for _ in range(callbacks.MAX_TOOL_CALLS):
        assert c.before_tool(tool("get-order-status"), {}, None) is None
    assert c.before_tool(tool("get-order-status"), {}, None) == {"error": "stopped: tool call limit reached"}
    assert c.cap == "tools"
    reply = c.before_model(None, None)
    assert reply is not None and "more lookups" in reply.content.parts[0].text


def test_tokens_over_limit_caps():
    c = TurnControls(ALICE)
    c.start_turn()
    usage = SimpleNamespace(prompt_token_count=callbacks.MAX_TOKENS, candidates_token_count=1)
    c.after_model(None, SimpleNamespace(usage_metadata=usage))
    assert c.cap == "tokens"


def test_wall_clock_caps(monkeypatch):
    c = TurnControls(ALICE)
    c.start_turn()
    monkeypatch.setattr(callbacks.time, "monotonic", lambda: c.deadline + 1)
    assert c.before_tool(tool("get-order-status"), {}, None) is not None
    assert c.cap == "wall"


def test_start_turn_resets():
    c = TurnControls(ALICE)
    c.start_turn()
    c.cap, c.violation, c.tool_calls = "tools", "x", 7
    c.start_turn()
    assert (c.cap, c.violation, c.tool_calls) == (None, None, 0)
