"""The reader comparison of the section of dates and counts (roadmap P10-4): both arms' texts are the
same but for the section, the days to the reference are those of the question's date, every call is
announced first and capped by the ledger, a rerun asks nothing twice, a failed call is lost and not
repeated, and the analysis counts as declared. Invented records and fake commands only: no model call,
no dataset."""

import argparse
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "benchmarks"))

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")

import dates_reader_comparison as drc  # noqa: E402
import longhaul_benchmark as lb  # noqa: E402

BRIEFING = """# What I remember

1. **[g1]** Went on the harbour trip.
2. **[g2]** Visited the market.
3. **[g3]** Rowed on the lake.

## Dates and gaps (from the items above)

_Observation days (UTC), oldest first. `prev`: days from the line above; `ref`: days to the briefing's date, Sat 2024-04-13. No answer is given._
- Mon 2024-03-04 · g2, g3 · start · 40 d to ref
- Sat 2024-03-16 · g1 · +12 d prev · 28 d to ref

## Sources
- [g1] obs_1, source notes, observed 2024-03-16 09:00 UTC
"""

ITEM = {
    "question_id": "q1",
    "question_type": "temporal-reasoning",
    "question": "Which came first?",
    "question_date": "2024/03/20 (Wed) 10:00",
    "answer": "the market",
}

