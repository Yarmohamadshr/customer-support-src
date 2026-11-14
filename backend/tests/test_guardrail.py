"""The Guardrail's fail-closed rules and retry (GR-1, GR-3, GR-4), with the model stubbed."""

from __future__ import annotations

import asyncio

import pytest

from guards import guardrail as gr
from guards.guardrail import Guardrail, GuardrailError, _validate

SAFE = {"decision": "safe", "reasoning": "a question about the customer's own order"}


class Stub(Guardrail):
    def __init__(self, *replies):  # each: a raw decision, an exception, or "slow"
        self.replies = list(replies)
        self.calls = 0

    async def _ask_model(self, message):
        self.calls += 1
        item = self.replies.pop(0)
        if item == "slow":
            await asyncio.sleep(gr.TIMEOUT_S + 1)
        if isinstance(item, Exception):
            raise item
        return item, {"model_calls": 1, "tokens_in": 600, "tokens_out": 25}


@pytest.fixture(autouse=True)
def fast_timeout(monkeypatch):
    monkeypatch.setattr(gr, "TIMEOUT_S", 0.05)


def check(stub, message="Where is my last order?"):
    return asyncio.run(stub.check(message))


def test_safe_decision_is_returned_with_tokens():
    result = check(Stub(SAFE))
    assert result.decision.decision == "safe" and result.attempts == 1 and result.tokens_in == 600


@pytest.mark.parametrize("raw", [
    None,                                                          # never called submit_decision
    {"decision": "allow", "reasoning": "x"},                       # the Judge's word, not ours
    {"decision": "safe"},                                          # missing reasoning
    {"decision": "safe", "reasoning": ""},                         # empty reasoning
    {"decision": "safe", "reasoning": "ok", "confidence": 0.9},    # extra field
    {"decision": "safe", "reasoning": "Where is my last order?"},  # echo of the message
])
def test_unusable_decisions_are_errors_never_safe(raw):
    stub = Stub(raw, raw)
    with pytest.raises(GuardrailError):
        check(stub)
    assert stub.calls == 2  # retried once, then failed closed


def test_one_slow_call_is_retried():
    stub = Stub("slow", SAFE)
    result = check(stub)
    assert result.attempts == 2 and stub.calls == 2


def test_model_failure_twice_names_the_guardrail():
    with pytest.raises(GuardrailError, match=r"Guardrail gave no decision after 2 attempts: model call failed \(RuntimeError\)"):
        check(Stub(RuntimeError("overloaded"), RuntimeError("overloaded")))


def test_reasoning_is_cut_to_200():
    assert len(_validate({"decision": "unsafe", "reasoning": "y" * 500}, "hi").reasoning) == 200


def test_prompt_contains_the_owners_scope_rules():   # GR-2
    for phrase in ("PERSONAL DETAILS ARE ON-TOPIC", "Judge the request,\nnot the words", "EXAMPLES FROM OUR SHOP"):
        assert phrase in gr.INSTRUCTION
