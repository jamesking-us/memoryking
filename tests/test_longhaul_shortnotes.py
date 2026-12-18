"""The synthetic store of short notes (roadmap P13-3) and `resume` on its saved task (P13-4).

No agent and no model. The generator must make a store of the field store's shape from a seed,
plant each question's records where the probe can judge them, and keep the never-discussed
words out of it; and `resume` on the task the store's agent saved for three months must fit
its default budget, keep the essentials whole and name what it left out.
"""

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "benchmarks" / "longhaul"))

import shortnotes as sn  # noqa: E402


class GeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = sn.generate(1)

    def test_the_store_has_the_field_store_shape(self):
        shape = sn.shape(self.store)
        self.assertEqual(sn.FIELD_NOTES, shape["notes"])
        self.assertEqual(list(sn.FIELD_MONTHS), shape["months"])
        for key, field in (("under_2k", 1567), ("2k_16k", 718), ("over_16k", 10)):
            self.assertLessEqual(abs(shape[key] - field), max(3, field * 0.03), key)
        self.assertLessEqual(abs(shape["sources"] - sn.FIELD_SOURCES), sn.FIELD_SOURCES * 0.05)
        self.assertGreater(shape["sources_with_one"], shape["sources"] / 2)

    def test_a_seed_makes_the_same_store_every_time(self):
        again = sn.generate(1)
        self.assertEqual([n.text for n in self.store.notes], [n.text for n in again.notes])
        self.assertNotEqual(
            [n.text for n in self.store.notes[:50]], [n.text for n in sn.generate(2).notes[:50]]
        )

    def test_each_question_has_its_records_planted_and_the_never_discussed_words_are_absent(self):
        self.assertEqual(
            sn.PER_KIND, {k: sum(f.kind == k for f in self.store.facts) for k in sn.KINDS}
        )
        needed = self.store.needed()
        for fact in self.store.facts:
            if fact.kind == "never":
                self.assertNotIn(fact.key, needed)
                text = "\n".join(n.text for n in self.store.notes)
                for word in fact.absent:
                    self.assertIsNone(re.search(rf"\b{re.escape(word)}\b", text, re.I), word)
                continue
            spots = needed[fact.key]
            self.assertEqual(len(fact.statements), len(spots), fact.key)
            for sentence, spot in zip(fact.statements, spots, strict=True):
                self.assertGreaterEqual(sn.at(self.store.notes[spot].text, sentence), 0)
            if fact.kind == "changed":
                times = [self.store.notes[n].observed_ms for n in spots]
                self.assertEqual(sorted(times), times, "each value is newer than the last")

    def test_the_judge_reads_order_parts_and_silence(self):
        changed = next(f for f in sn.FACTS if f.kind == "changed")
        old, new = changed.statements[0], changed.statements[-1]
        self.assertTrue(sn.judge(changed, f"{new}\n{old}", 2, "ready", "recall")["found"])
        late = sn.judge(changed, f"{old}\n{new}", 2, "ready", "recall")
        self.assertFalse(late["found"])
        self.assertTrue(late["current_shown"])
        parts = next(f for f in sn.FACTS if f.kind == "adding_up")
        half = sn.judge(parts, parts.statements[0], 1, "ready", "recall")
        self.assertEqual((False, 1), (half["found"], half["parts"]))
        never = next(f for f in sn.FACTS if f.kind == "never")
        self.assertTrue(sn.judge(never, "", 0, "no_relevant_memory", "recall")["found"])
        self.assertFalse(sn.judge(never, "x", 3, "ready", "recall")["found"])
        self.assertTrue(sn.judge(never, "", 0, "ready", "grep")["found"])


class ResumeTests(unittest.TestCase):
    """The task the store's agent saved 48 times over three months, written through the lean
    `save_progress` tool as `shortnotes` writes it; its whole resume needs more than the
    default budget of 12,000 tokens (on seeds 1 to 5, 12,488 to 14,095 counted exactly)."""

    def test_resume_on_the_saved_task_fits_its_default_budget_and_names_what_it_left_out(self):
        from longhaul.systems import memoryking as mk
        from longhaul.systems.base import Scope

        from memoryking import lean
        from memoryking.sdk import LocalClient

        saves = sn.progress(1)
        root = Path(tempfile.mkdtemp(prefix="mk-sn-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, root, True)
        system = mk.create()
        system.prepare(root)
        try:
            clock = system._start_inprocess(saves[0][0])
            credential = system._credential(Scope(sn.USER, sn.PROJECT, sn.AGENT))
            client = LocalClient(system.socket, credential, sn.PROJECT)
            for when, arguments in saves:
                clock.advance_to(when)
                lean.call(client, "save_progress", arguments)
            last = {}
            for _, arguments in saves:
                last.update(arguments)
            fitted = lean.call(client, "resume", {"task": sn.TASK})
            whole = fitted["omitted_for_budget"]["budget_to_include"]
            everything = lean.call(client, "resume", {"task": sn.TASK, "budget": whole})
        finally:
            system.close()
        # The whole task does not fit the default; the reply does, and is not refused.
        self.assertGreater(whole, sn.RESUME_BUDGET)
        self.assertEqual("ready", fitted["status"])
        self.assertLessEqual(fitted["usage"]["output_tokens"], sn.RESUME_BUDGET)
        text = fitted["text"]
        # The essentials are whole: where it stands, every next action, constraint and blocker.
        flat = sn.flat(text)
        for item in [last["current_state"], *last["next_actions"], *last["hard_constraints"]]:
            self.assertIn(sn.flat(item), flat)
        for item in last.get("blockers", []):
            self.assertIn(sn.flat(item), flat)
        # What was left out is named first, with the budget that shows it all.
        self.assertLess(text.index("## Left out for budget"), text.index("## Where it stands"))
        self.assertIn(f"about {whole} tokens", text)
        sections = fitted["omitted_for_budget"]["sections"]
        self.assertTrue(sections)
        for name, cell in sections.items():
            self.assertLess(cell["shown"], cell["of"], name)
        findings = last["findings"]
        shown = [f for f in findings if sn.flat(f) in flat]
        self.assertEqual(findings[len(findings) - len(shown) :], shown, "the latest are kept")
        # With that budget, everything is there and nothing is said to be left out.
        self.assertEqual("ready", everything["status"])
        self.assertNotIn("Left out for budget", everything["text"])
        self.assertNotIn("omitted_for_budget", everything)
        every = sn.flat(everything["text"])
        for item in findings:
            self.assertIn(sn.flat(item), every)


if __name__ == "__main__":
    unittest.main()
