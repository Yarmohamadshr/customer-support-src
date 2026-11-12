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
