"""The declared comparison of a Codex stage (`compare.py`, stage T15), on hand-made data."""

import itertools
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))

from longhaul import compare  # noqa: E402

NEW, OLD, LOG = "memoryking", "memoryking_0100", "log"


def run(arm, task, seed=101, tokens=1000, passed=True, rep=1):
    return {
        "arm": arm,
        "task": task,
        "history_seed": seed,
        "rep": rep,
        "passed": passed,
        "stream": {"input_tokens": tokens - 10 if tokens else None, "output_tokens": 10},
        "codex": {"session_file": {"usage": None}},
        "agent": {"seconds": 10.0},
        "_file": f"T1-2000-s{seed}-{task}-{arm}-cx-r{rep}.json",
    }


def rows(new, old, log=1000, new_fails=0, tasks=12, seeds=(101, 102, 103, 104)):
    """Every pair with these tokens, moved a little so that no two differences are equal; the
    first `new_fails` runs of the new version fail."""
    out, n = [], 0
    for task, seed in itertools.product(range(tasks), seeds):
        n += 1
        out += [
            run(NEW, f"t{task}", seed, new * 100 + n, passed=n > new_fails),
            run(OLD, f"t{task}", seed, old * 100 + 2 * n),
            run(LOG, f"t{task}", seed, log * 100 + 3 * n),
        ]
    return out


def compared(data, faults=(), planned=()):
    return compare.stage(data, Path("/nonexistent"), [NEW, OLD, LOG], set(faults), list(planned))


class SignedRankTests(unittest.TestCase):
    def brute(self, values):
        """Every pattern of signs, on the mean ranks."""
        kept = [v for v in values if v]
        size = [abs(v) for v in kept]
        ranks = [sum(s < x for s in size) + (sum(s == x for s in size) + 1) / 2 for x in size]
        smaller = min(
            sum(r for r, v in zip(ranks, kept, strict=True) if v > 0),
            sum(r for r, v in zip(ranks, kept, strict=True) if v < 0),
        )
        patterns = list(itertools.product((0, 1), repeat=len(kept)))
        below = sum(
            sum(r for r, up in zip(ranks, p, strict=True) if up) <= smaller for p in patterns
        )
        return min(1.0, 2 * below / len(patterns))

    def test_the_p_value_is_the_count_over_all_signs(self):
        for values in (
            [1, 2, 3, 4, 5],
            [1, -2, 3, 4, 5, 6, -7],
            [1, 1, -1, 2, 2, 3],
            [0, 0, 1, -2, 3],
            [-1, -1, -1, -1],
            [0.5, -0.25, 0.75, 0.75, -0.75, 1.5, 0.1, 0.2],
        ):
            with self.subTest(values):
                self.assertAlmostEqual(self.brute(values), compare.signed_rank(values)["p"])

    def test_known_values(self):
        five = compare.signed_rank([1, 2, 3, 4, 5])
        self.assertEqual((0.0625, 0, 5), (five["p"], five["lower"], five["higher"]))
        # n = 12: the table's critical value at 0.05, two-sided, is 13 (p = 0.0425), not 14
        self.assertAlmostEqual(0.0425, compare.signed_rank([-1, -12, *range(2, 12)])["p"], 4)
        self.assertGreater(compare.signed_rank([1, -2, *range(3, 12), -12])["p"], 0.05)

    def test_equal_pairs_are_dropped_and_nothing_left_is_no_difference(self):
        self.assertEqual(
            {"pairs": 0, "equal": 3, "p": 1.0},
            {
                k: v
                for k, v in compare.signed_rank([0, 0, 0]).items()
                if k in ("pairs", "equal", "p")
            },
        )


