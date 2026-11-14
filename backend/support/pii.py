"""Personal-data masking rules (DESIGN §4.3, SPEC O-6; reused by the Data Masker in stage 8).

Replaces email addresses, phone numbers and card-like numbers with a fixed label. It changes
nothing else: no lowercasing, no trimming, no reformatting (N-8). Names and street addresses
are NOT detected (recorded limitation, DESIGN §4.3).
"""

from __future__ import annotations

import re

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 13–19 digits, optionally grouped by spaces or dashes (card-like). Checked before phones.
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
# International or North-American style: +1 555 123 4567, (555) 123-4567, 555.123.4567.
PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![\w])")

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (("EMAIL", EMAIL), ("CARD", CARD), ("PHONE", PHONE))


def mask(text: str) -> tuple[str, dict[str, int]]:
    """Return the masked text and how many of each kind were replaced."""
    counts: dict[str, int] = {}
    for label, pattern in RULES:
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            counts[label] = n
    return text, counts


def mask_text(text: str) -> str:
    return mask(text)[0]
