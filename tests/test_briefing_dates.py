"""A text briefing sets out dates and counts when the question asks: the wording rule, the
section's content, its ceiling, and what the store does with it on SQLite and PostgreSQL."""

import json
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

import test_knowledge as knowledge
import test_postgres_parity as pg
from test_lexical_search import LexicalCases

from memoryking.adapters.retrieval import Retrieval
from memoryking.domain import briefing_dates as bd

DAY = 86_400_000


def at(year, month, day, hour=9):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp() * 1000)


def observation(number, observed, text="Moved the boat to the harbour.", source="notes"):
    return number, {
        "reference": f"obs_{number}",
        "authority": "observed_episode",
        "text": text,
        "source": source,
        "observed_at_ms": observed,
    }


class WordingTests(unittest.TestCase):
    def test_order_dates_and_durations(self):
        for question in (
            "How many days passed between the harbour trip and the market day?",
            "How long had I rowed before the storm?",
            "Which came first, the harbour trip or the market day?",
            "Which of the two trips was most recent?",
            "In what order did I visit the three islands?",
            "When did I buy the oars?",
            "What date did the ferry leave?",
            "Did the repair happen before or after the storm?",
        ):
            self.assertEqual(bd.rule(question), "dates", question)

    def test_counts_and_totals(self):
        for question in (
            "How many islands did I visit?",
            "What is the total number of oars I own?",
            "How much did the repairs cost altogether?",
        ):
            self.assertEqual(bd.rule(question), "counts", question)

    def test_a_total_of_days_is_a_count_and_the_days_between_two_events_are_dates(self):
        self.assertEqual(bd.rule("How many days did I spend rowing in total?"), "counts")
        self.assertEqual(bd.rule("How many days passed between the storm and the repair?"), "dates")

    def test_other_questions_get_no_section(self):
        for question in (
            "What is the name of my boat?",
            "Where do I keep the oars?",
            "list the open repairs",
            "",
        ):
            self.assertIsNone(bd.rule(question), question)


class RequestFieldTests(unittest.TestCase):
    def test_the_field_is_in_the_request_contract_and_in_no_tool_schema_a_model_reads(self):
        contracts = Path(__file__).resolve().parents[1] / "contracts"
        self.assertIn("dates_and_counts", (contracts / "retrieval-v1.schema.json").read_text())
        for name in (
            "retrieval.mcp.json",
            "stdio.tools.json",
            "stdio.tools.lean.json",
        ):
            self.assertNotIn("dates_and_counts", (contracts / name).read_text(), name)

    def test_the_hook_client_asks_only_when_told_to(self):
        from memoryking import hooks

        sent = []
        ask = hooks.request
        hooks.request = lambda sock, token, op, body: (
            sent.append(body) or {"incarnation": "i", "text": ""}
        )
        connection = hooks.connection
        hooks.connection = lambda **w: ("s", "t", "p")
        try:
            hooks.recall("q")
            hooks.recall("q", dates=True)
        finally:
            hooks.request, hooks.connection = ask, connection
        args = [b["command"]["args"] for b in sent if "command" in b]
        self.assertNotIn("dates_and_counts", args[0])
        self.assertEqual(args[1]["dates_and_counts"], "on")