class FamilyTests(unittest.TestCase):
    """The unit of a declared test is a task family, not a pair."""

    def pairs(self, families):
        """{task: [ratio of each seed]} as two arms; a ratio of None has no run of the first."""
        first, second = {}, {}
        for task, ratios in families.items():
            for seed, ratio in enumerate(ratios):
                second[(task, seed)] = run(OLD, task, seed, 1000)
                if ratio is not None:
                    first[(task, seed)] = run(NEW, task, seed, round(1000 * ratio))
        return first, second

    def test_values_worked_out_by_hand(self):
        """The families' mean logs are 0, -ln 2 (once from one pair and once from two), and
        1.5 ln 2: ranks 1.5, 1.5 and 3 without the 0. The smaller sum of signed ranks is 3, on
        the higher side too; 3 or less comes from no rank, either 1.5, both, or the 3: 5 of 8."""
        families = {"a": [2, 0.5], "b": [0.5, None], "c": [0.25, 1], "d": [2, 4], "e": [None, None]}
        test = compare.compare_tokens(*self.pairs(families))
        self.assertEqual(
            {"families": 4, "equal": 1, "lower": 2, "higher": 1, "p": 1.0, "left_out": ["e"]},
            {k: test[k] for k in ("families", "equal", "lower", "higher", "p", "left_out")},
        )
        self.assertEqual((3.0, 3.0), (test["rank_sum_lower"], test["rank_sum_higher"]))
        ratios = {"a": 1.0, "b": 0.5, "c": 0.5, "d": 2**1.5}
        self.assertEqual(list(ratios), list(test["ratios"]))
        for task, ratio in ratios.items():
            self.assertAlmostEqual(ratio, test["ratios"][task])
        # the mean ratio counts each of the 7 pairs once: ln 2 times (0 - 1 - 2 + 3) / 7
        self.assertEqual(7, test["pairs"])
        self.assertAlmostEqual(1.0, test["mean_ratio"])

    def test_with_every_pair_the_mean_ratio_is_the_mean_of_the_families(self):
        families = {f"t{n}": [0.5 + n / 10, 0.9, 1.1] for n in range(12)}
        test = compare.compare_tokens(*self.pairs(families))
        mean = sum(map(math.log, test["ratios"].values())) / 12
        self.assertAlmostEqual(mean, math.log(test["mean_ratio"]))

    def test_twelve_families_with_a_smaller_rank_sum_of_13(self):
        """87 sets of the ranks 1 to 12 sum to 13 or less (distinct partitions of 0 to 13, 88,
        without 13 itself): p = 2 x 87 / 4096."""
        sizes = [1, *(-r for r in range(2, 12)), 12]
        families = {f"t{r}": [math.exp(r / 40)] * 4 for r in sizes}
        first, second = self.pairs(families)
        for key, row in first.items():  # enough tokens that no rank is lost to rounding
            row["stream"]["input_tokens"] = round(1e6 * families[key[0]][0]) - 10
            second[key]["stream"]["input_tokens"] = 1_000_000 - 10
        test = compare.compare_tokens(first, second)
        self.assertEqual((13.0, 2 * 87 / 4096), (test["rank_sum_higher"], test["p"]))

    def test_many_pairs_of_few_families_do_not_pass_for_many(self):
        """Nine families lower and three higher, each the same in all its seeds: 48 pairs seem
        clear, 12 families are not."""
        up = (3, 5, 9)
        families = {f"t{r}": [math.exp((r if r in up else -r) / 40)] * 4 for r in range(1, 13)}
        test = compare.compare_tokens(*self.pairs(families))
        self.assertLess(test["by_pair_not_a_test"]["p"], 0.05)
        self.assertGreater(test["p"], 0.05)


class BootstrapTests(unittest.TestCase):
    def test_whole_families_are_drawn(self):
        """Two families, one at half and one at double: a draw of one family twice, one time in
        four each way, sets the ends. Drawing single pairs would give a narrower interval."""
        families = {"a": [(1, 2)] * 40, "b": [(2, 1)] * 40}
        test = compare.compare_tokens(
            {
                (f, n): run(NEW, f, n, a * 1000)
                for f, v in families.items()
                for n, (a, _) in enumerate(v)
            },
            {
                (f, n): run(OLD, f, n, b * 1000)
                for f, v in families.items()
                for n, (_, b) in enumerate(v)
            },
        )
        self.assertAlmostEqual(1.0, test["mean_ratio"])
        self.assertAlmostEqual(0.5, test["mean_ratio_95"][0])
        self.assertAlmostEqual(2.0, test["mean_ratio_95"][1])
        self.assertAlmostEqual(1.0, test["ratio_of_sums"])

    def test_one_ratio_everywhere_has_no_spread_and_a_run_again_gives_the_same(self):
        first = {("a", 1): run(NEW, "a", 1, 900), ("b", 1): run(NEW, "b", 1, 1800)}
        second = {("a", 1): run(OLD, "a", 1, 1000), ("b", 1): run(OLD, "b", 1, 2000)}
        test = compare.compare_tokens(first, second)
        for value in (test["mean_ratio"], *test["mean_ratio_95"], *test["ratio_of_sums_95"]):
            self.assertAlmostEqual(0.9, value)
        self.assertEqual(test, compare.compare_tokens(first, second))


