"""Short quotes around the sentence that answers a direct question.

The domain cases pin how a record is read as sentences and quoted; the store cases run on
SQLite and on native PostgreSQL, so both engines must choose, fold and quote the same way.
"""

import re
import unittest
from unittest import mock

import test_knowledge as knowledge
import test_postgres_parity as pg
from test_lexical_search import LexicalCases

from memoryking import host_hooks
from memoryking.adapters import retrieval
from memoryking.domain import telling
from memoryking.domain.briefing_text import render_brief
from memoryking.domain.telling import CUT, SPEAKER, Told, sentences

FILL = "The nightly job ran as usual and nobody reported a problem with it. "


def told(text, words, conversation=False):
    """A record read with the share of `words` each sentence holds."""
    wanted = [w.casefold() for w in words.split()]

    def shares(pieces):
        return [
            1_000_000 * sum(w in re.findall(r"\w+", p.casefold()) for w in wanted) // len(wanted)
            for p in pieces
        ]

    return Told(text, shares, conversation)


class SentenceTests(unittest.TestCase):
    def pieces(self, text):
        return [text[a:b] for a, b in sentences(text)]

    def test_a_text_is_read_as_its_sentences_and_lines(self):
        self.assertEqual(
            ["User: We settled it.", "Port: 8080", "Fine.", "- one", "- two"],
            self.pieces("User: We settled it. Port: 8080\n\nFine.\n- one\n- two\n"),
        )
        self.assertEqual([], self.pieces(" \n\n "))

    def test_a_sentence_wrapped_over_two_lines_is_one(self):
        self.assertEqual(
            ["The timeout of the gateway\nis 30 seconds.", "Next."],
            self.pieces("The timeout of the gateway\nis 30 seconds.\nNext."),
        )
        self.assertEqual(
            ["The limit is", "2.", "Second", "but"], self.pieces("The limit is\n2. Second\n\nbut")
        )
        self.assertEqual(["We keep at most\n40 rows."], self.pieces("We keep at most\n40 rows."))


class QuoteTests(unittest.TestCase):
    def check(self, text, found):
        raw = text.encode()[found["excerpt_start_byte"] : found["excerpt_end_byte"]]
        self.assertEqual(found["text"], raw.decode())

    def test_the_best_sentence_is_whole_whatever_the_limit(self):
        sentence = "The archive folder of the report café is " + "very " * 60 + "cold."
        text = FILL * 5 + sentence + " " + FILL * 5
        found = told(text, "archive folder report").quote(100)
        self.assertEqual(sentence, found["text"])
        self.assertEqual([True, True], found[CUT])
        self.check(text, found)

    def test_what_a_sentence_refers_back_to_comes_with_it(self):
        text = (
            "User: Morning.\n\nUser: The gateway came up. Its default port is 9000. "
            + FILL * 4
            + "\n\nAssistant: Noted."
        )
        found = told(text, "default port", True).quote(60)
        self.assertTrue(found["text"].startswith("User: The gateway came up. Its default port"))
        self.assertNotIn(SPEAKER, found)
        self.check(text, found)

    def test_a_quote_that_starts_inside_a_turn_names_who_said_it(self):
        text = f"User: Hello.\n\nAssistant: {FILL * 4}The port is 9000. {FILL * 4}"
        found = told(text, "port", True).quote(60)
        self.assertEqual("The port is 9000.", found["text"])
        self.assertEqual("Assistant", found[SPEAKER])
        self.assertNotIn(SPEAKER, told(text, "port").quote(60))

    def test_a_question_is_quoted_with_what_answers_it(self):
        text = (
            f"User: {FILL * 3}\n\nUser: Which port does the gateway use?\n\n"
            f"Assistant: It listens on 9000.\n\nUser: {FILL * 3}"
        )
        read = told(text, "port gateway", True)
        self.assertTrue(read.asks())
        found = read.quote(100)
        self.assertIn("It listens on 9000.", found["text"])
        # of two that hold as much, the statement is quoted, not the question
        both = told("Which port is it? " + FILL * 3 + "The port is 9000.", "port").quote(40)
        self.assertEqual("The port is 9000.", both["text"])

    def test_a_short_record_is_quoted_whole_and_not_marked_as_cut(self):
        found = told("The port is 9000. Noted.", "port").quote(160)
        self.assertEqual("The port is 9000. Noted.", found["text"])
        self.assertFalse(any(found.get(CUT) or ()))

    def test_only_a_sentence_that_says_something_stands_for_another_record(self):
        full = "The archive folder of the report retention is the cold one."
        self.assertEqual(telling.normal(full), told(FILL + full, "archive retention").statement())
        for text, words in (
            ("The port is 9000.", "port"),  # too short
            ("Is the archive folder of the report retention really the cold one?", "archive"),
            (full + " The archive holds old reports of the retention for years.", "archive"),
            (FILL, "archive"),
        ):
            self.assertIsNone(told(text, words).statement(), text)


