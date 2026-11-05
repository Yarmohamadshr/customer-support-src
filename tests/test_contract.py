"""Contract tests: the example streams parse and obey the ordering rules; broken ones are caught."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from contract import JudgeVerdict, MaskResult, SendResponse, check_order, dump_event, only_data_part, parse_event

EXAMPLES = Path(__file__).resolve().parent.parent / "contract" / "examples"


def load(name):
    return [parse_event(line) for line in (EXAMPLES / name).read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("name", ["passed.ndjson", "blocked.ndjson", "error.ndjson"])
def test_examples_parse_and_obey_order(name):
    events = load(name)
    assert check_order(events) == []


def test_round_trip_is_identical():
    for line in (EXAMPLES / "passed.ndjson").read_text().splitlines():
        assert parse_event(dump_event(parse_event(line))) == parse_event(line)


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError):
        parse_event('{"type":"stage","key":"judge","label":"x","extra":1}')


def test_unknown_step_key_is_rejected():
    with pytest.raises(ValidationError):
        parse_event('{"type":"stage","key":"translate","label":"x"}')


def test_save_after_block_is_caught():
    events = load("blocked.ndjson")
    events.insert(-1, parse_event('{"type":"stage","key":"save","label":"Memory save"}'))
    assert any("rule" in p for p in check_order(events))


def test_tool_call_without_result_is_caught():
    events = [e for e in load("passed.ndjson") if e.type != "tool_result"]
    assert any(p.startswith("rule 3") for p in check_order(events))


def test_judge_text_part_is_not_approval():
    reply = SendResponse.model_validate({
        "jsonrpc": "2.0", "id": "t", "result": {"kind": "message", "role": "agent", "messageId": "m",
        "parts": [{"kind": "text", "text": "What is the status of order 3?"}]}})
    with pytest.raises(ValueError):
        only_data_part(reply)


def test_judge_verdict_unknown_value_fails():
    with pytest.raises(ValidationError):
        JudgeVerdict.model_validate({"verdict": "safe", "reason": "echo", "category": "none"})


def test_mask_result_shape():
    MaskResult.model_validate({"masked_text": "Call [phone]", "changes": {"email": 0, "phone": 1, "card": 0}})


def test_final_keeps_null_blocked_at():
    line = (EXAMPLES / "passed.ndjson").read_text().splitlines()[-1]
    assert '"blocked_at":null' in dump_event(parse_event(line))
