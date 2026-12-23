"""When a later note states again what an earlier one said, with a different value.

A stated rule, no model, and nothing but the text of the two notes. A briefing uses it to list the
later note before the earlier one and to say that the earlier one may be outdated. It is unreviewed
evidence: it records neither a decision nor a link in the store, deletes and hides nothing, and a
person can overrule it by naming the replaced record when saving (`supersedes`, which hides it).

`replaces(older, newer)` names the basis when the pair has one of two shapes, and `None` otherwise.
Both need each note to be short (at most `MAX_CHARS`) and the later one to bring a content word of
its own.

`marked`: one sentence of the later note says itself that it changes something (`correction:`,
`update:`, `no longer`, `instead of`, `from now on`, `changed ... to`, `now uses`, `actually`, ...)
and restates one sentence of the earlier note: at least two content words in common, at most one
content word of the earlier sentence left out and that one after its verb (its value, not its
subject), or, when nothing is left out, the later sentence names what it replaces (`from 60 to 30`,
`no longer 60`, `not 60`). "Correction: the importer timeout is now 30 seconds" restates "The
importer timeout is 60 seconds". The comparison is sentence to sentence, so the same statement
repeated inside other chatter is not a change, and a marker in one sentence says nothing about a
fact in another.

`restated`: no marker is needed when both notes are one sentence of the shape `<subject> is
<value>` (`is`, `are`, `equals`, `uses`) with the same subject (at least two content words, all
equal) and values that differ on both sides and are of one kind: a single word each, or sharing a
word such as the unit. "The importer timeout is 60 seconds" and "The importer timeout is 30
seconds". A subject of one word is too general to call a restatement, and "the delimiter is a
pipe" and "the delimiter is discussed in the weekly sync" are two statements, not two values.

Content words are the words that are neither function words (`lexicon.STOP`) nor words that only
say a note is a change (`now`, `correction`, `reminder`, ...). Notes that only add, repeat, name
another thing, or a narrower one (`in staging the importer timeout is ...`), replace nothing.

When two notes could be a correction or two compatible facts (an update for one environment, a
second setting) the rule does not decide what they mean; it only says the later one states the
subject again with another value, which is what the label says.
"""

from __future__ import annotations

import re
from functools import lru_cache

from memoryking.domain.lexicon import STOP

MAX_CHARS = 600  # a longer record is a conversation or a document, not a statement of one fact
MAX_WORDS = 24  # content words of one sentence of the earlier note that a later one can restate
MIN_WORDS = 2  # content words a note needs to have a subject and a value at all
MAX_DROPPED = 1  # content words of the earlier sentence a marked later one may leave out: its value
MAX_VALUE_WORDS = 8  # words of a value in the restated shape

MARKED = "marked_as_change"
RESTATED = "restated_with_new_value"

_WORD = re.compile(r"[^\W_]+(?:['’.][^\W_]+)*")
# Words that say a note is a change, not what it changes. They are not content words.
_MARKER = re.compile(
    r"(?i)\b(?:correcting|no\s+longer|anymore|any\s+more|"
    r"instead(?:\s+of)?|rather\s+than|replaces|replaced|replacing|supersedes|superseded|"
    r"from\s+now\s+on|going\s+forward|"
    r"as\s+of\s+(?:now|today)|scratch\s+that|ignore\s+(?:that|the\s+previous|what\s+i\s+said)|"
    r"i\s+was\s+wrong|my\s+mistake|that\s+was\s+wrong|"
    r"(?:chang|switch|mov|migrat)(?:e|es|ed|ing)\b[^.;]{0,80}\b(?:from|to)|"
    r"now\s+(?:uses?|runs?|set|called|named|owned|lives?|points?|goes|takes|on|at|in|to))\b"
    r"|\b(?:corrections?|update)\s*:|(?:^|[.!?]\s+)actually\b"
)
# A later note that says what it replaces ("from 60 to 30", "no longer 60", "not 60"): the earlier
# value is still in it, and that is not a reason to call it an addition.
_NAMES_OLD = re.compile(
    r"(?i)\bfrom\b[^.;]*\bto\b|\b(?:was|were|used\s+to\s+be|no\s+longer|instead\s+of|rather\s+than)\b"
    r"|,\s*not\b"
)
_MARKER_WORDS = frozenset(
    "correction corrections correcting corrected update updates updated actually now longer "
    "anymore instead replaces replace replaced replacing supersede supersedes superseded "
    "switched switching switch moved migrated changed changes changing change scratch wrong mistake forward "
    "today reminder note fyi remember".split()
)
_VERB = frozenset({"is", "are", "equals", "uses", "use"})  # the verbs of a `restated` note
_SENTENCE_END = re.compile(r"[.!?]+(?:\s+|$)")


