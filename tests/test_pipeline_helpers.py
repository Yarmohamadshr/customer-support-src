"""Pipeline helpers that shape events (support/pipeline.py), without a network."""

from support.pipeline import _decode_args, _tool_result, tool_info


def test_result_string_is_unwrapped_and_decoded():
    r = _tool_result(1, "get-order-status", {"result": '{"order_id": 3, "status": "SHIPPED"}'}, 9)
    assert r.ok and r.result == {"order_id": 3, "status": "SHIPPED"}


def test_no_rows_is_ok_with_empty_result():
    r = _tool_result(1, "get-order-status", {"result": "null"}, 9)
    assert r.ok and r.result is None


def test_error_from_callbacks_is_a_failed_result():
    r = _tool_result(2, "get-order-status", {"error": "stopped: tool call limit reached"}, 0)
    assert not r.ok and r.error == "stopped: tool call limit reached"


def test_error_inside_the_result_string_is_a_failed_result():
    r = _tool_result(1, "action-log", {"result": '{"error": "password authentication failed"}'}, 5)
    assert not r.ok and "password" in r.error


def test_json_string_arguments_are_decoded():
    args = _decode_args({"action_type": "CANCEL_ORDER", "parameters": '{"order_id": 4}'})
    assert args == {"action_type": "CANCEL_ORDER", "parameters": {"order_id": 4}}


def test_tool_info_marks_the_email_as_from_the_login():
    info = tool_info("get-order-status")
    assert info.access == "READ" and info.params == ["order_id", "customer_email"]
    assert info.bound == ["customer_email"]
    assert tool_info("action-log").access == "WRITE"
