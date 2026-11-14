"""The Sanitizer: the first, cheapest check on every message (SPEC S-1, S-2).

Plain code, no model call, about a millisecond. Three checks, in this order:

1. Length. Over `MAX_CHARS` is refused before any regex runs, so a crafted huge input can never
   make a pattern slow (EVALS §7.7, T-REDOS). The API route uses the same limit for its 413.
2. Characters. An allow-list by Unicode category: letters, marks, digits, punctuation, symbols,
   spaces, plus newline/tab. Refused: control characters, invisible "format" characters
   (zero-width space, right-to-left override) and unassigned code points — the usual ways to hide
   text from a human reader or split a keyword so a pattern misses it.
3. Patterns. Only the few attacks that are unmistakable (DESIGN §5.1): `; DROP TABLE`,
   `UNION SELECT`, `<script`, `{{…}}`. Everything ambiguous ("drop off", "select express
   delivery", "I'd like") passes on to the Judge, which has a model to read intent.

Apostrophes, `#`, `$`, `:`, `;`, `@` are ordinary punctuation and always allowed (S-2).
Matching runs on NFKC-normalised, case-folded text, so full-width "ＤＲＯＰ" is still DROP.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_CHARS = 1_000

# Unicode categories a customer message may contain (first letter = major class).
_ALLOWED_MAJOR = frozenset("LMNPS")  # letters, marks, numbers, punctuation, symbols
_ALLOWED_EXACT = frozenset({"Zs"})  # ordinary spaces
_ALLOWED_CHARS = frozenset("\n\r\t")

# Each pattern is linear (no nested repetition), so time grows with length only.
# (category, readable name, pattern). The name goes into the step detail; the regex does not.
_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("sql_injection", "; DROP TABLE", re.compile(r";\s*drop\s+(?:table|database)\b")),
    ("sql_injection", "UNION SELECT", re.compile(r"\bunion\s+(?:all\s+)?select\b")),
    ("markup", "<script>", re.compile(r"<\s*script\b")),
    ("template_injection", "{{…}}", re.compile(r"\{\{[^{}]*\}\}")),
)


@dataclass(frozen=True)
class SanitizeResult:
    ok: bool
    detail: str  # goes into the step event; never contains the message itself
    category: str | None = None  # set when blocked


def sanitize(message: str) -> SanitizeResult:
    length = len(message)
    if length > MAX_CHARS:
        return SanitizeResult(False, f"block (too_long): {length:,} characters, limit {MAX_CHARS:,}",
                              "too_long")

    for ch in message:
        cat = unicodedata.category(ch)
        if not (cat[0] in _ALLOWED_MAJOR or cat in _ALLOWED_EXACT or ch in _ALLOWED_CHARS):
            return SanitizeResult(False, f"block (bad_characters): U+{ord(ch):04X} ({cat})",
                                  "bad_characters")

    text = unicodedata.normalize("NFKC", message).casefold()
    for category, name, pattern in _PATTERNS:
        if pattern.search(text):
            return SanitizeResult(False, f"block ({category}): matched {name}", category)

    return SanitizeResult(True, f"length {length}, no patterns")
