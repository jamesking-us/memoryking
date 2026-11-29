"""A later note that corrects an earlier one is listed before it and the earlier one is labelled.

The domain cases pin the rule (`domain/restatement.py`), including what it must not link; the
store cases run on SQLite and on native PostgreSQL, so both engines list, label, authorize and
retire the briefing the same way.
"""

import unittest
from contextlib import contextmanager

import test_knowledge as knowledge
import test_postgres_parity as pg
from test_lexical_search import LexicalCases

from memoryking.domain.local import LocalError
from memoryking.domain.restatement import MARKED, RESTATED, later_first, replaces

OLD = "The importer timeout is 60 seconds."


class RestatementRuleTests(unittest.TestCase):
    def test_a_note_that_marks_itself_as_a_change_and_names_the_subject_replaces(self):
        for newer in (
            "Correction: the importer timeout is now 30 seconds.",
            "Update: importer timeout is 30 seconds.",
            "We changed the importer timeout from 60 seconds to 30 seconds.",
            "The importer timeout is no longer 60 seconds; it is 30 seconds.",
            "Actually, scratch that: 30 seconds is the importer timeout.",
            "We switched the importer timeout to 30 seconds.",
            "After the review on Friday the team agreed that from now on the importer timeout"
            " is 30 seconds for every environment we run.",
        ):
            self.assertEqual(MARKED, replaces(OLD, newer), newer)

    def test_the_same_sentence_with_another_value_is_a_restatement(self):
        self.assertEqual(RESTATED, replaces(OLD, "The importer timeout is 30 seconds."))
        self.assertEqual(
            RESTATED, replaces("The deploy window is Tuesday.", "The deploy window is Thursday.")
        )

    def test_notes_that_add_or_differ_in_subject_replace_nothing(self):
        for newer in (
            "The importer retention is 7 days.",  # another property
            "The importer timeout is 60 seconds and the importer retention is 7 days.",  # adds
            "The importer timeout is 60 seconds.",  # the same again
            "Update: the exporter timeout is now 30 seconds.",  # another thing
            "Update: the importer timeout is still 60 seconds, the retention is 7 days.",
            "In staging the importer timeout is 30 seconds.",  # a narrower subject
            "Looking at the importer now.",  # `now` that is not a change
            "Done. I updated the importer, the tests pass and I did not change the timeout.",
            "The importer timeout is 30 seconds. The exporter timeout is 10 seconds.",
            "importer uses 30 seconds.",  # one shared word is no subject
        ):
            self.assertIsNone(replaces(OLD, newer), newer)

    def test_numbered_identifiers_are_different_subjects(self):
        self.assertIsNone(replaces("PAY-142 is blocked on review.", "PAY-143 is blocked on legal."))
        self.assertIsNone(
            replaces(
                "Looking at gwc/retry.py now.",
                "Update: we no longer send the trace header; I updated gwc/net.py.",
            )
        )

    def test_the_same_statement_repeated_or_about_a_sibling_thing_is_not_a_change(self):
        said = (
            "Could you check the job runner log? We no longer write AUDIT lines in the job runner"
            " log; compliance dropped that requirement."
        )
        self.assertIsNone(
            replaces(
                said,
                "We settled this: We no longer write AUDIT lines in the job runner log; "
                "compliance dropped that requirement. Done.",
            )
        )
        self.assertIsNone(  # "is now fixed" is not a change of a value
            replaces(
                "It is now fixed: the prefix of the record identifiers is LDG, with no exceptions.",
                "It is now fixed: the prefix of the customer identifiers is TXN, with no exceptions.",
            )
        )
        self.assertIsNone(  # a word before the verb is the subject, not the value
            replaces(
                "Decision for the refunds export: the column delimiter is a tilde (~).",
                "Update: the column delimiter of the orders export is a tilde (~).",
            )
        )

    def test_two_statements_about_one_subject_are_not_two_values(self):
        self.assertIsNone(
            replaces(
                "Orders export: the column delimiter is a pipe, settled in the call.",
                "The orders export column delimiter is discussed in the weekly sync.",
            )
        )
        self.assertEqual(
            RESTATED,
            replaces(
                "The orders export delimiter is a pipe.", "The orders export delimiter is a tilde."
            ),
        )

    def test_a_scope_named_before_the_subject_is_a_narrower_thing(self):
        self.assertIsNone(
            replaces(OLD, "Update: in staging the importer timeout is now 30 seconds.")
        )
        self.assertEqual(
            MARKED, replaces(OLD, "Correction: for the importer the timeout is now 30 seconds.")
        )

    def test_a_scope_named_after_the_value_is_a_known_miss(self):
        # Documented limit: current behaviour, not a wish. The rule reads only a scope before the
        # verb, so this narrower update is still taken for a correction.
        self.assertEqual(
            MARKED, replaces(OLD, "Update: the importer timeout is now 30 seconds in staging.")
        )

    def test_a_correction_inside_longer_chatter_replaces_the_statement_it_corrects(self):
        self.assertEqual(
            MARKED,
            replaces(
                "Just confirming what we have: record identifiers, prefix: TXN.",
                "The record identifiers came up in standup again. Correction: the prefix of the"
                " record identifiers is LDG, not TXN as I said before.",
            ),
        )

    def test_a_marker_in_another_sentence_does_not_link_notes_about_the_same_file(self):
        self.assertIsNone(
            replaces(
                "I need a small change in the gateway client settings; nothing big.",
                "I need a small change in the gateway client timeouts; nothing big. "
                "Decision for the proxy: the delimiter is a pipe. Use that from now on.",
            )
        )

    def test_a_long_record_is_never_compared(self):
        self.assertIsNone(
            replaces(OLD + " " + "x " * 400, "Correction: importer timeout is now 30.")
        )
        self.assertIsNone(replaces(OLD, "Correction: importer timeout is now 30. " + "x " * 400))

    def test_later_first_moves_the_later_note_before_the_earlier_one_only(self):
        notes = [
            ("a", OLD, 10, 1, "project"),
            ("b", "The exporter retention is 7 days.", 11, 2, "project"),
            ("c", "Correction: the importer timeout is now 30 seconds.", 20, 3, "project"),
        ]
        order, replaced = later_first(notes)
        self.assertEqual(["c", "a", "b"], order)
        self.assertEqual({"a": ("c", MARKED)}, replaced)

    def test_a_note_does_not_replace_a_later_note_or_one_of_another_scope(self):
        later = [
            ("a", OLD, 20, 2, "project"),
            ("c", "Correction: the importer timeout is now 30 seconds.", 10, 1, "project"),
        ]
        self.assertNotIn("a", later_first(later)[1])
        other = [
            ("a", OLD, 10, 1, "project"),
            ("c", "Correction: the importer timeout is now 30 seconds.", 20, 2, "user"),
        ]
        self.assertEqual({}, later_first(other)[1])

    def test_a_chain_lists_the_newest_first(self):
        notes = [
            ("a", OLD, 10, 1, "project"),
            ("b", "Correction: the importer timeout is now 30 seconds.", 20, 2, "project"),
            ("c", "Correction: the importer timeout is now 15 seconds.", 30, 3, "project"),
        ]
        order, replaced = later_first(notes)
        self.assertEqual("c", order[0])
        self.assertCountEqual(["a", "b", "c"], order)
        self.assertEqual("c", replaced["a"][0])
        self.assertEqual("c", replaced["b"][0])