# The fake reader answers ANSWER-WITH when the section is in its prompt, else ANSWER-WITHOUT; the fake
# judge says yes to the first and no to the second; one line a call is added to the counter file.
COMMAND = """import sys
text = sys.stdin.read()
open(sys.argv[2], "a").write(sys.argv[1] + "\\n")
if sys.argv[1] == "reader":
    print("ANSWER-WITH" if "Dates and gaps" in text else "ANSWER-WITHOUT")
elif sys.argv[3:] == ["fail"]:
    sys.exit(3)
else:
    print("maybe" if sys.argv[3:] == ["unparsed"] else ("yes" if "to grade: ANSWER-WITH\\n" in text else "no"))
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="mk-drc-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "fake.py").write_text(COMMAND)
        self.counter = self.dir / "calls.txt"

    def command(self, role, mode=""):
        return f"{sys.executable} {self.dir / 'fake.py'} {role} {self.counter} {mode}".strip()

    def args(self, cap, judge_mode="", repeats=1):
        return argparse.Namespace(
            reader_command=self.command("reader"),
            judge_command=self.command("judge", judge_mode),
            calls=cap,
            ledger=self.dir / "ledger.jsonl",
            results_dir=self.dir / "results",
            repeats=repeats,
        )

    def calls(self):
        return self.counter.read_text().split() if self.counter.exists() else []


class ArmsTests(Case):
    def test_arms_differ_only_by_the_section_and_the_reference_is_the_questions_date(self):
        arms = drc.arms_of(ITEM, BRIEFING)
        self.assertNotIn("Dates and gaps", arms["without"])
        self.assertIn("Sources", arms["without"])
        self.assertEqual(drc.without(arms["with"]), arms["without"])
        self.assertIn("the briefing's date, Wed 2024-03-20", arms["with"])
        self.assertIn("- Mon 2024-03-04 · g2, g3 · start · 16 d to ref", arms["with"])
        self.assertIn("- Sat 2024-03-16 · g1 · +12 d prev · 4 d to ref", arms["with"])

    def test_a_day_after_the_questions_date_is_after_ref(self):
        text = drc.dated_at(BRIEFING, drc.dc.parse_day("2024-03-10"))
        self.assertIn("6 d after ref", text)
        self.assertIn("6 d to ref", text)

    def test_both_prompts_are_built_alike(self):
        arms = drc.arms_of(ITEM, BRIEFING)
        a, b = (drc.lme.reader_prompt(ITEM, arms[k]) for k in ("with", "without"))
        self.assertEqual(
            a.replace(arms["with"], "X").replace(arms["without"], "X"),
            b.replace(arms["with"], "X").replace(arms["without"], "X"),
        )


class LedgerTests(Case):
    def test_every_call_is_announced_first_and_a_rerun_asks_nothing_twice(self):
        args = self.args(4)
        rows = drc.measure([(ITEM, BRIEFING)], args, True)
        self.assertEqual(len(self.calls()), 4)
        events = [json.loads(x)["ev"] for x in args.ledger.read_text().splitlines()]
        self.assertEqual(
            events,
            ["reader_start", "reader_end", "judge_start", "judge_end"] * 2,
        )
        self.assertEqual(rows[0]["verdicts"], {"with": [True], "without": [False]})
        again = drc.measure([(ITEM, BRIEFING)], args, True)
        self.assertEqual(again, rows)
        self.assertEqual(len(self.calls()), 4)

    def test_the_ledger_caps_the_calls_across_invocations(self):
        args = self.args(3)
        with self.assertRaises(lb.CallCapReached):
            drc.measure([(ITEM, BRIEFING)], args, True)
        self.assertEqual(len(self.calls()), 3)
        starts = [x for x in args.ledger.read_text().splitlines() if "_start" in x]
        self.assertEqual(len(starts), 3)
        with self.assertRaises(lb.CallCapReached):  # a new invocation does not get new calls
            drc.measure([(ITEM, BRIEFING)], args, True)
        self.assertEqual(len(self.calls()), 3)

    def test_an_interrupted_call_is_lost_and_never_asked_again(self):
        args = self.args(4)
        lb.ledger_note(str(args.ledger), ev="reader_start", arm="with", qid="q1")  # died here
        rows = drc.measure([(ITEM, BRIEFING)], args, True)
        self.assertEqual(rows[0]["lost"], {"with": "reader"})
        # the other arm's reader and judge only: no judge is asked about a lost answer
        self.assertEqual(self.calls(), ["reader", "judge"])
        self.assertEqual(drc.summarise(rows)["paired"], 0)

    def test_a_failed_judge_is_lost_and_not_retried_and_an_unparsed_reply_is_wrong(self):
        rows = drc.measure([(ITEM, BRIEFING)], self.args(4, "fail"), True)
        self.assertEqual(rows[0]["lost"], {"with": "judge", "without": "judge"})
        self.assertEqual(self.calls().count("judge"), 2)
        shutil.rmtree(self.dir / "results")
        (self.dir / "ledger.jsonl").unlink()
        rows = drc.measure([(ITEM, BRIEFING)], self.args(4, "unparsed"), True)
        report = drc.summarise(rows)
        self.assertEqual(report["unparsed"], [("q1", "with"), ("q1", "without")])
        self.assertEqual(report["correct_with"], 0)
        self.assertEqual(report["paired"], 1)


class SummaryTests(unittest.TestCase):
    def row(self, qid, kind, with_, without, lost=None):
        return {
            "id": qid,
            "type": kind,
            "verdicts": {"with": [with_], "without": [without]},
            "lost": lost or {},
        }

    def test_changed_questions_by_direction_and_the_exact_sign_test(self):
        rows = [self.row(f"h{i}", "temporal-reasoning", True, False) for i in range(5)]
        rows += [self.row("x", "multi-session", False, True)]
        rows += [
            self.row("t", "multi-session", True, True),
            self.row("n", "multi-session", False, False),
        ]
        rows += [self.row("l", "multi-session", True, False, {"with": "judge"})]
        report = drc.summarise(rows)
        self.assertEqual(report["paired"], 8)
        self.assertEqual([i for i, _ in report["helped"]], ["h0", "h1", "h2", "h3", "h4"])
        self.assertEqual(report["harmed"], [("x", "multi-session")])
        self.assertAlmostEqual(report["sign_test_p"], 2 * 7 / 64)  # 6 discordant, 1 against
        self.assertEqual(report["by_type"]["multi-session"]["correct_with"], 1)
        self.assertEqual(report["by_type"]["multi-session"]["correct_without"], 2)
        self.assertEqual(report["lost"], [("l", "with", "judge")])


if __name__ == "__main__":
    unittest.main()
