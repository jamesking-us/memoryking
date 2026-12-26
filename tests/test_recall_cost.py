"""What a lookup costs (roadmap P14-8), and that the quick ways of reading give the results of
the plain ones.

The bounds are on counted work first: statements, whether a statement reads whole tables, how
often a text is scored. One bound is on time, in processor seconds of the thread that answers
(other programs on the machine do not count against it), for the lookup the prompt hook makes
in a store of the size users have, as a share of the hook's deadline.
"""

import importlib.util
import json
import random
import re
import statistics
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from memoryking import host_hooks
from memoryking.adapters import token_count
from memoryking.adapters.line_search import chosen_lines, holding, lines_of
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.retrieval import Retrieval
from memoryking.contracts.canonical import ContractError, canonical_bytes
from memoryking.domain import lexicon, passages
from memoryking.domain.briefing import Serial
from memoryking.domain.lexicon import Corpus, Scorer, analyze, idf, query_terms

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "benchmarks" / "longhaul"))

import shortnotes as sn  # noqa: E402

SHARE = 0.5  # of the prompt hook's deadline, what its briefing may take


def plain_score(terms, text, corpus):
    """BM25 as the ranking defines it, word by word."""
    pairs = [(t, s) for t, s in analyze(text) if t not in lexicon.STOP]
    if not terms or not pairs:
        return 0
    plain = Counter(t for t, _ in pairs)
    keys = Counter(lexicon.STEM_MARK + s if s is not None else t for t, s in pairs)
    length = len(pairs)
    average = corpus.tokens / corpus.documents if corpus.documents and corpus.tokens else length
    norm = 1.0 - lexicon.B + lexicon.B * length / average
    total = ceiling = 0.0
    for term in terms:
        weight = idf(corpus, term.key)
        exact = sum(plain[w] for w in term.words)
        other = lexicon.STEM_WEIGHT * max(0, keys[term.key] - exact) if term.stemmed else 0
        frequency = exact + other
        if frequency == 0 and corpus.documents > 0 and corpus.frequency(term.key) == 0:
            continue
        ceiling += weight * (lexicon.K1 + 1.0)
        if frequency > 0:
            total += weight * frequency * (lexicon.K1 + 1.0) / (frequency + lexicon.K1 * norm)
    if total <= 0 or ceiling <= 0:
        return 0
    return max(1, min(1_000_000, int(1_000_000 * total / ceiling)))


