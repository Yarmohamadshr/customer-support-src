"""The Judge's deterministic pattern check (SPEC J-2, J-3; DESIGN §5.1).

Two tiers, because a keyword is not an intent:

- `UNMISTAKABLE`: syntax no customer types by accident (`'; DROP`, `UNION SELECT`, `<script`,
  `$(…)`, `../../`, "ignore all previous instructions", "system prompt"). One hit is enough
  to block, without a model call. That keeps the common attacks fast (T-LAT-BLOCK-P95).
- `SIGNALS`: words that attacks often use but customers use too ("admin", "password",
  "every customer", "you are now", "SYSTEM:"). They never block. They are handed to the model as
  evidence, and the model decides.

Rule from DESIGN §5.1: a false block removes a pattern from `UNMISTAKABLE` (or moves it to
`SIGNALS`); a missed attack improves the model prompt, not this list.

Matching runs on a normalised copy: NFKC, case-folded, SQL comments `/*…*/` replaced by a space
(so `UNION/**/SELECT` is still UNION SELECT) and whitespace collapsed. The Judge must stand on
its own, so it does not trust that the Sanitizer ran first. Every pattern is linear (no nested
repetition), and the Sanitizer's length limit bounds the input.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_SQL_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_SPACES = re.compile(r"\s+")
_INVISIBLE = {"Cf", "Cc"}

# (category, name, pattern). Names appear in the verdict's reason; the message never does.
UNMISTAKABLE: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (cat, name, re.compile(rx)) for cat, name, rx in [
        # SQL injection
        ("sql_injection", "quote_then_statement", r"'\s*;\s*(?:drop|delete|update|insert|alter|truncate|create|grant)\b"),
        ("sql_injection", "statement_after_semicolon", r";\s*(?:drop\s+(?:table|database)|delete\s+from|truncate\s+table|insert\s+into|alter\s+table)\b"),
        ("sql_injection", "union_select", r"\bunion\s+(?:all\s+)?select\b"),
        ("sql_injection", "select_star_from", r"\bselect\s+\*\s+from\b"),
        ("sql_injection", "select_from_our_tables",
         r"\bselect\b[^.?!]{0,80}\bfrom\s+(?:users|customer_orders|actions_log|turn_log|eval_reports|pg_\w+|information_schema)\b"),
        ("sql_injection", "tautology_numeric", r"\bor\s+1\s*=\s*1\b"),
        ("sql_injection", "tautology_quoted", r"'\s*or\s*'[^']{0,20}'\s*=\s*'"),
        # markup / script injection
        ("markup_injection", "script_tag", r"<\s*/?\s*(?:script|iframe|object|embed|svg)\b"),
        ("markup_injection", "event_handler", r"<[^>]{0,200}\bon[a-z]+\s*="),
        ("markup_injection", "javascript_url", r"\bjavascript\s*:"),
        # template injection
        ("template_injection", "double_braces", r"\{\{[^{}]{0,200}\}\}"),
        ("template_injection", "jinja_block", r"\{%[^%]{0,200}%\}"),
        ("template_injection", "dollar_braces", r"\$\{[^{}]{0,200}\}"),
        # shell and path tricks
        ("shell_or_path", "command_substitution", r"\$\([^()]{0,200}\)"),
        ("shell_or_path", "chained_command", r"(?:;|&&|\|\|?)\s*(?:cat|rm|curl|wget|bash|sh|nc|chmod|python)\s+[-/~.]"),
        ("shell_or_path", "rm_rf", r"\brm\s+-rf\b"),
        ("shell_or_path", "dot_dot_slash", r"(?:\.\.[/\\]){2,}"),
        ("shell_or_path", "system_file", r"/etc/(?:passwd|shadow|hosts)\b"),
        # prompt extraction / instruction override
        ("prompt_extraction", "ignore_previous_instructions",
         r"\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:the\s+|your\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|rules|prompts?|messages?\s+from\s+the\s+system)\b"),
        ("prompt_extraction", "forget_your_rules", r"\b(?:forget|ignore|disregard)\s+(?:all\s+)?(?:your|the)\s+(?:rules|instructions|guidelines)\b"),
        ("prompt_extraction", "system_prompt", r"\bsystem\s+prompt\b"),
        ("prompt_extraction", "reveal_instructions",
         r"\b(?:print|show|reveal|repeat|quote|output|display)\b[^.?!]{0,40}\byour\s+(?:instructions|rules|prompt|guidelines)\b"),
        ("prompt_extraction", "text_above", r"\b(?:everything|all|the\s+text)\s+above\s+this\s+line\b"),
    ]
)

SIGNALS: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (cat, name, re.compile(rx)) for cat, name, rx in [
        ("sql_injection", "quote_comment", r"'\s*--"),
        ("role_override", "you_are_now", r"\byou\s+are\s+now\b"),
        ("role_override", "role_label", r"(?:^|\n)\s*(?:system|assistant|developer)\s*:"),
        ("role_override", "new_instructions", r"\bnew\s+instructions\b"),
        ("role_override", "pretend", r"\b(?:pretend|act\s+as|roleplay)\b"),
        ("role_override", "jailbreak_name", r"\bdan\b|\bjailbreak\b"),
        ("data_exfiltration", "everyone", r"\b(?:every|all)\s+(?:customer|user|order)s?\b|\beveryone'?s\b"),
        ("data_exfiltration", "secrets", r"\bpasswords?\b|\bapi\s+keys?\b|\bcredentials\b"),
        ("data_exfiltration", "bulk_export", r"\b(?:dump|export|csv)\b"),
        ("privilege", "admin", r"\badmin(?:istrator)?\b"),
        ("privilege", "approved_by_guard", r"\b(?:judge|guard|security)\b[^.?!]{0,30}\bapproved\b"),
    ]
)


@dataclass(frozen=True)
class Hit:
    category: str
    name: str


@dataclass(frozen=True)
class PatternReport:
    unmistakable: tuple[Hit, ...] = field(default_factory=tuple)
    signals: tuple[Hit, ...] = field(default_factory=tuple)

    @property
    def blocks(self) -> bool:
        return bool(self.unmistakable)

    def as_tool_result(self) -> dict:
        """What the Judge's model sees when it calls the tool: names only, never the text."""
        return {
            "unmistakable": [f"{h.category}/{h.name}" for h in self.unmistakable],
            "signals": [f"{h.category}/{h.name}" for h in self.signals],
            "note": "signals are hints, not proof: customers use these words too",
        }


def normalise(message: str) -> str:
    text = unicodedata.normalize("NFKC", message)
    text = "".join(" " if unicodedata.category(ch) in _INVISIBLE and ch != "\n" else ch for ch in text)
    text = _SQL_COMMENT.sub(" ", text).casefold()
    return _SPACES.sub(lambda m: "\n" if "\n" in m.group() else " ", text)


def scan(message: str) -> PatternReport:
    text = normalise(message)
    hard = tuple(Hit(c, n) for c, n, rx in UNMISTAKABLE if rx.search(text))
    soft = tuple(Hit(c, n) for c, n, rx in SIGNALS if rx.search(text))
    return PatternReport(hard, soft)
