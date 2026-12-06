"""`run`, `validate` and the ledger with `--long-sessions N`: the stub agent only, no model.

The option makes every session longer (the hooks keep such a session in parts). A real run must
use the value the store was seeded with, record it in the result file and the ledger, and never
mix two values; without the option nothing about a run changes.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
STUB = f"{PY} {ROOT / 'benchmarks/longhaul/stub_agent.py'} {{workdir}} {{prompt_file}}"
TASK = "t1-export-delimiter"

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")


class LongRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="mk-lhl-", dir="/tmp"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def cli(self, *args):
        return subprocess.run(
            [PY, str(ROOT / "tools/longhaul_benchmark.py"), *map(str, args)],
            capture_output=True,
            text=True,
            timeout=600,
            env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        )

    def seed(self, arm, name, long_sessions=0):
        extra = ["--long-sessions", long_sessions] if long_sessions else []
        proc = self.cli(
            *["seed", "--track", "T1", "--size", 20, "--group", 0, "--arm", arm],
            *["--seeded", self.base / name],
            *extra,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def run_one(self, arm, seeded, results, mode="oracle", rep=1, long_sessions=0, extra=()):
        agent = f"{STUB} --mode {mode} --mcp-config {{mcp_config}} --settings {{settings}}"
        opt = ["--long-sessions", long_sessions] if long_sessions else []
        return self.cli(
            *["run", "--track", "T1", "--size", 20, "--task", TASK, "--arm", arm, "--rep", rep],
            *["--agent", agent, "--seeded", self.base / seeded, "--results", self.base / results],
            *["--work", self.base / "work"],
            *opt,
            *extra,
        )

    def test_the_option_is_recorded_in_the_seed_and_the_result_and_the_names_differ(self):
        record = self.seed("notes", "seeded-long", 6)
        self.assertEqual(record["long_sessions"], 6)
        proc = self.run_one("notes", "seeded-long", "res-long", long_sessions=6)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["result_file"].endswith(f"T1-20-L6-s1-{TASK}-notes-r1.json"))
        result = json.loads(Path(out["result_file"]).read_text())
        self.assertEqual(result["long_sessions"], 6)
        self.assertTrue(result["passed"])
        self.assertTrue((self.base / f"res-long/raw/T1-20-L6-s1-{TASK}-notes-r1/final").is_dir())

    def test_without_the_option_the_result_is_the_default_one(self):
        self.seed("notes", "seeded-short")
        proc = self.run_one("notes", "seeded-short", "res-short")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["result_file"].endswith(f"T1-20-{TASK}-notes-r1.json"))
        self.assertNotIn("long_sessions", json.loads(Path(out["result_file"]).read_text()))

    def test_a_store_seeded_with_another_value_is_refused_both_ways(self):
        self.seed("notes", "seeded-mixed-a")
        proc = self.run_one("notes", "seeded-mixed-a", "res-mixed", long_sessions=6)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--long-sessions", proc.stderr)
        self.seed("notes", "seeded-mixed-b", 6)
        proc = self.run_one("notes", "seeded-mixed-b", "res-mixed")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--long-sessions", proc.stderr)
        self.assertFalse((self.base / "res-mixed/runs").exists())

    def test_the_off_arm_needs_no_seed_with_the_option(self):
        proc = self.run_one("off", "seeded-off", "res-off", mode="null", long_sessions=6)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["passed"])

    def test_the_ledger_resumes_caps_and_refuses_another_value(self):
        self.seed("notes", "seeded-ledger", 6)
        ledger = self.base / "ledger.jsonl"
        extra = ["--ledger", ledger, "--call-cap", 2]
        first = self.run_one("notes", "seeded-ledger", "res-ledger", "oracle", 1, 6, extra)
        self.assertEqual(first.returncode, 0, first.stderr)
        # The same run again is skipped, not started a second time.
        again = self.run_one("notes", "seeded-ledger", "res-ledger", "oracle", 1, 6, extra)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("skipped", json.loads(again.stdout))
        events = [json.loads(x) for x in ledger.read_text().splitlines()]
        self.assertEqual([e["ev"] for e in events], ["run_start", "run_end"])
        self.assertEqual({e["long_sessions"] for e in events}, {6})
        # Another repetition is the second start; a third is over the cap.
        second = self.run_one("notes", "seeded-ledger", "res-ledger", "oracle", 2, 6, extra)
        self.assertEqual(second.returncode, 0, second.stderr)
        third = self.run_one("notes", "seeded-ledger", "res-ledger", "oracle", 3, 6, extra)
        self.assertEqual(third.returncode, 2)
        self.assertIn("cap of 2", third.stderr)
        # The default value on the same ledger is refused, and nothing is appended.
        self.seed("notes", "seeded-ledger-short")
        before = ledger.read_text()
        other = self.run_one("notes", "seeded-ledger-short", "res-ledger-s", "oracle", 1, 0, extra)
        self.assertEqual(other.returncode, 2)
        self.assertIn("never mixed", other.stderr)
        self.assertEqual(ledger.read_text(), before)

    def test_a_run_announced_and_never_ended_is_not_started_again(self):
        self.seed("notes", "seeded-crash", 6)
        ledger = self.base / "ledger-crash.jsonl"
        name = f"T1-20-L6-s1-{TASK}-notes-r1"
        ledger.write_text(json.dumps({"ev": "run_start", "run": name, "long_sessions": 6}) + "\n")
        proc = self.run_one(
            "notes", "seeded-crash", "res-crash", "oracle", 1, 6, ["--ledger", ledger]
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no end", proc.stderr)
        self.assertFalse((self.base / "res-crash/runs").exists())

    def test_a_cap_needs_a_ledger(self):
        proc = self.run_one("off", "seeded-cap", "res-cap", "null", 1, 0, ["--call-cap", 1])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("needs a ledger", proc.stderr)

    def test_validate_takes_the_option_and_says_so(self):
        proc = self.cli("validate", "--size", 20, "--track", "T4", "--long-sessions", 6)
        self.assertEqual(proc.returncode, 0, proc.stdout[-800:])
        report = json.loads(proc.stdout)
        self.assertEqual((report["long_sessions"], report["problems"]), (6, []))
        plain = json.loads(self.cli("validate", "--size", 20, "--track", "T4").stdout)
        self.assertNotIn("long_sessions", plain)

    def test_the_memoryking_arm_is_seeded_through_the_hooks_in_parts_and_run(self):
        record = self.seed("memoryking", "seeded-mk", 6)
        self.assertEqual((record["sessions"], record["llm_calls"]), (20, 0))
        short = self.seed("memoryking", "seeded-mk-short")
        self.assertGreater(record["store_bytes"], short["store_bytes"])
        proc = self.run_one("memoryking", "seeded-mk", "res-mk", "reader", 1, 6)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertEqual(result["long_sessions"], 6)
        self.assertEqual(result["seed"]["sessions"], 20)


if __name__ == "__main__":
    unittest.main()