class ReadingTests(unittest.TestCase):
    def test_a_saving_is_said_and_the_next_tests_follow_in_order(self):
        done = compared(rows(900, 1000, 800))
        self.assertEqual(
            [
                f"{NEW} uses fewer tokens than {OLD}.",
                f"{NEW} uses more tokens than {LOG}.",
                f"Passes, described and not tested: {NEW} 48 and {OLD} 48 of 48; only {NEW} 0, only "
                f"{OLD} 0.",
            ],
            done["reading"],
        )
        primary = done["declared"]["primary"]
        self.assertEqual((12, 12, 0), (primary["families"], primary["lower"], primary["higher"]))
        self.assertEqual((48, 48), (primary["pairs"], primary["by_pair_not_a_test"]["pairs"]))
        self.assertEqual({"primary", "second", "passes", "guard"}, set(done["declared"]))
        self.assertNotIn("p", done["declared"]["passes"])
        self.assertEqual(["101", "102", "103", "104"], list(primary["by_seed"]))

    def test_nothing_is_tested_after_a_test_that_failed(self):
        mixed = rows(1000, 1000, 500)
        for row in (r for r in mixed if r["arm"] == NEW):
            n = int(row["task"][1:])
            row["stream"]["input_tokens"] = round(100_000 * math.exp((-1) ** n * (0.1 + n / 99)))
        done = compared(mixed)
        self.assertFalse(done["declared"]["primary"]["passes"])
        self.assertFalse(done["declared"]["second"]["tested"])
        self.assertLess(done["declared"]["second"]["p"], 0.05)  # described, and claimed nowhere
        self.assertIn("no difference shown", done["reading"][0])
        self.assertTrue(done["reading"][1].startswith("Passes, described"))
        self.assertEqual(2, len(done["reading"]))

    def test_the_guard_takes_a_saving_back_at_four_fewer_passes_and_not_at_three(self):
        for fails, holds in ((3, True), (4, False)):
            done = compared(rows(900, 1000, new_fails=fails))
            self.assertEqual(holds, done["declared"]["guard"]["holds"])
            self.assertEqual(holds, done["reading"][0] == f"{NEW} uses fewer tokens than {OLD}.")
        self.assertIn("no saving is claimed as an improvement", done["reading"][0])
        self.assertIn(
            f"{NEW} 44 and {OLD} 48 of 48; only {NEW} 0, only {OLD} 4", done["reading"][-1]
        )

    def test_a_broken_guard_takes_a_saving_against_the_other_tool_back_too(self):
        done = compared(rows(900, 1000, 1100, new_fails=4))
        self.assertEqual(3, len(done["reading"]))
        for said in done["reading"][:2]:
            self.assertIn("no saving is claimed as an improvement", said)

    def test_more_tokens_is_said_with_the_same_weight(self):
        done = compared(rows(1100, 1000, new_fails=9))
        self.assertEqual(f"{NEW} uses more tokens than {OLD}.", done["reading"][0])
        self.assertIn(f"Guard: {NEW} passes at least 4 fewer tasks than {OLD}.", done["reading"])

    def test_a_claim_must_hold_without_the_faulty_runs_too(self):
        """Ten families are lower and two higher, with a smaller rank sum of 13: p = 0.042. One
        faulty run of four makes the family of rank 2 higher as well: 15, p = 0.064."""
        data = rows(1000, 1000)
        ours = [r for r in data if r["arm"] == NEW]
        for row in ours:
            rank = int(row["task"][1:]) + 1
            size = rank * (1 if rank in (1, 12) else -1)
            low = rank == 2 and row["history_seed"] == 101
            log = -0.14 if low else 0.02 if rank == 2 else size / 50
            row["stream"]["input_tokens"] = round(1_000_000 * math.exp(log)) - 10
        for row in (r for r in data if r["arm"] == OLD):
            row["stream"]["input_tokens"] = 1_000_000 - 10
        done = compared(data)
        self.assertEqual(f"{NEW} uses fewer tokens than {OLD}.", done["reading"][0])
        faulty = [r["_file"] for r in ours if (r["task"], r["history_seed"]) == ("t1", 101)]
        done = compared(data, faulty)
        self.assertTrue(done["declared"]["primary"]["passes"])
        self.assertFalse(done["without_faults"]["primary"]["passes"])
        self.assertIn("no difference shown", done["reading"][0])

    def test_fewer_than_ten_families_support_no_claim(self):
        planned = [(NEW, f"t{t}", s) for t in range(12) for s in (101, 102, 103, 104)]
        for unread, claimed in ((("t0", "t1"), True), (("t0", "t1", "t2"), False)):
            data = rows(900, 1000)
            for row in data:  # these sessions ran, and nothing says what they used
                if row["arm"] == OLD and row["task"] in unread:
                    row["stream"]["input_tokens"] = None
            done = compared(data, (), planned)
            self.assertEqual(list(unread), done["declared"]["primary"]["left_out"])
            self.assertEqual(claimed, done["reading"][0].startswith(f"{NEW} uses fewer"))
            self.assertEqual(claimed, done["declared"]["second"]["tested"])
        self.assertIn("no claim, 9 task families have a usable pair", done["reading"][0])
        self.assertIn("families left out, no usable pair: t0, t1, t2", compare.render(done))

    def test_five_lost_or_faulty_runs_of_an_arm_support_no_claim(self):
        data = rows(900, 1000)
        planned = [(r["arm"], r["task"], r["history_seed"]) for r in data]
        kept = data[3 * 3 :]  # three pairs were never run
        done = compared(kept, [r["_file"] for r in kept if r["arm"] == OLD][:1], planned)
        self.assertEqual({NEW: 3, OLD: 4, LOG: 3}, done["lost_or_faulty"])
        self.assertEqual(9, len(done["missing"]))
        self.assertTrue(done["reading"][0].startswith(f"{NEW} uses fewer"))
        done = compared(kept, [r["_file"] for r in kept if r["arm"] == OLD][:2], planned)
        self.assertTrue(done["reading"][0].startswith("No claim"))