class DatesTests(unittest.TestCase):
    def test_days_are_the_records_days_and_the_gaps_are_exact(self):
        shown = [
            observation(1, at(2024, 3, 16)),
            observation(2, at(2024, 3, 4, 8)),
            observation(3, at(2024, 3, 4, 17)),
            observation(4, at(2024, 4, 1)),
        ]
        lines = bd.dated(shown, at(2024, 4, 13, 12))
        self.assertEqual(lines[0], "## Dates and gaps (from the items above)")
        rows = [line for line in lines if line.startswith("- ")]
        self.assertEqual(
            rows,
            [
                "- Mon 2024-03-04 · g2, g3 · start · 40 d to ref",
                "- Sat 2024-03-16 · g1 · +12 d prev · 28 d to ref",
                "- Mon 2024-04-01 · g4 · +16 d prev · 12 d to ref",
            ],
        )
        self.assertLessEqual(len("\n".join(lines)), bd.CEILING)

    def test_fewer_than_two_dated_records_leaves_the_section_out(self):
        self.assertEqual(bd.dated([observation(1, at(2024, 3, 4))], at(2024, 4, 1)), [])
        both = [observation(1, at(2024, 3, 4, 8)), observation(2, at(2024, 3, 4, 9))]
        rows = [x for x in bd.dated(both, at(2024, 4, 1)) if x.startswith("- ")]
        self.assertEqual(rows, ["- Mon 2024-03-04 · g1, g2 · start · 28 d to ref"])
        undated = [(1, {"authority": "observed_episode", "text": "x", "observed_at_ms": 0})]
        self.assertEqual(bd.dated(undated, at(2024, 4, 1)), [])

    def test_a_date_after_the_briefing_is_said_so(self):
        shown = [observation(1, at(2024, 3, 4)), observation(2, at(2024, 5, 4))]
        rows = [x for x in bd.dated(shown, at(2024, 4, 1)) if x.startswith("- ")]
        self.assertTrue(rows[1].endswith("33 d after ref"))

    def test_a_long_list_stays_within_the_ceiling_and_keeps_the_best_ranked_days(self):
        shown = [observation(n, at(2023, 1, 1) + n * DAY) for n in range(1, 41)]
        lines = bd.dated(shown, at(2024, 4, 1))
        self.assertLessEqual(len("\n".join(lines)), bd.CEILING)
        rows = [x for x in lines if x.startswith("- ")]
        self.assertLessEqual(len(rows), bd.MAX_LINES)
        self.assertIn("g1", rows[0])
        self.assertTrue(any("of 40 days" in x for x in lines))

    def test_a_further_passage_and_a_repeat_do_not_add_a_line(self):
        shown = [observation(1, at(2024, 3, 4)), observation(2, at(2024, 3, 9))]
        shown.append((3, {**shown[0][1], "selection_reason": "further_passage"}))
        shown.append((4, dict(shown[1][1])))
        rows = [x for x in bd.dated(shown, at(2024, 4, 1)) if x.startswith("- ")]
        self.assertEqual(len(rows), 2)


class CountsTests(unittest.TestCase):
    QUESTION = "How many islands did I visit?"

    def test_sessions_are_counted_once_and_listed_by_date(self):
        shown = [
            observation(1, at(2024, 5, 2), "We visited the first island today.", "a"),
            observation(2, at(2024, 3, 9), "I visited an island with a lighthouse.", "a"),
            observation(3, at(2024, 3, 9, 15), "The island had a lighthouse.", "a"),
            observation(4, at(2024, 3, 9), "I visited an island by ferry.", "b"),
            observation(5, at(2024, 3, 1), "The boat needs paint.", "a"),
        ]
        lines = bd.counted(self.QUESTION, shown)
        rows = [x for x in lines if x.startswith("- ")]
        self.assertEqual(
            rows,
            [
                "- Sat 2024-03-09 · g2",
                "- Sat 2024-03-09 · g4",
                "- Thu 2024-05-02 · g1",
            ],
        )
        self.assertEqual(lines[-1], "Sessions that mention it: 3")
        self.assertIn("not how many things there are", "\n".join(lines))
        self.assertLessEqual(len("\n".join(lines)), bd.CEILING)

    def test_the_two_records_the_hooks_keep_of_one_session_are_one_session(self):
        shown = [
            observation(1, at(2024, 3, 9), "I visited an island by ferry.", "claude-session"),
            observation(2, at(2024, 3, 9), "User: I visited an island by ferry.", "user-claude"),
            observation(3, at(2024, 3, 9), "I visited an island by ferry.", "codex-session"),
        ]
        rows = [x for x in bd.counted(self.QUESTION, shown) if x.startswith("- ")]
        self.assertEqual(rows, ["- Sat 2024-03-09 · g1", "- Sat 2024-03-09 · g3"])

    def test_no_matching_statement_leaves_the_section_out(self):
        self.assertEqual(bd.counted(self.QUESTION, [observation(1, at(2024, 3, 9))]), [])

    def test_words_spread_over_statements_do_not_count(self):
        shown = [observation(1, at(2024, 3, 9), "Islands are land. Visited by many.", "a")]
        self.assertEqual(bd.counted(self.QUESTION, shown), [])


