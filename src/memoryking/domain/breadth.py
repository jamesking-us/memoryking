"""Questions that ask for a count or a total, which are answered by many records, not one.

"How many pieces of jewelry did I acquire in the last two months?" is answered by a few short
statements from different sessions, none of them the best match for the question. A text briefing
for such a question spends its budget on breadth: a long record is first quoted briefly, so more
records, and more sessions, fit before any is widened.

A stated rule on the wording of the question alone: no model, nothing read from the store.
`wants_breadth` is true when the question asks `how many` (unless the next word is a unit of time:
"how many days between" is date arithmetic over two records, not a count of records) or asks for
a total (`in total`, `altogether`, `combined`, `total number`, `total amount`, `total cost`,
`how much in all`). Anything else, a question that names no such wording included, is unchanged.
"""

from __future__ import annotations

import re

COUNTING = re.compile(
    r"\bhow many\b(?!\s+(?:days|weeks|months|years|hours|minutes)\b)"
    r"|\b(?:in total|altogether|combined|total (?:number|amount|cost|of)|how much (?:in all|in total))\b",
    re.IGNORECASE,
)


def wants_breadth(query: str) -> bool:
    """Whether the question asks for a count or a total (see the module note)."""
    return COUNTING.search(query) is not None