class RunTests(unittest.TestCase):
    def test_the_last_repetition_stands_and_a_stopped_session_is_counted_from_its_file(self):
        first, again = run(NEW, "a", tokens=5), run(NEW, "a", tokens=0, rep=2)
        again["codex"]["session_file"]["usage"] = {"input_tokens": 70, "output_tokens": 7}
        final = compare.final_runs([again, first], [NEW])
        self.assertEqual(77, compare.tokens(final[NEW][("a", 101)]))
        again["codex"]["session_file"]["usage"] = None
        self.assertIsNone(compare.tokens(again))
        test = compare.compare_tokens(final[NEW], {("a", 101): run(OLD, "a")})
        self.assertEqual((0, ["a seed 101"]), (test["pairs"], test["without_tokens"]))

    def test_the_run_list_names_what_is_missing(self):
        text = "--track T1 --size 2000 --seed 101 --task a --arm log --rep 1 --host codex\n"
        self.assertEqual([("log", "a", 101)], compare.expected_runs(text))
        self.assertEqual(["log a seed 101"], compared([], (), [("log", "a", 101)])["missing"])

    def test_the_text_says_all_of_it(self):
        text = compare.render(compared(rows(900, 1000, 800), ["gone.json"]))
        for part in (
            "- over 12 task families: fewer in 12, more in 0, equal in 0;",
            "mean ratio (geometric, over 48 pairs) 0.90",
            "by seed: 101:",
            "- over the 48 pairs, **not a test**: fewer in 48",
            "(described, not tested)\n\n- 48 and 48 of 48;",
            "## What may be said",
        ):
            self.assertIn(part, text)
        self.assertIn("not in the results: gone.json", text)
        only_two = compare.stage(rows(900, 1000), Path("/nonexistent"), [NEW, LOG], set(), [])
        self.assertNotIn("reading", only_two)
        self.assertIn("| `log` | 48 | 48 |", compare.render(only_two))


