"""Personal-data masking rules (DESIGN §4.3, SPEC K-1, K-2, O-6).

One set of rules, used in two places:
- the Data Masker service (stage 8) masks the agent's reply and KEEPS the customer's own email;
- the span processor (stage 5) masks trace attributes and keeps nothing.

Replaces email addresses, phone numbers and card-like numbers with a fixed label. It changes
nothing else: no lowercasing, no trimming, no reformatting (N-8). Names and street addresses
are NOT detected (recorded limitation, DESIGN §4.3).

Phone numbers (decision A, 2026-11-14): 10-digit numbers with or without a country code, and
7-digit local numbers such as 555-0100. A 7-digit number counts only with a dash or a space
between the 3 and the 4 digits, so an order id, 1500000 or a price like 120.0000 is left alone.
"""

from __future__ import annotations

import re

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 13–19 digits, optionally grouped by spaces or dashes (card-like). Checked before phones.
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
# International or North-American style: +1 555 123 4567, (555) 123-4567, 555.123.4567.
PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![\w])")
# Local 7-digit: 555-0100 or 555 0100. A dot is NOT a separator here: 120.0000 is a price.
# Not part of a longer number, date or decimal.
PHONE_LOCAL = re.compile(r"(?<![\w.,$-])\d{3}[ -]\d{4}(?![\w-]|[.,]\d)")

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", EMAIL), ("CARD", CARD), ("PHONE", PHONE), ("PHONE", PHONE_LOCAL),
)


def mask(text: str, keep_email: str | None = None) -> tuple[str, dict[str, int]]:
    """Return the masked text and how many of each kind were replaced.

    `keep_email`: the customer's own address, left as it is (compared without case,
    because email domains are case-insensitive). Every other email is masked.
    """
    keep = keep_email.casefold() if keep_email else None
    counts: dict[str, int] = {}

    def email_sub(m: re.Match[str]) -> str:
        if keep is not None and m.group(0).casefold() == keep:
            return m.group(0)
        counts["EMAIL"] = counts.get("EMAIL", 0) + 1
        return "[EMAIL]"

    text = EMAIL.sub(email_sub, text)
    for label, pattern in RULES[1:]:
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text, counts


def mask_text(text: str) -> str:
    return mask(text)[0]
