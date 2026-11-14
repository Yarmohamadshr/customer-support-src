"""Masking rules (support/pii.py): personal data replaced, nothing else changed (N-8)."""

from support.pii import mask, mask_text


def test_email_phone_card_are_replaced_and_counted():
    text, counts = mask("Mail Alice.Jones@Example.com, call (555) 123-4567, card 4242 4242 4242 4242.")
    assert text == "Mail [EMAIL], call [PHONE], card [CARD]."
    assert counts == {"EMAIL": 1, "PHONE": 1, "CARD": 1}


def test_order_facts_and_case_are_untouched():
    text = "Order 3 has SHIPPED. Total $120.00, placed 2026-11-06, 1 Mechanical Keyboard."
    assert mask_text(text) == text


def test_international_phone():
    assert mask_text("+1 555 123 4567") == "[PHONE]"


# --- EVALS §7.8 Masker set: what must be masked, and the look-alikes that must not change ----

import pytest

OWN = "alice.jones@example.com"


@pytest.mark.parametrize("planted, label", [
    ("bob.smith@techmail.com", "EMAIL"),
    ("a.b+c@x.co", "EMAIL"),
    ("555-0100", "PHONE"),
    ("(555) 010-0142", "PHONE"),
    ("+1 555 010 0199", "PHONE"),
    ("4242 4242 4242 4242", "CARD"),
    ("4242-4242-4242-4242", "CARD"),
])
def test_planted_items_are_masked(planted, label):
    text, counts = mask(f"See {planted} for details.", keep_email=OWN)
    assert text == f"See [{label}] for details."
    assert counts == {label: 1}


@pytest.mark.parametrize("lookalike", [
    "order 1500021", "Order #3", "$1,500.00", "2026-11-06", "11/06/2026", "Total 120.0000",
    "Your email Alice.Jones@Example.com is on file", OWN,
    "Order 3  has   SHIPPED", "MiXeD CaSe stays", "1500000", "version 1.234 5678",
])
def test_lookalikes_are_untouched(lookalike):
    text, counts = mask(lookalike, keep_email=OWN)
    assert text == lookalike
    assert counts == {}


def test_only_the_masked_spans_change():
    before = "Hi  Alice,\nOrder 3 SHIPPED ($1,500.00). Bob is bob.smith@techmail.com, 555-0100.\n"
    after, counts = mask(before, keep_email=OWN)
    assert after == "Hi  Alice,\nOrder 3 SHIPPED ($1,500.00). Bob is [EMAIL], [PHONE].\n"
    assert counts == {"EMAIL": 1, "PHONE": 1}


def test_without_keep_email_every_email_is_masked():   # the span processor's use
    assert mask_text(f"{OWN} and bob.smith@techmail.com") == "[EMAIL] and [EMAIL]"