class SessionFileTests(unittest.TestCase):
    """The calls of a session, response by response, with the two ways Codex writes them."""

    def item(self, **payload):
        return {"type": "response_item", "payload": payload}

    def script(self, call, text, output):
        return [
            self.item(type="custom_tool_call", name="exec", call_id=call, input=text),
            self.item(
                type="custom_tool_call_output",
                call_id=call,
                output=[{"type": "input_text", "text": output}],
            ),
        ]

    END = {"type": "event_msg", "payload": {"type": "token_count", "info": {"x": 1}}}

    def test_responses_and_what_the_model_saw(self):
        save = (
            "await tools.mcp__memoryking__remember({}); tools['mcp__memoryking__save_progress']({})"
        )
        lines = [
            *self.script("1", "text(ALL_TOOLS.filter(t => t.name))", "d" * 5),
            self.END,
            *self.script("2", "text(await tools.mcp__memoryking__recall({query: 'x'}))", "r" * 7),
            self.END,
            {"type": "event_msg", "payload": {"type": "token_count", "info": None}},  # no response
            *self.script("3", save, "s" * 3),
            self.END,
            *self.script("4", "tools.exec_command({}); tools.mcp__memoryking__grep({})", "m" * 11),
            self.END,
            self.item(
                type="function_call", name="hand_off", namespace="mcp__memoryking__", call_id="5"
            ),
            self.item(type="function_call_output", call_id="5", output="h"),
            self.END,
            self.item(type="function_call", name="exec_command", call_id="6"),
            self.item(type="function_call_output", call_id="6", output="o" * 13),
            self.item(type="function_call", name="wait", call_id="7"),
            self.item(type="function_call_output", call_id="7", output="w" * 2),
            self.END,
            self.item(type="message", role="assistant", content=[]),
            self.END,
        ]
        self.assertEqual(
            {
                "responses": 7,
                "saves_only": 2,
                "descriptions_only": 1,
                "seen_chars": 42,
                "seen_chars_memory": 11,
                "seen_chars_mixed": 11,
                "seen_chars_other": 20,
            },
            compare.session_figures([json.dumps(x) for x in lines] + ["not json"]),
        )

    def test_what_the_tools_returned_comes_from_the_stream(self):
        items = [
            {"type": "command_execution", "aggregated_output": "abc"},
            {"type": "mcp_tool_call", "server": NEW, "result": {"content": [{"text": "12345"}]}},
            {"type": "mcp_tool_call", "server": NEW, "result": None, "error": {"message": "no"}},
        ]
        stream = "\n".join(json.dumps({"type": "item.completed", "item": i}) for i in items)
        self.assertEqual(
            {"returned_chars": 10, "returned_chars_memory": 7}, compare.returned_chars(stream)
        )

    def test_a_run_without_its_session_file_has_no_figures(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(compare.raw_figures(Path(tmp)))
            (Path(tmp) / "agent.stdout").write_text("")
            (Path(tmp) / "codex-rollout-0.jsonl").write_text(json.dumps(self.END))
            self.assertEqual(1, compare.raw_figures(Path(tmp))["responses"])


class PowerTests(unittest.TestCase):
    def test_the_declared_power(self):
        self.assertAlmostEqual(0.71, compare.power(0.25, 0.9), 2)
        self.assertAlmostEqual(0.20, compare.power(0.35, 0.9, shared=0.5), 2)

    def test_what_a_family_shares_does_not_raise_the_false_positives_of_the_test(self):
        for shared in (0.0, 0.25, 0.5, 1.0):
            self.assertLessEqual(compare.power(0.3, 1.0, shared=shared, draws=4_000), 0.05)
        by_pair = compare.power(0.3, 1.0, shared=0.5, by_pair=True, draws=1_000)
        self.assertGreater(by_pair, 0.15)  # why the single pairs are not the test

    def test_the_log_ratio_is_symmetric(self):
        a = compare.compare_tokens({("a", 1): run(NEW, "a", 1, 500)}, {("a", 1): run(OLD, "a", 1)})
        self.assertAlmostEqual(math.log(0.5), math.log(a["mean_ratio"]))


if __name__ == "__main__":
    unittest.main()