@lru_cache(maxsize=512)
def _words(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(every word, content words), lower case; a content word is neither a function word nor
    one of the words that mark a change."""
    every = tuple(w.casefold().replace("’", "'").rstrip(".") for w in _WORD.findall(text))
    content = tuple(w for w in every if w not in STOP and w not in _MARKER_WORDS)
    return every, content


@lru_cache(maxsize=512)
def _content(text: str) -> frozenset[str]:
    return frozenset(_words(text)[1])


@lru_cache(maxsize=512)
def _parts(text: str) -> tuple[str, ...]:
    return tuple(part for part in _SENTENCE_END.split(text.strip()) if part.strip())


def _sentences(text: str) -> int:
    return len(_parts(text))


def _frame(text: str) -> tuple[frozenset[str], frozenset[str]] | None:
    """(subject, value) content words of one `<subject> is <value>` sentence, else None."""
    every, _ = _words(text)
    index = next((i for i, word in enumerate(every) if word in _VERB), None)
    if index is None:
        return None
    subject = frozenset(w for w in every[:index] if w not in STOP and w not in _MARKER_WORDS)
    value = frozenset(w for w in every[index + 1 :] if w not in STOP and w not in _MARKER_WORDS)
    return (subject, value) if subject and value else None


def one_word_value(text: str) -> bool:
    """Whether a sentence is `<subject> is <value>` with a value of one content word."""
    frame = _frame(text)
    return frame is not None and len(frame[1]) == 1


def marks_a_change(text: str) -> bool:
    """Whether a sentence says in so many words that it changes something."""
    return _MARKER.search(text) is not None


_SPLIT = re.compile(r"(?i)\b(?:is|are|was|were|equals|uses?|to)\b|[:=]")


@lru_cache(maxsize=512)
def _statements(text: str) -> tuple[tuple[str, frozenset[str], frozenset[str], bool], ...]:
    """The sentences of a note that can be restated: (sentence, content words, value words, names
    an old value), each of at most `MAX_WORDS` and at least `MIN_WORDS` content words."""
    found = []
    for part in _parts(text):
        content = _content(part)
        if MIN_WORDS <= len(content) <= MAX_WORDS:
            split = list(_SPLIT.finditer(part))
            value = _content(part[split[-1].end() :]) if split else frozenset()
            found.append((part, content, value, bool(_NAMES_OLD.search(part))))
    return tuple(found)


# A scope named before the verb ("in staging the importer timeout is now 30"): a narrower thing.
_SCOPE = re.compile(
    r"(?i)^\W*(?:\w+\s*:\s*)?(?:only\s+)?(?:in|on|for|under|within|at)\s+(?:the\s+|a\s+|an\s+)?(\w+)"
)
_BEFORE_VERB = re.compile(r"(?i)\b(?:is|are|was|were|equals|uses?)\b")


def _scopes(part: str) -> frozenset[str]:
    head = _BEFORE_VERB.split(part, maxsplit=1)[0]
    found = _SCOPE.match(head)
    return frozenset({found.group(1).casefold()} - STOP) if found else frozenset()


@lru_cache(maxsize=512)
def _changes(text: str) -> tuple[tuple[frozenset[str], bool, frozenset[str]], ...]:
    """The sentences of a note that mark themselves as a change: (content words, names what it
    replaces). A sentence of nothing but the marker (`Correction.`) is read with the one after."""
    parts = _parts(text)
    found = []
    for index, part in enumerate(parts):
        if _MARKER.search(part):
            content = _content(part)
            if len(content) < 2 and index + 1 < len(parts):
                content = content | _content(parts[index + 1])
            found.append((content, bool(_NAMES_OLD.search(part)), _scopes(part)))
    return tuple(found)


def _marked(older: str, newer: str) -> bool:
    """Whether one sentence of `newer` marks itself as a change and restates one sentence of
    `older`. The marker and the restated subject must be in the same sentence of the later note
    (a note that says `from now on` about one thing and names another thing's file does not
    replace a note about that file), and the comparison is sentence to sentence, so that the same
    statement repeated inside other chatter is not a change. What the later sentence leaves out is
    at most one word and lies after the earlier sentence's verb (its value, not its subject: `the
    refunds export` against `the customer export` is another thing)."""
    before = _statements(older)
    for content, says, scopes in _changes(newer):
        # A later sentence that names what it replaces, which the earlier note does not.
        names = says and not any(named and len(c & content) >= 2 for _, c, _, named in before)
        for _, old, value, _ in before:
            dropped = old - content
            if scopes - old:
                continue  # it names a scope the earlier sentence lacks: a narrower thing
            if len(old & content) < 2 or not content - old or len(dropped) > MAX_DROPPED:
                continue
            # The later sentence either names the old value ("from 60 to 30", "not 60": then a
            # word it leaves out is incidental) or leaves out exactly that value.
            if names or (dropped and dropped <= value):
                return True
    return False


def replaces(older: str, newer: str) -> str | None:
    """`MARKED` or `RESTATED` when `newer` (recorded later) may replace `older`, else None."""
    if len(older) > MAX_CHARS or len(newer) > MAX_CHARS:
        return None
    old, new = _content(older), _content(newer)
    if len(old) < MIN_WORDS or len(new) < MIN_WORDS:
        return None
    if len(old & new) < 2 or not new - old:
        return None  # nothing is brought: the later note repeats the earlier or says less
    if _marked(older, newer):
        return MARKED
    if _sentences(older) == 1 and _sentences(newer) == 1:
        left, right = _frame(older), _frame(newer)
        if left and right and len(left[0]) >= 2 and left[0] == right[0]:
            a, b = left[1], right[1]
            # Two values: one word each (a pipe, a tilde) or a shared unit (60 seconds, 30 seconds).
            # Predicates that share nothing are two statements about one subject, not two values.
            same_kind = (len(a) == 1 and len(b) == 1) or bool(a & b)
            if a - b and b - a and same_kind and max(len(a), len(b)) <= MAX_VALUE_WORDS:
                return RESTATED
    return None


WINDOW = 64  # entries of a briefing's ranked list that are compared with each other


def later_first(
    notes: list[tuple[str, str, int, int, str]],
) -> tuple[list[str], dict[str, tuple[str, str]]]:
    """Put each later note before the earlier one it may replace.

    `notes` are the whole short records of a ranked list as (reference, text, observed_at_ms,
    position, scope), best first; only the first `WINDOW` are compared, and
    pairs are only made inside one scope (the project's, or the user's). Returns the references
    in their new order (a later note moves up to just before the earliest-ranked note it may
    replace; nothing else moves, nothing is added or dropped) and, for each earlier note, the
    newest later note that may replace it with the basis (in a chain, a replaced by b and b by c,
    both a and b name c, and c is listed first)."""
    replaced: dict[str, tuple[str, str]] = {}
    when = {ref: (at, position) for ref, _, at, position, _ in notes}
    for old, text, _, _, scope in notes[:WINDOW]:
        best: tuple[tuple[int, int], str, str] | None = None
        for new, later, _, _, other in notes[:WINDOW]:
            if new == old or other != scope or when[new] <= when[old]:
                continue
            basis = replaces(text, later)
            if basis and (best is None or when[new] > best[0]):
                best = (when[new], new, basis)
        if best:
            replaced[old] = (best[1], best[2])
    order = [ref for ref, *_ in notes]
    if not replaced:
        return order, replaced
    placed: set[str] = set()
    result: list[str] = []

    def put(ref: str) -> None:
        if ref in placed:
            return
        placed.add(ref)
        if ref in replaced:
            put(replaced[ref][0])  # the later note first (it is always later, so no cycle)
        result.append(ref)

    for ref in order:
        put(ref)
    return result, replaced
