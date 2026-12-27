"""The sentence of a record that says most about a question, and a short quote around it.

A record a hook saved is about 2,000 characters of conversation, in which one sentence answers
and the rest is around it. When some sentence of the matches holds nearly all of the question,
the question was a direct one ("orders export column delimiter"), and a page of short quotes,
each around its record's own best sentence, holds more different facts and costs less to read
than a page of long ones. When none does, nothing says which sentence answers, and the caller
keeps its longer quotes. So it does when nearly every match has such a sentence: the question
then names a subject they all speak of ("the orders export"), not a fact, and no sentence stands
out; and when few records match, which all fit a page of long ones.

Everything here reads one text and numbers that say how much of the question each sentence
holds (`domain.lexicon.Scorer.shares`: the question's words, the rare ones counting more). No
rule knows any phrase. A quote is one contiguous span of the text, so `fetch` returns exactly
its bytes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from memoryking.domain.passages import sentence_ends

DIRECT_PPM = 800_000  # share of the question one sentence holds from which it is a direct one
COMMON = 0.9  # share of the matches with such a sentence above which it names only a subject
CROWD = 16  # matches a page of long quotes holds; more than these compete for its places
SHORT_BYTES = 160  # a quote around the best sentence, unless that sentence is longer
WIDE_BYTES = 600  # the same for the best matches
WIDE_KEPT = 2  # best matches quoted at that length
WEAK = 0.67  # share of the best sentence's own share below which a record is a weak match
LEAST = 20  # records a page of short quotes holds before weak ones at its end are left out
CUT, SPEAKER = "excerpt_cut", "excerpt_speaker"  # keys of a quote: text left out before/after
SAME_WORDS = 8  # different words a sentence needs to stand for the same one in another record

# A line break ends a sentence unless the next line goes on in lower case or with a number that
# is not a list's: text wrapped over two lines is one sentence.
_LINE = re.compile(r"\n(?=[^\S\n]*(?:\n|[^\sa-z\d]|\d+[.)]\s))")
_BLANK = re.compile(r"\n[^\S\n]*\n")
_TURN = re.compile(r"^(User|Assistant|Tool error): ", re.MULTILINE)


def normal(text: str) -> str:
    """Case and white space folded, as `domain.duplicates.Shape.normalized`."""
    return " ".join(text.casefold().split())


def sentences(text: str) -> list[tuple[int, int]]:
    """The sentences of a text as character spans, without the white space between them."""
    marks = sorted({*sentence_ends(text), *(m.end() for m in _LINE.finditer(text))})
    spans = []
    for a, b in zip([0, *marks], [*marks, len(text)], strict=True):
        piece = text[a:b]
        if piece.strip():
            spans.append((a + len(piece) - len(piece.lstrip()), a + len(piece.rstrip())))
    return spans


def _announces(sentence: str) -> bool:
    """A question, or a line that ends in a colon: what it is about is said after it."""
    return sentence.rstrip("\"')]*_").endswith(("?", ":"))


class Told:
    """One record's sentences and how much of the question each holds, read when first asked
    for: most records of a request are never quoted."""

    def __init__(
        self, text: str, shares: Callable[[list[str]], list[int]], conversation: bool = False
    ):
        self.text, self._shares, self._conversation = text, shares, conversation
        self._read: tuple[list[tuple[int, int]], list[int]] | None = None

    def _parts(self) -> tuple[list[tuple[int, int]], list[int]]:
        if self._read is None:
            spans = sentences(self.text)
            self._read = spans, self._shares([self.text[a:b] for a, b in spans])
        return self._read

    @property
    def best(self) -> int:
        """How much of the question the best sentence holds, in millionths."""
        return max(self._parts()[1], default=0)

    def said(self) -> list[str]:
        """The sentences that hold the most of the question, normalised; none when no sentence
        holds any of it."""
        spans, shares = self._parts()
        top = self.best
        return [
            normal(self.text[a:b])
            for (a, b), share in zip(spans, shares, strict=True)
            if share == top and top
        ]

    def statement(self) -> str | None:
        """The one sentence that holds the most of the question, normalised, when it says
        something by itself: long enough, and neither a question nor an announcement. Two
        records with the same one say the same about what was asked."""
        said = self.said()
        if len(said) != 1 or _announces(said[0]) or len(set(said[0].split())) < SAME_WORDS:
            return None
        return said[0]

    def _best_index(self) -> int:
        spans, shares = self._parts()
        return max(
            range(len(spans)),
            key=lambda i: (shares[i], not _announces(self.text[slice(*spans[i])]), -i),
        )

    def asks(self) -> bool:
        """Whether the best sentence only announces what answers it."""
        return bool(self._parts()[0]) and _announces(
            self.text[slice(*self._parts()[0][self._best_index()])]
        )

    def quote(self, limit: int) -> dict[str, Any]:
        """The best sentence whole and what stands beside it, within `limit` bytes, as a text
        and byte range; a longer sentence stands alone. A text that fits is quoted whole.

        What precedes it in its own paragraph comes first (who said it, and what it refers back
        to), then on each step the neighbour that holds more of the question, the one that
        follows on a tie. A question or an announcement is followed by what comes after it
        first. In a `conversation` a quote that starts inside a turn names its speaker."""
        text = self.text
        spans, shares = self._parts()
        if not spans or len(text.encode()) <= limit:
            size = len(text.encode())
            return {"text": text, "excerpt_start_byte": 0, "excerpt_end_byte": size}
        low = high = self._best_index()
        onward = self.asks()

        def fits(a: int, b: int) -> bool:
            return len(text[spans[a][0] : spans[b][1]].encode()) <= limit

        while (
            not onward
            and low > 0
            and not _BLANK.search(text, spans[low - 1][1], spans[low][0])
            and fits(low - 1, high)
        ):
            low -= 1
        while True:
            sides = []
            if low > 0 and fits(low - 1, high):
                sides.append((shares[low - 1], 0))
            if high + 1 < len(spans) and fits(low, high + 1):
                sides.append((shares[high + 1], 1))
            if not sides:
                break
            if (onward and sides[-1][1]) or max(sides)[1]:
                high += 1
            else:
                low -= 1
        first, last = spans[low][0], spans[high][1]
        start = len(text[:first].encode())
        found: dict[str, Any] = {
            "text": text[first:last],
            "excerpt_start_byte": start,
            "excerpt_end_byte": start + len(text[first:last].encode()),
            CUT: [bool(text[:first].strip()), bool(text[last:].strip())],
        }
        if self._conversation and not _TURN.match(text, first):
            turns = _TURN.findall(text[:first])
            if turns:
                found[SPEAKER] = turns[-1]
        return found
