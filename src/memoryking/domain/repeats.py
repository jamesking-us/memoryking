"""What a note that is being saved repeats, and what it gives another value for.

A stated rule, no model, and nothing but the text of two notes; used once, when an agent saves a
note, to name earlier records in the reply (`adapters/repeats.py` finds them). It decides nothing:
both notes stay as they are, and the agent chooses whether the older one is out of date.

`compare(new, old)` gives `REPEAT`, `CHANGED` or `None`, with the sentence of the older note that
it rests on.

`CHANGED`: a sentence of each note is about the same thing and holds another value of the same
kind. A value is a number (with its unit, when it has one), a version, a clock time, an amount in
words up to twelve, a weekday, an identifier or path, a quoted text, or on/off. The thing is the
rest of the sentence, up to the clause that says why or when (`after ...`, `because ...`): its
words by stem, without function words, words that only say something was set or changed, and
units. Every word of the older sentence's thing must be in the newer one's (one may be missing
when it has five or more), with three words in common, or two when the two things are the same
words. These are not another value: a sentence about another environment (staging, production) or
the opposite (`not`); a count of what one piece of work did (`added 3 tests`, `failed twice`);
numbers that name something (`PR 12`, `run 3`, a date, a ticket); and an older sentence that
already gives the new value. A note that says itself that it corrects the other
(`domain.restatement`, `marked`), and two notes `<subject> is <word>` with the same subject and
another word, count as well.

`REPEAT`: the notes are the same text without case, spacing and end punctuation, or at least
`COVERED` of the newer note's words are in sentences that the older note also holds: the same
stems in the same order but for a fifth of them (or two more), where only one of the two has words
of its own, with the same numbers and the same negations. The older note may say more.

Both rules prefer silence: a repeat in other words, or a value in a sentence that names its
subject differently, is not found here."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property, lru_cache

from memoryking.domain.anchors import extract
from memoryking.domain.duplicates import NEGATIONS
from memoryking.domain.lexicon import STEM_MARK, STOP, analyze
from memoryking.domain.restatement import MARKED, marks_a_change, one_word_value, replaces

REPEAT = "repeat"
CHANGED = "changed_value"

COVERED = 0.5  # share of the newer note's words in sentences the older one also holds
SAME = 0.8  # share of two sentences' words that must be common for them to be the same
MIN_WORDS = 4  # words a sentence needs before a nearly equal one counts as the same
ADDED = 2  # words one of two equal sentences may have besides the other's
MAX_EXTRA = 5  # words the newer sentence's thing may have that the older one's has not
MAX_CHARS = 16384  # of each note: the rest of a longer one is not compared sentence by sentence
SEARCHED = 3  # sentences the word index is asked for: the first with a value, and the longest
MAX_STATEMENTS = 12  # sentences of the newer note, the first ones, looked at for a value

_SENTENCE_END = re.compile(r"[.!?\n]\s+|\n")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
_LEAD = re.compile(
    r"^(?:[-*+]\s+|\d+[.)]\s+|#+\s*)?(?:(?:decision|note|fact|update|correction|reminder|fyi|"
    r"from the user|user|finding|result)\s*:\s*)*",
    re.IGNORECASE,
)
# Where the part of a sentence that states the value ends: what follows says why, when or besides.
_CUT = re.compile(
    r"\s*[;(\u2014]\s*|,\s+|\s+(?:-|after|because|since|so|as|when|while|until|before|unless|which|"
    r"where|but|instead|rather|down|up|for now|to match|to avoid|to make|once|if|and)\s+",
    re.IGNORECASE,
)
_FROM_TO = re.compile(r"\bfrom\s+\S+(?:\s+[a-z]+)?\s+to\b", re.IGNORECASE)

_UNITS = {
    "time": "ms millisecond milliseconds s sec secs second seconds min mins minute minutes h hr hrs "
    "hour hours day days week weeks month months year years",
    "size": "b byte bytes kb kib mb mib gb gib tb tib",
    "share": "% percent",
    "money": "$ usd eur gbp dollars euros",
}
_UNIT = {word: family for family, words in _UNITS.items() for word in words.split()}
_NUMBER_WORDS = {
    word: str(n)
    for n, word in enumerate(
        "two three four five six seven eight nine ten eleven twelve".split(), start=2
    )
}
_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_SWITCH = {
    "on": "on",
    "off": "off",
    "enabled": "on",
    "disabled": "off",
    "true": "on",
    "false": "off",
    "allowed": "on",
    "forbidden": "off",
    "required": "on",
    "optional": "off",
}
_NUMBER = re.compile(
    r"(?<![\w#./:-])(?P<money>[$€£])?(?P<number>v?\d+(?:[.,:]\d+)*)"
    r"(?:\s?(?P<unit>%|[a-zA-Z]+))?(?![\w/]*\d)(?![/-]\w)"
)
_DATE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?\b"
    r"|\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b(?!\s*:)",
    re.IGNORECASE,
)
_TICKET = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b|(?<!\w)#\d+\b")
# A number after one of these names a thing; it is no value of it.
_NAMING = re.compile(
    r"\b(?:pr|pull request|issue|ticket|run|attempt|build|job|line|lines|step|phase|part|page|"
    r"section|migration|commit|revision|round|sprint|case|test|shard|week|day|chapter|item|no|"
    r"number|rfc|adr|seed|stage|round)\s+#?$",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"`([^`\n]{1,80})`|\"([^\"\n]{1,80})\"|\u201c([^\u201d\n]{1,80})\u201d")
_WEEKDAY = re.compile(r"\b(" + "|".join(_DAYS) + r")s?\b", re.IGNORECASE)
_SWITCHED = re.compile(r"\b(" + "|".join(_SWITCH) + r")\b(?!\s+(?:the|a|an|by)\b)", re.IGNORECASE)
_WORDED = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\s+([a-z]+)\b", re.IGNORECASE)

# What one piece of work did is an event: the next one has its own count and replaces nothing.
_EVENT = re.compile(
    r"^(?:i\s+|we\s+)?(?:also\s+|then\s+|just\s+)?(?:add(?:ed)?|fix(?:ed)?|opened|closed|merged|ran|"
    r"rerun|reran|found|wrote|deleted|removed|reviewed|checked|tested|debugged|investigated|"
    r"refactored|rewrote|split|reverted|measured|profiled|benchmarked|incident|failed|passed|warning|error|traceback|next|todo)\b",
    re.IGNORECASE,
)
_TOOK = re.compile(r"\btook\b", re.IGNORECASE)
_COUNTED_WORK = frozenset(
    "test tests case cases file files error errors failure failures warning warnings commit commits "
    "issue issues ticket tickets comment comments bug bugs occurrence occurrences line "
    "lines passed failed skipped".split()
)
# "Failed 3 times" is what happened, "retried 3 times" a setting.
_HAPPENED = re.compile(
    r"\b(?:fail(?:s|ed)?|crash(?:es|ed)?|flak(?:es|ed)|happen(?:s|ed)|occurred|broke|seen|tried|"
    r"restarted|asked)\s+(?:again\s+|about\s+|already\s+)?$",
    re.IGNORECASE,
)
_ENVIRONMENTS = {
    "staging": "staging",
    "stage": "staging",
    "production": "production",
    "prod": "production",
    "live": "production",
    "development": "development",
    "dev": "development",
    "local": "development",
    "preview": "preview",
    "test": "test",
    "testing": "test",
    "ci": "ci",
    "sandbox": "sandbox",
    "beta": "beta",
}
# Words that say a value was given or changed, and words any setting has: not what the thing is.
_GENERIC = frozenset(
    "set sets setting raise raised lower lowered change changed move moved switch switched cut "
    "increase increased reduce reduced decrease decreased bump bumped extend extended shorten "
    "update updated rename renamed keep keeps kept runs use uses used make made happen "
    "happens allow allows allowed limit limits limited give gives go goes get gets now currently "
    "always still today again back work works exactly about around least most roughly value "
    "values size sizes amount default defaults new old stay stays pin pins pinned need needs take "
    "takes have has hold holds last lasts per each every correction decision actually longer "
    "listen listens behind store stored user said asked we team maximum minimum max min total "
    "raising lowering changing moving extending listening holding allowing applied applies given "
    "happened needed changes sent".split()
)


def _keys(text: str) -> list[str]:
    """The words of `text` as the index writes them (a marked stem, or the exact word)."""
    return [key for _, key in _pairs(text)]


def _pairs(text: str) -> list[tuple[str, str]]:
    return [
        (word, STEM_MARK + stem if stem is not None else word)
        for word, stem in analyze(text)
        if word not in STOP and (len(word) > 1 or word.isdigit())
    ]


@dataclass(frozen=True)
class Value:
    kind: str
    value: str
    unit: str | None = None  # the unit, or the stem of what is counted


@dataclass(frozen=True)
class Statement:
    """One value a sentence gives, and the words of what it is given for."""

    values: tuple[Value, ...]
    thing: frozenset[str]
    environments: frozenset[str]
    negated: frozenset[str]
    words: tuple[str, ...]  # the thing's words as the index holds them


@lru_cache(maxsize=4096)
def _canonical(number: str) -> str:
    number = number.casefold().removeprefix("v")
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", number):
        number = number.replace(",", "")
    if re.fullmatch(r"\d+\.\d*0+", number):
        number = number.rstrip("0").rstrip(".")
    return number


def _values(part: str) -> tuple[list[Value], str]:
    """(the values `part` gives, `part` without them and without what only names something)."""
    found: list[Value] = []
    rest = _TICKET.sub(" ", _DATE.sub(" ", part))

    def quoted(match: re.Match[str]) -> str:
        text = next(g for g in match.groups() if g is not None)
        found.append(Value("name", " ".join(text.casefold().split())))
        return " "

    rest = _QUOTED.sub(quoted, rest)
    for kind, anchor in extract(rest):
        if kind != "ticket":
            if kind != "path":  # where something is, not what it is
                found.append(Value("name", anchor.casefold()))
            rest = re.sub(re.escape(anchor), " ", rest, flags=re.IGNORECASE)

    def number(match: re.Match[str]) -> str:
        if _NAMING.search(match.string[: match.start()]):
            return " "
        text, unit = match["number"], (match["unit"] or "").casefold()
        if unit in _COUNTED_WORK or (
            unit in ("time", "times") and _HAPPENED.search(match.string[: match.start()])
        ):
            return " "
        kind = "clock" if ":" in text else "number"
        family = "money" if match["money"] else _UNIT.get(unit)
        counted = _keys(unit)[:1] if unit and not family else []
        # The value is the amount with its unit as written: 60 seconds and 1 minute differ here,
        # and `compare` reads an amount of another unit as another value only when neither says
        # the same in both units, which `_same_amount` decides.
        found.append(
            Value(
                kind,
                _canonical(text) + (f" {unit}" if family in ("time", "size") else ""),
                family or (counted[0] if counted else None),
            )
        )
        return " "

    rest = _NUMBER.sub(number, rest)

    def worded(match: re.Match[str]) -> str:
        counted = match[2].casefold()
        if counted in _COUNTED_WORK or counted in STOP:
            return match[0]
        if counted == "times" and _HAPPENED.search(match.string[: match.start()]):
            return " "
        family = _UNIT.get(counted)
        keys = _keys(counted)
        amount = _NUMBER_WORDS[match[1].casefold()]
        found.append(
            Value(
                "number",
                amount + (f" {counted}" if family in ("time", "size") else ""),
                family or (keys[0] if keys else None),
            )
        )
        return " "

    rest = _WORDED.sub(worded, rest)

    def day(match: re.Match[str]) -> str:
        found.append(Value("day", match[1].casefold()))
        return " "

    def switch(match: re.Match[str]) -> str:
        found.append(Value("switch", _SWITCH[match[1].casefold()]))
        return " "

    rest = _WEEKDAY.sub(day, rest)
    if not found:
        rest = _SWITCHED.sub(switch, rest)
    return found, rest


_SECONDS = {
    "m": 0.001,
    "s": 1,
    "i": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
    "o": 2592000,
    "y": 31536000,
}


def _amount(value: str) -> tuple[str, float] | None:
    """A time or a size in one unit, so that 60 seconds and 1 minute are the same value."""
    number, _, unit = value.partition(" ")
    try:
        amount = float(number.replace(",", ""))
    except ValueError:
        return None
    if not unit:
        return None
    if _UNIT.get(unit) == "size":
        return "size", amount * 1024 ** "bkmgt".index(unit[0])
    if unit in ("ms", "millisecond", "milliseconds"):
        key = "m"
    elif unit.startswith("mi"):
        key = "i"
    elif unit.startswith("mo"):
        key = "o"
    else:
        key = unit[0]
    return "time", amount * _SECONDS[key]


def _equal(a: Value, b: Value) -> bool:
    return a.kind == b.kind and (
        a.value == b.value or ((x := _amount(a.value)) is not None and x == _amount(b.value))
    )


def _comparable(a: Value, b: Value) -> bool:
    """Two values that one thing could have in turn: of one kind, and of one unit when both
    name one."""
    return a.kind == b.kind and (a.unit is None or b.unit is None or a.unit == b.unit)


def _statement(sentence: str) -> Statement | None:
    """What the sentence gives a value for, or None. The first part with a value counts, joined
    with what stands before it; a later part (why, when, besides) is not read."""
    text = _FROM_TO.sub("to", _LEAD.sub("", sentence.strip(), count=1))
    if _EVENT.match(text) or _TOOK.search(text):
        return None
    begin = 0
    for match in [*_CUT.finditer(text), None]:
        end = match.start() if match else len(text)
        if not text[begin:end].strip():
            continue
        values, rest = _values(text[:end])
        if values:
            plain = {word for word, _ in analyze(rest)}
            environments = frozenset(_ENVIRONMENTS[w] for w in plain if w in _ENVIRONMENTS)
            named = [key for word, key in _pairs(rest) if word not in _GENERIC]
            # `expiry` and `expire` have stems that differ in this letter alone.
            thing = frozenset(w.rstrip("i") if w.startswith(STEM_MARK) else w for w in named)
            if len(thing) >= 2:
                return Statement(
                    tuple(values), thing, environments, frozenset(plain & NEGATIONS), tuple(named)
                )
        begin = end
    return None


def _another_value(new: Statement, old: Statement) -> bool:
    if new.environments != old.environments or new.negated != old.negated:
        return False
    common, missing = new.thing & old.thing, old.thing - new.thing
    extra = new.thing - old.thing
    if missing and (extra or len(missing) > 1 or len(old.thing) < 4):
        return False  # a word of one stands where the other has its own: two things
    if len(extra) > MAX_EXTRA:
        return False
    pairs = [(a, b) for a in new.values for b in old.values if _comparable(a, b)]
    if not pairs or any(_equal(a, b) for a in new.values for b in old.values):
        return False
    # Two words are enough when they are all of both things, or when both values have one unit.
    return len(common) >= 3 or not extra or any(a.unit and a.unit == b.unit for a, b in pairs)


class _Sentence:
    """One sentence, its words worked out when a comparison first needs them."""

    def __init__(self, text: str):
        self.text = text
        self.plain = _THOUSANDS.sub("", _LEAD.sub("", text, count=1))

    @cached_property
    def words(self) -> frozenset[str]:
        return frozenset(_keys(self.plain))

    @cached_property
    def telling(self) -> frozenset[str]:
        """The words without those any sentence about a setting may have."""
        return frozenset(key for word, key in _pairs(self.plain) if word not in _GENERIC)

    @cached_property
    def _in_order(self) -> list[str]:
        return [key for word, key in _pairs(self.plain) if word not in _GENERIC]

    @cached_property
    def negated(self) -> frozenset[str]:
        return frozenset(word for word, _ in analyze(self.text) if word in NEGATIONS)

    @cached_property
    def statement(self) -> Statement | None:
        return _statement(self.text)

    @cached_property
    def about(self) -> frozenset[str]:
        """The words of what the sentence gives a value for."""
        return frozenset(self.statement.words) if self.statement is not None else frozenset()

    @cached_property
    def exact(self) -> frozenset[str]:
        """The words that must be the same in a repeat: those with a digit, and weekdays."""
        return frozenset(
            w for w, _ in analyze(self.plain) if any(c.isdigit() for c in w) or w in _DAYS
        )

    @cached_property
    def event(self) -> bool:
        return _EVENT.match(self.plain) is not None

    @cached_property
    def may_correct(self) -> bool:
        return not self.event and (marks_a_change(self.text) or one_word_value(self.text))

    def corrects(self, other: _Sentence) -> bool:
        """Whether this sentence says itself that it changes what the other says."""
        if not self.may_correct:
            return False
        shape = replaces(other.text, self.text)
        return shape == MARKED or (
            shape is not None and one_word_value(other.text) and one_word_value(self.text)
        )

    def same(self, other: _Sentence) -> bool:
        if self.exact != other.exact or self.negated != other.negated:
            return False
        less, more = sorted((self.words, other.words), key=len)
        if len(less) < MIN_WORDS:
            return bool(less) and less == more
        if self.telling - other.telling and other.telling - self.telling:
            return False  # a word of one stands where the other has its own: two things
        if len(less & more) < SAME * len(less | more) and not (
            less < more and len(more) - len(less) <= ADDED
        ):
            return False
        # The same words can still say something else ("A broke B", "B broke A").
        mine, theirs = self._in_order, other._in_order
        gone, come = False, False
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, mine, theirs, False).get_opcodes():
            if tag != "equal":
                gone, come = gone or i2 > i1, come or j2 > j1
        return not (gone and come)


def _sentences(text: str) -> list[str]:
    found, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        found.append(text[start : match.start() + 1].strip())
        start = match.end()
    found.append(text[start:].strip())
    return [part for part in found if part]


def normal(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip(" .!?;,")


class Note:
    """One note as the comparison reads it."""

    def __init__(self, text: str):
        self.text = text
        self.normal = normal(text)
        self.sentences = [_Sentence(part) for part in _sentences(text[:MAX_CHARS])]

    @cached_property
    def statements(self) -> list[_Sentence]:
        return [s for s in self.sentences[:MAX_STATEMENTS] if s.statement is not None]

    @cached_property
    def _openings(self) -> list[tuple[list[str], int]]:
        """Each search with its words cut to what every form of the word starts with."""
        return [
            ([w.removeprefix(STEM_MARK).rstrip("i")[:6] for w in words], count)
            for words, count in self.searches
        ]

    def may_match(self, sentence: str) -> bool:
        """Whether a sentence of an older note can hold what one of the searches is for."""
        text = sentence.casefold()
        for words, count in self._openings:
            left = len(words) - count  # words that may be missing
            for word in words:
                if word not in text:
                    left -= 1
                    if left < 0:
                        break
            else:
                return True
        return False

    @cached_property
    def searches(self) -> list[tuple[list[str], int]]:
        """What to ask the word index for: (words, how many of them a record must hold). First
        the searches few records match, for the same sentences; last the loose ones, for another
        value in other words, which a large store may have no time left for. The longest words are asked for, as the most telling: choosing by how many
        records hold a word would let records the reader may not see decide what is found."""

        def longest(words: list[str], most: int) -> list[str]:
            once = dict.fromkeys(words)
            return sorted(once, key=lambda w: (-len(w.removeprefix(STEM_MARK)), w))[:most]

        found: list[tuple[list[str], int]] = []
        loose: list[tuple[list[str], int]] = []
        for sentence in self.statements[:SEARCHED]:
            said = sentence.statement
            assert said is not None
            counted = [v.unit for v in said.values if v.unit and v.unit not in _UNITS]
            words = longest([*said.words, *counted], 6)
            found.append((words, len(words)))
            loose.append((words, 3 if len(words) > 3 else 2))
        for sentence in sorted(self.sentences, key=lambda s: -len(s.words))[:SEARCHED]:
            if len(sentence.words) >= MIN_WORDS:
                words = longest(sorted(sentence.words), 6)
                found.append((words, max(3, len(words) - 1)))
        return found + loose

    @cached_property
    def size(self) -> int:
        return sum(len(s.words) for s in self.sentences)

    @cached_property
    def holding(self) -> dict[str, list[int]]:
        """The sentences that hold each word."""
        found: dict[str, list[int]] = {}
        for n, sentence in enumerate(self.sentences):
            for word in sentence.words:
                found.setdefault(word, []).append(n)
        return found


def compare(new: Note, old_text: str) -> tuple[str, str] | None:
    """(kind, the older note's sentence it rests on), or None."""
    if not new.normal:
        return None
    if new.normal == normal(old_text):
        return REPEAT, old_text
    # A record found by the word index mostly holds the words here and there, not in one sentence:
    # that is seen without reading its sentences word by word.
    parts = _sentences(old_text[:MAX_CHARS])
    likely = [_Sentence(p) for p in parts if new.may_match(p)]
    if not likely:
        return None
    changed, repeated = _pairs_of(new, likely)
    if changed is not None:
        return CHANGED, changed
    if not repeated:
        return None
    if len(new.sentences) > 1 and len(likely) < len(parts):
        # One sentence is repeated: how much of the note is, takes the whole of the older one.
        _, repeated = _pairs_of(new, [_Sentence(p) for p in parts])
    covered = sum(len(new.sentences[n].words) for n in repeated)
    longest = max(repeated, key=lambda n: (len(new.sentences[n].words), -n))
    if len(new.sentences[longest].words) >= MIN_WORDS and covered >= COVERED * new.size:
        return REPEAT, repeated[longest].text
    return None


def _pairs_of(new: Note, old: list[_Sentence]) -> tuple[str | None, dict[int, _Sentence]]:
    """(the older sentence that has another value for what one of the note's gives a value for,
    the note's sentences the older ones repeat). Only sentences that share words are compared."""
    changed: dict[int, str] = {}
    given: set[int] = set()  # sentences whose value the older note gives too
    repeated: dict[int, _Sentence] = {}
    for theirs in old:
        shared = Counter(n for word in theirs.words for n in new.holding.get(word, ()))
        for n, count in shared.items():
            if count < 2:
                continue
            mine = new.sentences[n]
            if n < MAX_STATEMENTS:
                if n not in changed and mine.corrects(theirs):
                    changed[n] = theirs.text
                said = mine.statement
                if (
                    said is not None
                    and n not in given
                    and len(mine.about & theirs.words) >= 2
                    and (before := theirs.statement) is not None
                ):
                    if said.thing == before.thing and any(
                        _equal(a, b) for a in said.values for b in before.values
                    ):
                        given.add(n)
                    elif n not in changed and _another_value(said, before):
                        changed[n] = theirs.text
            least = min(len(mine.words), len(theirs.words))
            if n not in repeated and count >= SAME * least and mine.same(theirs):
                repeated[n] = theirs
    return next((changed[n] for n in sorted(changed.keys() - given)), None), repeated
