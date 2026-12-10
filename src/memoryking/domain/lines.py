"""How the line search matches and shows a line, shared by the search (`adapters/line_search.py`)
and by the prompt hook, which picks lines from it (`host_hooks.prompt_lines`). Pure functions of
text: no store, no vocabulary."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any


def fold(term: str) -> str:
    """A word or phrase compared without case, its runs of spaces made one space."""
    return " ".join(term.casefold().split())


def pattern(term: str) -> re.Pattern[str]:
    """What a word or phrase of the request matches on a casefolded line: the literal text, its
    spaces any run of spaces, starting at the start of a word when it starts with a letter or
    digit (a letter or digit must not come before it)."""
    folded = fold(term)
    body = r"\s+".join(re.escape(part) for part in folded.split(" "))
    lead = r"(?<![^\W_])" if folded[:1].isalnum() else ""
    return re.compile(lead + body)


def fence(text: str) -> str:
    """A Markdown fence longer than any run of backticks in `text`, so the text cannot close it."""
    return "`" * max(3, max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)


def day_of(ms: Any) -> str:
    """The UTC day of a Unix-millisecond time, or `unknown day`."""
    if not isinstance(ms, int) or ms <= 0:
        return "unknown day"
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")
