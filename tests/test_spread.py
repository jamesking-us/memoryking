"""The sessions-first rule of candidate selection (`domain.spread`), on its own."""

import unittest

from memoryking.domain import spread


class SpreadTests(unittest.TestCase):
    def test_the_hooks_key_names_the_session_and_other_keys_name_none(self):
        key = "hp-0123456789abcdef-1a00-3f2e1d0c9b8a"
        self.assertEqual("owner\n0123456789abcdef", spread.session_of("owner", key))
        tool = "hp-0123456789abcdef-t1a00-2-3f2e1d0c9b8a"
        self.assertEqual(spread.session_of("owner", key), spread.session_of("owner", tool))
        self.assertNotEqual(spread.session_of("owner", key), spread.session_of("other", key))
        for other in ("note-1", "hp-xyz-1", "hp-0123456789ABCDEF-1", "", None):
            self.assertIsNone(spread.session_of("owner", other))

    def test_first_parts_come_first_in_the_order_found_and_siblings_keep_their_order(self):
        found = [("a1", "A"), ("a2", "A"), ("b1", "B"), ("n", None), ("a3", "A"), ("c1", "C")]
        self.assertEqual(["a1", "b1", "n", "c1", "a2", "a3"], spread.sessions_first(found))

    def test_records_of_no_session_keep_their_order(self):
        found = [(f"r{i}", None) for i in range(5)]
        self.assertEqual([r for r, _ in found], spread.sessions_first(found))

    def test_count_counts_a_session_once_and_a_lone_record_as_one(self):
        self.assertEqual(4, spread.count(["A", "A", None, "B", None, "B"]))
        self.assertEqual(0, spread.count([]))


if __name__ == "__main__":
    unittest.main()
