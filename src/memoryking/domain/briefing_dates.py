"""A short section of dates and counts for a text briefing, built from the records it shows.

A text briefing lists records by relevance and the arithmetic over them is left to the reader:
which of two events came first, how many days lie between them, in how many sessions a thing
was mentioned. When the wording of the question asks for that, the briefing adds one section
after the items, with no model and nothing from the store beyond the items already rendered.

The wording rule (the question alone, case ignored):

* `dates`: the question asks about order, a date or a duration: `how many|long` followed within a
  few words by days, weeks, months or years; `how long have|had|has`; `when did|was|were`;
  `what date|day|month|year`; `in what order`; `the order of`; `which|who|what ... first|earlier|
  later|most recently`; `which ... before|after`; `before or after`; `how much earlier|later`;
  `chronological`; and a date given relative to the day it is asked (`two weeks ago`, `last
  week`, `last Tuesday`). A time of day (`what time`), a length of time that is not a distance
  between dates (`how long is the drive`, `how many hours`) are not.
* `counts`: the question asks for a count or a total (`domain.breadth.wants_breadth`).

A question that matches both is a `counts` question ("how many days did I spend ... in total"
asks for a total over records): "how many days between" is arithmetic over two dates, which
`wants_breadth` leaves out, so it is a `dates` question.

The section states no answer and quotes nothing but the question's own words. It holds at most
`CEILING` characters and is left out when it would hold nothing to set out.

* `dates`: the shown observations in date order, oldest first, one line per day (records of one
  day share a line, which names their items), with the weekday, the days from the line above and
  the days to the briefing's own date (the `as_of` instant when the question names one, else
  the moment it was asked). Fewer than two dated records: no section.
* `counts`: the distinct sessions among the shown observations that hold a statement with the
  words of the question, in date order, each with its date and the first item that holds such a
  statement, and their number. The store has no session identity, so a session is what it can
  tell: records of one source observed on one day (the two records the save hooks keep of a
  session, `<host>-session` and `user-<host>`, are one source). It is a count of occasions that mention the
  thing, never of the things.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from memoryking.domain.breadth import wants_breadth
from memoryking.domain.briefing import FURTHER
from memoryking.domain.lexicon import STOP, analyze

RULE = "dates-and-counts-v1"
CEILING = 1200  # characters of the section, headings included, fixed
MAX_LINES = 14  # lines listed; a longer list keeps the best ranked days and says so

_UNIT = r"(?:days?|weeks?|months?|years?)"
_AGO = r"(?:an?|\d+|one|two|three|four|five|six|seven|eight|nine|ten|few|several)"
DATES = re.compile(
    rf"\bhow (?:many|long)\b(?:\W+\w+){{0,3}}?\W+{_UNIT}\b"
    r"|\bhow long (?:have|had|has|ago)\b"
    r"|\bwhen (?:did|was|were|is|do|does|will)\b"
    r"|\bwhat (?:date|day|month|year)\b"
    r"|\bin what order\b|\border (?:of|in which)\b|\bchronolog"
    r"|\b(?:which|who|what)\b[^?.]{0,80}?\b(?:first|earlier|earliest|later|latest|most recent(?:ly)?)\b"
    r"|\bwhich\b[^?.]{0,60}?\b(?:before|after)\b"
    r"|\bbefore or after\b|\bhow much (?:earlier|later|sooner)\b"
    rf"|\b{_AGO}\s+{_UNIT}\s+ago\b"
    r"|\blast (?:week|weekend|month|year|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b",
    re.IGNORECASE,
)
# Words of a question that ask for the arithmetic and say nothing of the thing.
ASKING = frozenset(
    "many much total number amount altogether combined different times time overall count".split()
)


def rule(query: str) -> str | None:
    """`dates`, `counts` or None: which section the wording of the question asks for."""
    if wants_breadth(query):
        return "counts"
    if DATES.search(query):
        return "dates"
    return None


def _day(ms: int) -> int:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).toordinal()


def _label(ordinal: int) -> str:
    return datetime.fromordinal(ordinal).strftime("%a %Y-%m-%d")


def _numbered(shown: list[tuple[int, dict[str, Any]]]) -> list[tuple[int, int, dict[str, Any]]]:
    """(item number, day, item) for each shown observation that is dated, one place a record."""
    seen: set[str] = set()
    result = []
    for number, item in shown:
        observed = item.get("observed_at_ms")
        if (
            item.get("authority") != "observed_episode"
            or not isinstance(observed, int)
            or observed <= 0
            or item.get("selection_reason") == FURTHER
            or str(item.get("reference")) in seen
        ):
            continue
        seen.add(str(item.get("reference")))
        result.append((number, _day(observed), item))
    return result


def _fit(head: list[str], lines: list[str], tail: list[str]) -> list[str] | None:
    """The section within CEILING: lines are dropped from the end of `lines` until it fits."""
    keep = lines[:MAX_LINES]
    while keep:
        text = "\n".join([*head, *keep, *tail])
        if len(text) <= CEILING:
            return [*head, *keep, *tail]
        keep.pop()
    return None


def dated(shown: list[tuple[int, dict[str, Any]]], reference_ms: int) -> list[str]:
    """The `dates` section: one line a day, oldest first (see the module note)."""
    records = _numbered(shown)
    days: dict[int, list[int]] = {}
    for number, day, _ in records:
        days.setdefault(day, []).append(number)
    if len(records) < 2:
        return []
    now = _day(reference_ms)  # the date of the briefing
    total = len(days)
    if total > MAX_LINES:  # the days of the best ranked items
        best = sorted(days, key=lambda d: min(days[d]))[:MAX_LINES]
        days = {d: days[d] for d in best}
    order = sorted(days)

    def line(index: int, day: int) -> str:
        items = ", ".join(f"g{n}" for n in sorted(days[day])[:4])
        if len(days[day]) > 4:
            items += ", ..."
        since = "start" if index == 0 else f"+{day - order[index - 1]} d prev"
        gap = now - day
        to = f"{gap} d to ref" if gap >= 0 else f"{-gap} d after ref"
        return f"- {_label(day)} · {items} · {since} · {to}"

    note = (
        "_Observation days (UTC), oldest first. `prev`: days from the line above; `ref`: days to"
        f" the briefing's date, {_label(now)}."
        + (
            f" {len(order)} of {total} days, from the best ranked items."
            if total > MAX_LINES
            else ""
        )
        + " No answer is given._"
    )
    fitted = _fit(
        ["## Dates and gaps (from the items above)", "", note],
        [line(i, d) for i, d in enumerate(order)],
        [],
    )
    return fitted or []


def keys(query: str) -> list[str]:
    """The words of the question that name the thing: its stems, in order, without stop words
    and the words that ask for a count."""
    found: dict[str, str] = {}
    for token, stemmed in analyze(query):
        if token in STOP or token in ASKING or len(token) < 3:
            continue
        found.setdefault(stemmed or token, token)
    return list(found.values())


def origin(source: str) -> str:
    """The host a source names. The save hooks keep a session as two records, under
    `<host>-session` and `user-<host>`, which are one session here."""
    source = source.removeprefix("user-")
    return source.removesuffix("-session")


def _needed(count: int) -> int:
    return count if count < 2 else max(2, -(-count // 2))


def _matches(text: str, wanted: set[str]) -> bool:
    """Whether one statement of `text` (a sentence or a line) holds enough of the words."""
    need = _needed(len(wanted))
    for statement in re.split(r"(?<=[.!?])\s+|\n+", text):
        held = {s or t for t, s in analyze(statement)} & wanted
        if len(held) >= need:
            return True
    return False


def counted(query: str, shown: list[tuple[int, dict[str, Any]]]) -> list[str]:
    """The `counts` section: the sessions that mention the question's words (see the note)."""
    words = keys(query)
    if not words:
        return []
    wanted = {s or t for t, s in analyze(" ".join(words))}
    sessions: dict[tuple[str, int], int] = {}
    # Every shown passage counts (a further passage of a record is a passage of its session);
    # the item named is the lowest-numbered one that holds such a statement.
    for number, item in shown:
        observed = item.get("observed_at_ms")
        if (
            item.get("authority") != "observed_episode"
            or not isinstance(observed, int)
            or observed <= 0
            or not _matches(str(item.get("text", "")), wanted)
        ):
            continue
        key = (origin(str(item.get("source", ""))), _day(observed))
        sessions[key] = min(number, sessions.get(key, number))
    if not sessions:
        return []
    ordered = sorted(sessions.items(), key=lambda kv: (kv[0][1], kv[1]))
    listed = [f"- {_label(day)} · g{number}" for (_, day), number in ordered]
    note = (
        "_Sessions (one source, one day) that hold a statement with the words"  # see `origin`
        f" {', '.join(f'`{w}`' for w in words[:6])}, oldest first. This counts sessions that"
        " mention it, not how many things there are; no answer is given._"
    )
    closing = f"Sessions that mention it: {len(ordered)}" + (
        f" (the first {min(len(ordered), MAX_LINES)} listed)" if len(ordered) > MAX_LINES else ""
    )
    fitted = _fit(
        ["## Sessions that mention it (from the items above)", "", note], listed, ["", closing]
    )
    return fitted or []


def section(
    query: str, shown: list[tuple[int, dict[str, Any]]], reference_ms: int
) -> tuple[str | None, list[str]]:
    """(the rule that applied, the lines of the section); no lines when there is nothing to set out."""
    kind = rule(query)
    if kind == "dates":
        return kind, dated(shown, reference_ms)
    if kind == "counts":
        return kind, counted(query, shown)
    return kind, []


HEADINGS = {
    "## Dates and gaps (from the items above)": "dates",
    "## Sessions that mention it (from the items above)": "counts",
}


def section_trace(text: str) -> dict[str, Any] | None:
    """What the receipt says of a rendered text: the rule and which section it added, or None.

    Read from the text itself, so the trace and the delivered bytes cannot disagree; the
    section is a function of the packet and the question, so a replay returns the same bytes."""
    for line in text.splitlines():
        if line in HEADINGS:
            return {"rule": RULE, "section": HEADINGS[line]}
    return None