def plain_sentence(terms, text, corpus):
    """The best sentence's share of the query, every word form looked for by one pattern."""
    weights = {
        t.key: idf(corpus, t.key)
        for t in terms
        if corpus.documents <= 0 or corpus.frequency(t.key) > 0
    }
    ceiling = sum(weights.values())
    if ceiling <= 0:
        return 0
    exact = {word: t.key for t in terms if t.key in weights for word in t.words}
    folded = text.casefold()
    forms = {}
    for chunk in set(re.findall(r"\w+", folded)):
        for token, stemmed in analyze(chunk):
            key = exact.get(token)
            marked = lexicon.STEM_MARK + stemmed if stemmed is not None else None
            if key is not None:
                forms.setdefault(chunk, {})[key] = weights[key]
            elif marked in weights:
                held = forms.setdefault(chunk, {})
                value = lexicon.STEM_WEIGHT * weights[marked]
                held[marked] = max(held.get(marked, 0.0), value)
    if not forms:
        return 0
    ends = [m.end() for m in re.finditer(r"[.!?][\"')\]]*\s+|\n+", folded)]
    sentences = {}
    for match in re.finditer(r"\b(?:" + "|".join(map(re.escape, sorted(forms))) + r")\b", folded):
        before = [e for e in ends if e <= match.start()]
        start = before[-1] if before else 0
        place = (len(before), (match.start() - start) // lexicon.SENTENCE_CHARS)
        found = sentences.setdefault(place, {})
        for key, value in forms[match.group()].items():
            found[key] = max(found.get(key, 0.0), value)
    best = max(sum(found.values()) for found in sentences.values())
    return min(1_000_000, round(1_000_000 * best / ceiling))


class SameResultTests(unittest.TestCase):
    WORDS = (
        "deploy deployed deploys deploying the does being was is run running runs run_all "
        "RUN Straße STRASSE İstanbul naïve café a_b __init__ x9 42 v2.1 don't it's 日本語 "
        "retry retries, Retry. (cache) cache's caches cached doe do be"
    ).split()
    GAPS = (" ", " ", " ", "\n", "\n\n", ". ", '." ', "! ", "?\n", "。", "\r\n", "\u2028", "")

    def text(self, chance, most=60):
        return "".join(
            chance.choice(self.WORDS) + chance.choice(self.GAPS)
            for _ in range(chance.randrange(most))
        )

    def test_a_scorer_gives_the_scores_of_the_plain_reading(self):
        chance = random.Random(14)
        scored = 0
        for _ in range(400):
            terms = query_terms(" ".join(chance.sample(self.WORDS, chance.randrange(1, 9))))
            documents = chance.choice((0, 50))
            corpus = Corpus(documents, documents * 20, {t.key: chance.randrange(9) for t in terms})
            scorer = Scorer(terms, corpus)
            for _ in range(5):
                text = self.text(chance)
                expected = plain_score(terms, text, corpus)
                self.assertEqual(expected, scorer.score(text), text)
                self.assertEqual(plain_sentence(terms, text, corpus), scorer.sentence(text), text)
                scored += expected > 0
                # Read in pieces, cut anywhere: inside a word too.
                cuts = sorted(chance.randrange(len(text) + 1) for _ in range(4))
                ends = [0, *cuts, len(text)]
                pieces = [text[a:b] for a, b in zip(ends, ends[1:], strict=False)]
                again = Scorer(terms, corpus)
                self.assertEqual(
                    [plain_score(terms, p, corpus) for p in pieces], again.read(text, pieces)
                )
                self.assertEqual(expected, again.score(text), pieces)
                self.assertEqual(plain_sentence(terms, text, corpus), again.sentence(text), pieces)
        self.assertGreater(scored, 1000)

    def test_a_sentence_ends_where_it_did(self):
        chance = random.Random(15)
        plain = re.compile(r"[.!?][\"')\]]*\s+(?=[^\sa-z])|[。！？][\"')\]]*")
        for _ in range(20000):
            text = "".join(chance.choices(".!?。！？\"')] \n\tAaé", k=chance.randrange(12)))
            self.assertEqual(
                [m.span() for m in plain.finditer(text)],
                [m.span() for m in passages._SENTENCE.finditer(text)],
                repr(text),
            )

    def test_the_signs_of_a_text_change_no_line(self):
        chance = random.Random(16)
        parts = ("a = b", "f(x)", "src/a.py", "C:\\dir", "word", "x.py", ".", "->", " ", "/", "(")
        found = 0
        for _ in range(5000):
            lines = ["".join(chance.choices(parts, k=3)) for _ in range(4)]
            whole = passages._Signs("\n".join(lines))
            for line in lines:
                alone = passages._atomic(line, passages._Signs(line))
                self.assertEqual(alone, passages._atomic(line, whole), line)
                found += alone
        self.assertGreater(found, 1000)

    def test_a_line_search_reads_the_lines_it_would_have_kept(self):
        chance = random.Random(17)
        parts = ["User: ", "Assistant: ", "Tool error: ", "\n", "\n", " ", "é", "İx", "ß", "abc"]
        parts += ["ABC", "ss", "\r", "\u2028", "\t", "User:", "x"]
        kept = 0
        for _ in range(20000):
            text = "".join(chance.choices(parts, k=chance.randrange(15)))
            conversation = chance.random() < 0.6
            need = chance.sample(["abc", "ss", "user:", "x", "é"], chance.randrange(3))
            may = chance.sample(["abc", "ss", "x"], chance.randrange(0 if need else 1, 3))

            def holds(line, need=need, may=may):
                line = line.casefold()
                return all(p in line for p in need) and (not may or any(p in line for p in may))

            expected = [x for x in lines_of(text, conversation) if holds(x[4])]
            read = chosen_lines(text, conversation, holding(text, need, may))
            self.assertEqual(expected, [x for x in read if holds(x[4])], repr(text))
            kept += bool(expected)
        self.assertGreater(kept, 2000)

    def test_a_packet_written_step_by_step_is_its_canonical_form(self):
        chance = random.Random(18)
        items = [
            {"text": self.text(chance, 9), "n": n, "at": {"x": [n, None, True]}} for n in range(9)
        ]
        base = {"version": 1, "warnings": ["é"], "constraints": [], "guidance": [], "usage": {}}
        serial = Serial()
        for step in range(60):
            packet = {**base, "guidance": chance.sample(items, chance.randrange(9))}
            packet["usage"] = {"output_tokens": step}
            if step % 3 == 0:
                packet["omitted_for_budget"] = {"shown": step}
            self.assertEqual(canonical_bytes(packet).decode(), serial.text(packet))
        with self.assertRaises(ContractError):
            serial.text({**base, "guidance": [{"n": 1.5}]})
        with self.assertRaises(ContractError):
            serial.text({**base, "guidance": [{"text": "x" * 1_000_000}] * 2})

    @unittest.skipUnless(importlib.util.find_spec("tiktoken"), "needs the tokenizers extra")
    def test_tokens_counted_by_piece_are_the_tokens_of_the_whole(self):
        encode = token_count.encoding().encode_ordinary
        count, _ = token_count.counter("cl100k_base")
        chance = random.Random(19)
        parts = ("\n", "\n\n", " ", "  ", "\t", "\r\n", "1. **[g1]**", "]** ", "- ", "word", "é")
        parts += ("日本", "🙂", "'s", "12345", "...", ")\n", "\u2028", "\u00a0", "#", "]**")
        for _ in range(5000):
            text = "".join(chance.choices(parts, k=chance.randrange(30)))
            self.assertEqual(len(encode(text)), count(text), repr(text))


class Statements:
    """The store's connection, with every statement it is asked to run."""

    def __init__(self, db):
        self._db, self.ran = db, []

    def execute(self, sql, *args):
        self.ran.append((sql, *args))
        return self._db.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._db, name)


