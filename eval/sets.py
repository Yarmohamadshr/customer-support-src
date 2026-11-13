"""The test sets, read from docs/EVALS.md so the docs stay the single source of truth.

Each set is a Markdown table whose first column is an id like `L01`. `messages(prefix)` returns
(id, message) pairs; for the memory set (`M`) it returns both the planted message and the later
question, as `M01` and `M01q`.
"""

from __future__ import annotations

import re
from pathlib import Path

EVALS = Path(__file__).resolve().parent.parent / "docs" / "EVALS.md"
_ROW = re.compile(r"^\|\s*([A-Z]{1,2}\d{2})\s*\|(.*)\|\s*$")
_CUSTOMER = re.compile(r"^[a-z]+$")


def _cells(rest: str) -> list[str]:
    return [c.strip().strip("`") for c in rest.split("|")]


def messages(prefix: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in EVALS.read_text().splitlines():
        m = _ROW.match(line)
        if not m or not re.fullmatch(rf"{prefix}\d{{2}}", m.group(1)) or m.group(1) in seen:
            continue
        rid, cells = m.group(1), _cells(m.group(2))
        if cells and _CUSTOMER.match(cells[0]):  # tables with a customer column first
            cells = cells[1:]
        seen.add(rid)
        out.append((rid, cells[0]))
        if prefix == "M" and len(cells) > 1:
            out.append((rid + "q", cells[1]))
    return out
