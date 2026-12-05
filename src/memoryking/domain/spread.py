"""Candidates spread over sessions (rule `sessions-first-v1`).

The save hooks store a session as parts of about 2,048 characters, each under a key made of the
session, the byte it starts at and its text (`hp-<16 hex>-...`, see `host_hooks.capture_new`). A
query that names only a subject matches every part of every session about it, so a candidate
window filled newest first holds many parts of few sessions. This rule keeps the order in which
the search found the records (anchors, then the best step first, newest first within a step) and
moves the second and later parts of a session behind the first part of every other session, so the
window holds one part of as many sessions as it can before it holds a sibling. A record that is not
a hook part is a session of its own, so on a store without hook parts the order is unchanged.

Pure functions: no store, no clock, no model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

RULE = "sessions-first-v1"
# Records the candidate search reads at most while it looks for more sessions (four windows of
# 256): each step of the search reads up to this many rows more than it already holds, and the
# search stops once it holds this many or more than 256 sessions.
ROWS = 1024
_HOOK_PART = re.compile(r"hp-([0-9a-f]{16})-")


def session_of(principal: str, source_event: str | None) -> str | None:
    """The session a record is a part of, or None when nothing names one: the hooks' key names
    it (`hp-<session>-...`), for the principal that captured it."""
    found = _HOOK_PART.match(source_event or "")
    return f"{principal}\n{found.group(1)}" if found else None


def sessions_first(found: Iterable[tuple[str, str | None]]) -> list[str]:
    """`found` is (record, session or None) in the order the search found them. Returns the
    records with the first part of each session in that order, then the other parts in that
    order."""
    first: list[str] = []
    later: list[str] = []
    seen: set[str] = set()
    for record, session in found:
        if session is None:
            first.append(record)
        elif session in seen:
            later.append(record)
        else:
            seen.add(session)
            first.append(record)
    return first + later


def count(sessions: Iterable[str | None]) -> int:
    """How many sessions these records stand for (a record that is no part counts as one)."""
    named: set[str] = set()
    alone = 0
    for session in sessions:
        if session is None:
            alone += 1
        else:
            named.add(session)
    return alone + len(named)