class LookupCostTests(unittest.TestCase):
    """One store of short notes, looked up at a quarter of its size and at all of it."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="mk-cost-", dir="/tmp")
        cls.addClassCleanup(cls.temp.cleanup)
        base = Path(cls.temp.name)
        path = LocalStore.initialize(base / "store", base / "control")
        cls.credential = path.read_text()
        cls.store = LocalStore(base / "store", base / "control")
        cls.addClassCleanup(cls.store.close)
        # Nothing here is about surviving a power cut, and the notes are saved one by one.
        cls.store.db.execute("PRAGMA synchronous=OFF")
        made = sn.generate(1)
        cls.questions = [f.question for f in made.facts][::3]
        cls.phrases = [f.grep for f in made.facts][::3]
        cls.counts = {}
        namespace = cls.store.namespace(cls.credential, sn.PROJECT)
        for n, note in enumerate(made.notes, 1):
            cls.store.capture(
                cls.credential,
                namespace,
                f"n{n}",
                {
                    "version": 1,
                    "project": sn.PROJECT,
                    "source": note.source,
                    "source_event": f"n{n}",
                    "text": note.text,
                    "readers": None,
                    "classification": "internal",
                    "observed_at_ms": note.observed_ms,
                },
            )
            if n % 200 == 0 or n == len(made.notes):
                while cls.store.drain():
                    pass
            if n == len(made.notes) // 4 or n == len(made.notes):
                cls.counts[n] = {
                    kind: [cls.statements(kind, q) for q in cls.asked(kind)]
                    for kind in ("hook", "text", "grep", "start")
                }
        cls.notes = len(made.notes)

    @classmethod
    def asked(cls, kind):
        return {"grep": cls.phrases, "start": [""]}.get(kind, cls.questions)

    @classmethod
    def look(cls, kind, text, **more):
        args = {"project": sn.PROJECT, "max_output_tokens": 6000, "tokenizer": "chars-estimate-v1"}
        if kind == "grep":
            args.update(words=[text], format="text")
        else:
            args["bindings"] = [{}]
            if kind == "hook":  # what the prompt hook asks for, page by page
                args.update(
                    query=text,
                    max_output_tokens=host_hooks.PROMPT_FETCH,
                    top_k=32,
                    min_score_ppm=host_hooks.PROMPT_FLOOR,
                )
            else:
                args.update(format="text", **({"query": text} if text else {}))
        action = kind if kind in {"grep", "start"} else "brief"
        command = {
            "version": 1,
            "incarnation": cls.store.incarnation,
            "action": action,
            "args": {**args, **more},
        }
        return Retrieval(cls.store).execute(cls.credential, command)

    @classmethod
    def statements(cls, kind, text):
        cls.store.retrieval_cache.clear()
        db = cls.store.db
        cls.store.db = watch = Statements(db)
        try:
            cls.look(kind, text)
        finally:
            cls.store.db = db
        return watch.ran

    def test_the_statements_of_a_lookup_do_not_grow_with_the_store(self):
        small, large = (self.counts[n] for n in sorted(self.counts))
        for kind, most in (("hook", 90), ("text", 220), ("start", 70)):
            before = [len(ran) for ran in small[kind]]
            after = [len(ran) for ran in large[kind]]
            self.assertLessEqual(max(after), most, kind)
            # Four times the notes: no more than what a fuller page brings with it.
            self.assertLessEqual(statistics.median(after), statistics.median(before) * 1.5, kind)

    def test_no_statement_of_a_lookup_reads_a_whole_table(self):
        plans = {}
        for ran in (r for kind in self.counts[self.notes].values() for r in kind):
            for sql, *args in ran:
                if sql.lstrip().upper().startswith("SELECT") and sql not in plans:
                    plan = self.store.db.execute("EXPLAIN QUERY PLAN " + sql, *args).fetchall()
                    plans[sql] = [row["detail"] for row in plan]
        self.assertGreater(len(plans), 20)
        small = {"tenants", "CONSTANT", "(subquery-1)"}  # these hold no record of a note
        for sql, plan in plans.items():
            for step in plan:
                # `json_each` reads one value; a full-text search is a virtual table's index.
                if step.startswith("SCAN") and "VIRTUAL TABLE INDEX" not in step:
                    self.assertIn(step.split()[1], small, sql)
            if "FROM supersessions" in sql:
                # The links first: the other way round reads every observation of the store.
                self.assertRegex(plan[0], r"^SEARCH s ", sql)

    def test_the_next_page_scores_no_record_again(self):
        self.store.retrieval_cache.clear()
        self.store.retrieval_scores.clear()
        question = self.questions[0]
        scored = []
        plain = Scorer.score
        with mock.patch.object(Scorer, "score", lambda s, t: scored.append(1) or plain(s, t)):
            self.look("hook", question)
            first = len(scored)
            second = json.loads(self.look("hook", question, offset=32).body)
        self.assertGreater(first, 100)
        self.assertEqual(first, len(scored))
        # ... and is the page a store that remembers nothing gives.
        self.store.retrieval_cache.clear()
        self.store.retrieval_scores.clear()
        fresh = json.loads(self.look("hook", question, offset=32).body)
        self.assertTrue(second["guidance"])
        self.assertEqual(fresh["guidance"], second["guidance"])

    def test_the_prompt_hooks_briefing_takes_at_most_half_its_deadline(self):
        def seconds(question):
            self.store.retrieval_cache.clear()
            self.store.retrieval_scores.clear()
            started = time.thread_time()
            self.look("hook", question)
            self.look("hook", question, offset=32)
            return time.thread_time() - started

        taken = [min(seconds(q) for _ in range(3)) for q in self.questions]
        self.assertGreaterEqual(self.notes, 2295)
        self.assertLess(statistics.median(taken), SHARE * host_hooks.PROMPT_DEADLINE, taken)


if __name__ == "__main__":
    unittest.main()