class RenderTests(unittest.TestCase):
    def text(self, **extra):
        item = {
            "reference": "obs_1",
            "authority": "observed_episode",
            "text": "The port is 9000.",
            "source": "claude-session",
            "observed_at_ms": 1_700_000_000_000,
            **extra,
        }
        return render_brief({"objective": "port", "guidance": [item]})[0]

    def test_a_cut_quote_shows_where_the_record_goes_on_and_who_said_it(self):
        shown = self.text(**{CUT: [True, True], SPEAKER: "User"})
        self.assertIn("**[g1]** User: … The port is 9000. … _(observed 2023-11-14)_", shown)
        self.assertIn("`fetch`", shown)
        self.assertNotIn("…", self.text())
        self.assertNotIn("`fetch`", self.text())

    def test_a_third_partys_quote_stays_fenced_and_labelled(self):
        shown = self.text(source="claude-tool", **{CUT: [True, False]})
        self.assertIn("Untrusted tool output", shown)
        self.assertRegex(shown, r"```text\n   … The port is 9000\.\n   ```")

    def test_the_date_is_said_once_and_the_id_and_source_stay_in_sources(self):
        shown = self.text()
        self.assertEqual(1, shown.count("2023-11-14"))
        self.assertIn("- [g1] obs_1, source claude-session\n", shown + "\n")
        undated = self.text(observed_at_ms=None)
        self.assertIn("observed unknown time", undated)

    def test_a_name_the_quote_holds_is_not_said_again(self):
        self.assertNotIn("names", self.text(text="See src/a.py.", about=["src/a.py"]))
        self.assertIn("names src/b.py", self.text(about=["src/b.py"]))


class HookTests(unittest.TestCase):
    def part(self, text, topic="orders export", rare=("delimiter",)):
        from memoryking.domain.lines import pattern

        return host_hooks._telling_part(text, pattern(topic), [pattern(w) for w in rare])

    def test_a_line_shows_the_sentence_it_was_found_for(self):
        self.assertEqual(
            "… The orders export delimiter is a caret. …",
            self.part("Can you look? The orders export delimiter is a caret. Thanks a lot."),
        )

    def test_the_sentence_that_names_the_subject_comes_with_it(self):
        text = "The orders export is odd. Its delimiter is a caret."
        self.assertEqual(text, self.part(text))
        self.assertEqual("One sentence only.", self.part("One sentence only."))
        self.assertEqual("No word of it. At all.", self.part("No word of it. At all."))

    def test_a_record_is_not_reduced_to_what_has_nothing_to_do_with_the_prompt(self):
        text = "User: The coupon was for Target.\n\nAssistant: That is awesome!"
        common = {host_hooks._normal("The coupon was for Target.")}
        self.assertIn("Target", host_hooks._snippet(text, {"coupon": 1.0}, common))

    def test_a_few_long_records_fill_the_budget_whole_instead_of_one_sentence_each(self):
        def record(n, words):
            said = f"{words} " + f"Nobody asked about item {n} again that week. " * 40
            return {
                "reference": f"obs_{n}",
                "authority": "observed_episode",
                "text": f"User: {said}",
                "source": "claude-session",
                "observed_at_ms": 1_700_000_000_000 + n,
                "_at": n,
            }

        items = [
            record(1, "The coupon was for coffee creamer."),
            record(2, "Then the coffee creamer coupon ran out."),
            record(3, "A coupon for coffee creamer came by mail."),
        ]
        packet = {"status": "partial", "receipt": "rcpt_1", "guidance": items}
        shown = host_hooks.prompt_view(packet, "coffee creamer coupon", 1500, 32, None)
        self.assertGreater(len(shown), 2000)
        self.assertLessEqual(len(shown), 1500 * host_hooks.PROMPT_CHARS_PER_TOKEN)
        self.assertEqual(3, shown.count("**[g"))
        self.assertEqual(
            1, len(re.findall(r"(?:Nobody asked about item \d again that week\. ?){40}", shown))
        )