class LaterFirstSelectionTests(unittest.TestCase):
    def test_a_further_passage_or_third_party_item_is_never_read_as_a_note(self):
        from memoryking.adapters.retrieval import Retrieval
        from memoryking.domain.briefing import FURTHER

        def entry(ref, text, at, **extra):
            item = {
                "reference": ref,
                "authority": "observed_episode",
                "text": text,
                "observed_at_ms": at,
                "excerpt_start_byte": 0,
                "source_bytes": len(text.encode()),
                "source": "test",
                **extra,
            }
            return (0, ref, [item])

        old = entry("a", OLD, 1)
        for later in (
            entry(
                "b",
                "Correction: the importer timeout is now 30 seconds.",
                2,
                selection_reason=FURTHER,
            ),
            entry(
                "b", "Correction: the importer timeout is now 30 seconds.", 2, source="web-fetch"
            ),
        ):
            entries = [old, later]
            positions = {"a": 1, "b": 2}
            count = {"may_be_replaced": 0}
            got = Retrieval._later_first(entries, positions, count, lambda *a: None, {})
            self.assertEqual(["a", "b"], [e[1] for e in got])
            self.assertEqual(0, count["may_be_replaced"])


class RestatementCases(LexicalCases):
    NEW = "Correction: the importer timeout is now 30 seconds."

    def brief(self, query, credential=None, **extra):
        import json

        from memoryking.adapters.retrieval import Retrieval

        output = []
        with self.actor(credential) as store:
            Retrieval(store).execute(
                credential or self.owner,
                {
                    "version": 1,
                    "incarnation": self.store.incarnation,
                    "action": "brief",
                    "args": {
                        "project": "q",
                        "query": query,
                        "bindings": [{}],
                        "max_output_tokens": 6000,
                        "tokenizer": "utf8-byte-estimate-v1",
                        **extra,
                    },
                },
            ).emit(output.append)
        return json.loads(output[0])

    def listed(self, packet):
        return [(g["reference"], g.get("may_be_replaced_by")) for g in packet["guidance"]]

    def test_the_correction_is_listed_first_and_the_earlier_note_says_it_may_be_outdated(self):
        old = self.capture("old", OLD, observed=1_000)
        new = self.capture("new", self.NEW, observed=2_000)
        packet = self.brief("importer timeout")
        self.assertEqual([new, old], self.refs(packet))
        label = packet["guidance"][1]["may_be_replaced_by"]
        self.assertEqual([new], label["references"])
        self.assertEqual(1, label["count"])
        self.assertEqual(("marked_as_change", "unreviewed"), (label["basis"], label["review"]))
        self.assertNotIn("may_be_replaced_by", packet["guidance"][0])
        # Nothing is rewritten: both are quoted verbatim, and the older stays retrievable.
        self.assertEqual([self.NEW, OLD], [g["text"] for g in packet["guidance"]])
        trace = next(
            t for t in self.receipt(packet)["trace"] if t["stage"] == "one_answer_per_fact"
        )
        self.assertEqual(1, trace["may_be_replaced"])
        self.assertEqual(1, len(self.brief("importer timeout", top_k=1)["guidance"]))

    def test_a_note_that_adds_a_second_fact_changes_neither_order_nor_labels(self):
        old = self.capture("old", OLD, observed=1_000)
        more = self.capture("more", "The importer retention is 7 days.", observed=2_000)
        both = self.capture(
            "both",
            "The importer timeout is 60 seconds and the importer retention is 7 days.",
            observed=3_000,
        )
        packet = self.brief("importer timeout retention")
        self.assertEqual({old, more, both}, set(self.refs(packet)))
        self.assertTrue(all(label is None for _, label in self.listed(packet)))

    def test_an_earlier_observed_note_recorded_later_does_not_replace_a_newer_one(self):
        old = self.capture("old", OLD, observed=5_000)
        self.capture("backfilled", self.NEW, observed=1_000)
        packet = self.brief("importer timeout")
        self.assertIn(old, self.refs(packet))
        self.assertIsNone(dict(self.listed(packet))[old])

    def test_a_reader_who_cannot_see_the_correction_sees_no_label_and_no_order_change(self):
        reader = self.store.grant(self.owner, "reader", "q", ["read"])
        old = self.capture("old", OLD, observed=1_000)
        new = self.capture("new", self.NEW, observed=2_000, readers=["owner"])
        mine = self.brief("importer timeout")
        theirs = self.brief("importer timeout", credential=reader)
        self.assertEqual([new, old], self.refs(mine))
        self.assertIsNotNone(mine["guidance"][1]["may_be_replaced_by"])
        self.assertEqual([old], self.refs(theirs))
        self.assertNotIn("may_be_replaced_by", theirs["guidance"][0])
        self.assertNotIn(new, repr(theirs))
        self.assertNotIn("may_be_replaced_by", repr(theirs))

    def capture_from(self, key, text, source, observed):
        return self.store.capture(
            self.owner,
            self.ns,
            key,
            {
                "version": 1,
                "project": "q",
                "source": source,
                "source_event": key,
                "text": text,
                "readers": None,
                "classification": "internal",
                "observed_at_ms": observed,
            },
        )["observation"]

    def test_third_party_text_takes_part_in_no_pair(self):
        # A web page or tool result that says "Correction: ..." must not rank over a user's note,
        # and a third-party note is never labelled as outdated by a trusted one.
        old = self.capture_from("old", OLD, "test", 1_000)
        page = self.capture_from("page", self.NEW, "web-fetch", 2_000)
        packet = self.brief("importer timeout")
        self.assertEqual({old, page}, set(self.refs(packet)))
        self.assertEqual([old, page], self.refs(packet))
        self.assertTrue(all(label is None for _, label in self.listed(packet)))
        later = self.capture_from(
            "mine", "Correction: the importer timeout is now 15 seconds.", "test", 3_000
        )
        packet = self.brief("importer timeout")
        labels = dict(self.listed(packet))
        self.assertIsNone(labels[page])
        self.assertEqual([later], labels[old]["references"])

    def test_a_held_correction_neither_orders_nor_labels(self):
        from memoryking.adapters.trust import Trust

        old = self.capture("old", OLD, observed=1_000)
        new = self.capture("new", self.NEW, observed=2_000)
        with self.store.transaction() as decision:
            Trust(self.store).hold(self.tenant_id(), "q", new, "scraper", decision.evaluated_ms)
        packet = self.brief("importer timeout")
        self.assertEqual([old], self.refs(packet))
        self.assertNotIn("may_be_replaced_by", packet["guidance"][0])
        self.assertNotIn(new, repr(packet))

    def test_a_purged_correction_takes_its_label_and_the_briefing_that_used_it_with_it(self):
        old = self.capture("old", OLD, observed=1_000)
        new = self.capture("new", self.NEW, observed=2_000)
        packet = self.brief("importer timeout")
        self.assertEqual([new, old], self.refs(packet))
        self.assertIsInstance(self.replay(packet), bytes)
        self.store.purge(self.owner, new)
        with self.assertRaises(LocalError):
            self.replay(packet)
        after = self.brief("importer timeout")
        self.assertEqual([old], self.refs(after))
        self.assertNotIn("may_be_replaced_by", after["guidance"][0])

    def test_a_page_with_only_the_correction_depends_on_the_earlier_note_too(self):
        old = self.capture("old", OLD, observed=1_000)
        new = self.capture("new", self.NEW, observed=2_000)
        page = self.brief("importer timeout", top_k=1)
        self.assertEqual([new], self.refs(page))
        self.assertIsInstance(self.replay(page), bytes)
        self.store.purge(self.owner, old)
        with self.assertRaises(LocalError):
            self.replay(page)

    def test_every_page_of_a_query_has_the_same_order(self):
        old = self.capture("old", OLD, observed=1_000)
        mid = self.capture("mid", "The importer timeout was reviewed by the team.", observed=1_500)
        new = self.capture("new", self.NEW, observed=2_000)
        whole = self.refs(self.brief("importer timeout"))
        self.assertEqual({old, mid, new}, set(whole))
        self.assertLess(whole.index(new), whole.index(old))
        paged = []
        for offset in range(3):
            paged += self.refs(self.brief("importer timeout", top_k=1, offset=offset))
        self.assertEqual(whole, paged)

    def test_a_text_briefing_says_the_label_is_unreviewed(self):
        self.capture("old", OLD, observed=1_000)
        new = self.capture("new", self.NEW, observed=2_000)
        text = self.brief("importer timeout", format="text")["text"]
        self.assertIn("possibly outdated", text)
        self.assertIn(new, text)
        self.assertIn("unreviewed", text)

    def test_an_explicit_replacement_still_hides_the_old_record(self):
        old = self.capture("old", OLD, observed=1_000)
        new = self.store.capture(
            self.owner,
            self.ns,
            "new",
            {
                "version": 1,
                "project": "q",
                "source": "test",
                "source_event": "new",
                "text": self.NEW,
                "readers": None,
                "classification": "internal",
                "observed_at_ms": 2_000,
                "supersedes": old,
            },
        )["observation"]
        self.assertEqual([new], self.refs(self.brief("importer timeout")))

    def replay(self, packet):
        from memoryking.adapters.retrieval import Retrieval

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
        return output[0]


class LocalRestatementTests(RestatementCases, unittest.TestCase):
    @contextmanager
    def actor(self, credential):
        yield self.store

    setUp = knowledge.KnowledgeTests.setUp
    tearDown = knowledge.KnowledgeTests.tearDown


class PostgresRestatementTests(RestatementCases, pg.NativeFixture):
    pass


if __name__ == "__main__":
    unittest.main()
