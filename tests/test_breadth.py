"""A question that asks for a count or a total gets breadth: the wording rule, and what a text
briefing does with it on SQLite and on native PostgreSQL."""

import unittest
from unittest import mock

import test_knowledge as knowledge
import test_postgres_parity as pg
from test_lexical_search import LexicalCases

from memoryking.adapters import retrieval
from memoryking.domain.breadth import wants_breadth


class WordingTests(unittest.TestCase):
    def test_a_count_or_a_total_asks_for_breadth(self):
        for question in (
            "How many plants did I repot over the spring?",
            "how many projects have I led",
            "What is the total number of books I read?",
            "How much did I spend on gifts in total?",
            "How much altogether did the three trips cost?",
            "What was the combined cost of the repairs?",
            "How much in all did I pay?",
        ):
            self.assertTrue(wants_breadth(question), question)

    def test_other_questions_are_unchanged(self):
        for question in (
            "How many days passed between the move and the first rent payment?",
            "How many weeks ago did I start the course?",
            "How many months have I lived here?",
            "What did I say about the retry policy?",
            "Which restaurant did I book?",
            "list the open tasks",
            "how much is the monthly fee",
            "",
        ):
            self.assertFalse(wants_breadth(question), question)


class BreadthCases(LexicalCases):
    WORDS = ("alpha", "beta", "gamma", "delta", "omega")

    def sentence(self, word):
        return f"Kafka rebalance storm notes for the {word} service. "

    def fill(self):
        longs = [self.capture(f"long{w}", self.sentence(w) * 60) for w in self.WORDS]
        shorts = [
            self.capture(f"s{n}", f"Kafka rebalance storm service note {n}: {action}.")
            for n, action in enumerate(("restart", "raise the timeout", "pin partitions"))
        ]
        return longs, shorts

    def shown(self, query, budget):
        # every passage of a long record matches; only the length of the first quote is measured
        # (the section of dates and counts, which takes room of its own, is tested in test_briefing_dates)
        with (
            mock.patch.object(retrieval, "FURTHER_COUNT", 0),
            mock.patch.object(retrieval.Retrieval, "_dates", staticmethod(lambda args: False)),
        ):
            packet = self.brief(query, format="text", max_output_tokens=budget)
        return packet, [source["id"] for source in packet["sources"]]

    def quoted(self, packet, word):
        """Bytes of one long record's sentence that the text shows."""
        sentence = self.sentence(word)
        return packet["text"].count(sentence.strip()) * len(sentence)

    def test_a_count_question_takes_a_long_record_in_300_bytes_and_so_holds_more_records(self):
        longs, shorts = self.fill()
        query = "how many kafka rebalance storm service notes"
        budget = 8000
        counting, broad = self.shown(query, budget)
        with mock.patch.object(retrieval, "BREADTH_FIRST_BYTES", retrieval.TEXT_FIRST_BYTES):
            plain, held = self.shown(query, budget)
        self.assertLess(len(held), len(longs + shorts))
        self.assertGreater(len(broad), len(held))
        self.assertLessEqual(counting["usage"]["output_tokens"], budget)
        # the first two records keep their long quote; a later long record is quoted in no more
        # than the breadth allowance (to a sentence), and widened only when the budget allows
        sizes = sorted((self.quoted(counting, w) for w in self.WORDS), reverse=True)
        self.assertGreater(sizes[0], 1500)
        self.assertTrue(any(0 < size <= retrieval.BREADTH_FIRST_BYTES for size in sizes[2:]))

    def test_a_question_about_days_is_quoted_as_before(self):
        self.fill()
        words = "kafka rebalance storm service notes"
        budget = 8000
        _, plain = self.shown(f"what are the {words}", budget)
        _, days = self.shown(f"how many days of {words}", budget)
        self.assertEqual(len(plain), len(days))
        with mock.patch.object(retrieval, "BREADTH_FIRST_BYTES", retrieval.TEXT_FIRST_BYTES):
            _, same = self.shown(f"how many days of {words}", budget)
        self.assertEqual(days, same)

    def test_a_count_named_by_the_caller_keeps_the_full_quote(self):
        longs, _ = self.fill()
        packet = self.brief("how many kafka rebalance storm service notes", top_k=3)
        sizes = [
            g["excerpt_end_byte"] - g["excerpt_start_byte"]
            for g in packet["guidance"]
            if g["reference"] in longs
        ]
        self.assertTrue(sizes)
        self.assertTrue(all(size > 2000 for size in sizes))


class LocalBreadthTests(BreadthCases, unittest.TestCase):
    setUp = knowledge.KnowledgeTests.setUp
    tearDown = knowledge.KnowledgeTests.tearDown


class PostgresBreadthTests(BreadthCases, pg.NativeFixture):
    pass


if __name__ == "__main__":
    unittest.main()