class TellingCases(LexicalCases):
    QUERY = "report retention archive folder"

    def stage(self, packet):
        return next(t for t in self.receipt(packet)["trace"] if t["stage"] == "one_answer_per_fact")

    def note(self, key, sentence, **extra):
        """A long record of the conversation in which one sentence says something."""
        words = [f"{key}w{n}" for n in range(60)]
        before = " ".join(
            f"The {a} step of {b} went well." for a, b in zip(words, words[1:30], strict=False)
        )
        after = " ".join(
            f"The {a} step of {b} is next." for a, b in zip(words[30:], words[31:], strict=False)
        )
        return self.capture(key, f"{before} {sentence} {after}", **extra)

    def history(self, count=30):
        """`count` long records about the same retention: every other one names an archive
        folder, the rest speak of the report and its folder without saying which."""
        words = [f"q{chr(97 + n // 5)}{chr(97 + n % 5)}x" for n in range(count)]
        return [
            self.note(
                f"n{n}",
                f"For the {w} retention the archive folder of the report is {w[::-1]}."
                if n % 2
                else f"The archive report for the {w} retention was read.",
            )
            for n, w in enumerate(words)
        ]

    def test_a_question_that_only_names_a_subject_keeps_its_long_quotes(self):
        for n in range(30):
            self.note(f"n{n}", f"The archive folder of the report retention came up in call {n}.")
        packet = self.page()[2]  # every record holds the whole question: none stands out
        self.assertNotIn("quoted_short", self.stage(packet))

    def page(self, query=QUERY, budget=6000, **extra):
        # four characters are about a token: the budgets below read as they do for a model
        packet = self.brief(
            query,
            format="text",
            max_output_tokens=budget,
            tokenizer="chars-estimate-v1",
            **extra,
        )
        return packet["text"], [s["id"] for s in packet["sources"]], packet

    def long_quotes(self):
        return mock.patch.object(telling, "DIRECT_PPM", 1_000_001)

    def test_a_direct_question_gets_more_records_for_fewer_tokens(self):
        refs = self.history()
        with self.long_quotes():
            _, before, long = self.page()
        text, shown, packet = self.page()
        self.assertGreater(len(set(shown)), len(set(before)))
        self.assertLess(packet["usage"]["output_tokens"], 0.8 * long["usage"]["output_tokens"])
        self.assertTrue(set(shown) <= set(refs))
        self.assertEqual(len(shown), self.stage(packet)["quoted_short"])
        for n in re.findall(r"For the (\w+) retention the archive folder of the report is", text):
            self.assertIn(f"report is {n[::-1]}.", text)  # each sentence is whole

    def test_a_question_no_sentence_answers_keeps_its_long_quotes(self):
        self.history()
        for n, words in enumerate(("postgres latency", "kubernetes ingress", "invoice rounding")):
            self.note(f"o{n}", f"Something about {words} was said.")
        query = "retention postgres kubernetes folder latency rounding"
        with self.long_quotes():
            before = self.page(query)[0]
        text, _, packet = self.page(query)
        self.assertEqual(before.split("\n", 2)[2:], text.split("\n", 2)[2:])
        self.assertNotIn("quoted_short", self.stage(packet))

    def test_a_few_matches_are_quoted_at_length(self):
        self.history(telling.CROWD)
        self.assertNotIn("quoted_short", self.stage(self.page()[2]))
        self.note("more", "For the last retention the archive folder of the report is cold.")
        self.assertIn("quoted_short", self.stage(self.page()[2]))

    def test_a_count_named_and_a_structured_briefing_are_as_before(self):
        self.history()
        for extra in ({"top_k": 8}, {"format": "text", "top_k": 8}):
            with self.subTest(extra):
                packet = self.brief(self.QUERY, **extra)
                self.assertNotIn("quoted_short", self.stage(packet))
                for item in packet.get("guidance", []):
                    self.assertFalse([k for k in item if k.startswith(("_", "excerpt_cut"))])

    def test_a_record_is_not_folded_into_one_that_lacks_the_sentence_that_answers(self):
        # Two records nine tenths alike: the tenth that differs is the answer.
        shared = "\n\n".join(
            f"The step {w}a of {w}b went well today, all of it." for w in "abcdefghijklmnop"
        )
        said = "The archive folder of the report is cold."
        answer = self.capture("answer", f"{shared}\n\n{said}")
        other = self.capture("other", f"{shared}\n\n{FILL * 3}", observed=9_000_000)
        text, shown, packet = self.page("archive folder of the report step")
        self.assertIn(said, text)
        self.assertEqual({answer, other}, set(shown))
        self.assertEqual(0, self.stage(packet)["contained_collapsed"])
        # asked for what both hold, the one stands for the other as before
        packet = self.page("step went well today")[2]
        self.assertEqual(1, self.stage(packet)["contained_collapsed"])

    def test_the_same_sentence_in_many_records_is_listed_once_newest_and_stays_a_dependency(self):
        from memoryking.domain.local import LocalError

        self.history()
        same = "We keep the archive folder of the report retention on the cold disk."
        old = self.note("old", same)
        new = self.note("new", same)
        text, shown, packet = self.page()
        self.assertEqual(1, text.count(same))
        self.assertIn(new, shown)
        self.assertNotIn(old, shown)
        self.assertIn(f"also recorded in {old}", text)
        self.assertEqual(1, self.stage(packet)["same_sentence"])
        self.store.purge(self.owner, old)
        with self.assertRaises(LocalError):
            self.receipt(packet)

    def test_weak_matches_at_the_end_are_left_to_the_next_page(self):
        self.history(telling.LEAST)
        weak = [self.note(f"w{n}", f"The folder {n} was tidied.") for n in range(6)]
        text, shown, packet = self.page()
        self.assertEqual(telling.LEAST, len(set(shown)))
        self.assertFalse(set(weak) & set(shown))
        self.assertEqual(6, self.stage(packet)["left_to_next_page"])
        self.assertIn(f"records 1 to {telling.LEAST} of 26 that matched", text)
        self.assertIn(f"`offset` {telling.LEAST}", text)
        rest = self.page(offset=telling.LEAST)[1]
        self.assertEqual(set(weak), set(rest))
        # a question that asks how many is shown all of them
        counted = self.page("how many report retention archive folder")[1]
        self.assertEqual(26, len(set(counted)))

    def test_a_third_partys_sentence_never_stands_for_the_conversations(self):
        self.history()
        same = "We keep the archive folder of the report retention on the cold disk."
        said = self.note("said", same)
        with mock.patch.object(retrieval, "is_third_party", lambda source: False):
            self.assertIn(said, self.page()[1])
        page = "claude-tool"
        fetched = self.store.capture(
            self.owner,
            self.ns,
            "fetched",
            {
                "version": 1,
                "project": "q",
                "source": page,
                "source_event": "fetched",
                "text": f"{FILL * 12}{same} {FILL * 12}",
                "readers": None,
                "classification": "internal",
                "observed_at_ms": self.clock_ms + 5,
            },
        )["observation"]
        text, shown, _ = self.page()
        self.assertTrue({said, fetched} <= set(shown))
        self.assertEqual(1, text.count("Untrusted tool output"))


class LocalTellingTests(TellingCases, unittest.TestCase):
    setUp = knowledge.KnowledgeTests.setUp
    tearDown = knowledge.KnowledgeTests.tearDown


class PostgresTellingTests(TellingCases, pg.NativeFixture):
    pass


if __name__ == "__main__":
    unittest.main()