class SectionCases(LexicalCases):
    def fill(self):
        self.capture("a", "We sailed to the first island today.", observed=at(2024, 3, 4))
        self.capture("b", "I visited an island with a lighthouse.", observed=at(2024, 3, 16))
        self.capture("c", "The boat needs paint before the island trip.", observed=at(2024, 4, 1))

    def text(self, query, **extra):
        """A text briefing with the section asked for (it is off unless asked)."""
        extra.setdefault("dates_and_counts", "on")
        return self.brief(query, format="text", **extra)["text"]

    def test_by_default_a_briefing_has_no_section_and_is_what_it_was_before(self):
        self.fill()
        for query in (
            "Which came first, the island trip or the paint?",
            "How many islands did I visit?",
        ):
            plain = self.brief(query, format="text")
            self.assertNotIn("## Dates and gaps", plain["text"])
            self.assertNotIn("## Sessions that mention it", plain["text"])
            self.assertNotIn("dates_and_counts", self.receipt(plain))
            off = self.brief(query, format="text", dates_and_counts="off")
            self.assertEqual(
                re.sub(r"rcpt_[0-9a-f]+", "", off["text"]),
                re.sub(r"rcpt_[0-9a-f]+", "", plain["text"]),
            )
            asked = self.brief(query, format="text", dates_and_counts="on")
            self.assertIn("dates_and_counts", self.receipt(asked))
            # what asking adds is the section and nothing else: the records, their order and
            # their quotes are the same (this store holds three short records)
            block = re.search(
                r"\n## (Dates and gaps|Sessions that mention it)[^\n]*\n.*?(?=\n## )",
                asked["text"],
                re.S,
            )
            self.assertTrue(block)
            strip = lambda t: re.sub(r"(rcpt_[0-9a-f]+|\d+ tokens)", "", t)  # noqa: E731
            without = asked["text"].replace(block.group(0) + "\n", "\n", 1)
            self.assertEqual(strip(without).replace("\n\n\n", "\n\n"), strip(plain["text"]))

    def test_a_dates_question_adds_one_section_and_the_receipt_says_so(self):
        self.fill()
        packet = self.brief(
            "Which came first, the island trip or the paint?",
            format="text",
            dates_and_counts="on",
        )
        text = packet["text"]
        self.assertEqual(text.count("## Dates and gaps"), 1)
        self.assertLess(text.index("## Unreviewed observations"), text.index("## Dates and gaps"))
        self.assertLess(text.index("## Dates and gaps"), text.index("## Sources"))
        days = re.findall(r"- \w{3} (\d{4}-\d{2}-\d{2}) · ", text)
        self.assertEqual(days, sorted(days))
        self.assertTrue({"2024-03-04", "2024-03-16", "2024-04-01"} >= set(days))
        trace = self.receipt(packet)["dates_and_counts"]
        self.assertEqual(trace, {"rule": bd.RULE, "section": "dates"})

    def test_a_count_question_names_sessions(self):
        self.fill()
        text = self.text("How many islands did I visit?")
        self.assertIn("## Sessions that mention it", text)
        self.assertRegex(text, r"Sessions that mention it: \d+")

    def test_other_forms_and_questions_do_not_get_it(self):
        self.fill()
        self.assertNotIn("## Dates and gaps", self.text("what is the name of the boat"))
        named = self.text("Which came first, the island trip or the paint?", top_k=3)
        self.assertNotIn("## Dates and gaps", named)
        packet = self.brief("Which came first, the island trip or the paint?")
        self.assertNotIn("dates_and_counts", self.receipt(packet))
        self.assertNotIn("Dates and gaps", json.dumps(packet))

    def test_the_section_is_counted_in_the_budget_and_the_briefing_replays(self):
        self.fill()
        query = "Which came first, the island trip or the paint?"
        packet = self.brief(query, format="text", max_output_tokens=900, dates_and_counts="on")
        self.assertLessEqual(packet["usage"]["output_tokens"], 900)
        output = []
        Retrieval(self.store).execute(
            self.owner,
            {
                "version": 1,
                "incarnation": self.store.incarnation,
                "action": "replay",
                "args": {"project": "q", "receipt": packet["receipt"]},
            },
        ).emit(output.append)
        self.assertEqual(json.loads(output[0]), packet)

    def test_a_record_the_reader_may_not_read_is_not_in_the_section(self):
        self.fill()
        self.capture(
            "d", "Hidden island trip note.", readers=["someone-else"], observed=at(2023, 1, 5)
        )
        self.assertNotIn("2023-01-05", self.text("Which came first, the island trip or the paint?"))


class LocalSectionTests(SectionCases, unittest.TestCase):
    setUp = knowledge.KnowledgeTests.setUp
    tearDown = knowledge.KnowledgeTests.tearDown


class PostgresSectionTests(SectionCases, pg.NativeFixture):
    pass


if __name__ == "__main__":
    unittest.main()
