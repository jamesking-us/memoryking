"""What stage T9 (real agents on long sessions) needed in the harness before its run, with the stub agent
only: run names that carry the history seed, a seeding that cannot leave a store that looks complete, the
time limit of a product's own long step, the Knowledge Graph Memory server written in batches with the same
file, the evidence of what the model was shown, pairs by instance and the filters of `report`, the run list
and the store counts, the released 0.6.0 as an agent arm, and the declaration in RUNNING.md. No model call
and no network; tests that need an installed third-party product or the released virtualenv skip without it.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "tools"))

import longhaul_benchmark as lb  # noqa: E402
from longhaul import grading  # noqa: E402
from longhaul.systems import mcp_memory, memoryking_020  # noqa: E402

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")

PY = sys.executable
STUB = f"{PY} {ROOT / 'benchmarks/longhaul/stub_agent.py'} {{workdir}} {{prompt_file}}"
TASK = "t1-export-delimiter"
RUNNING = ROOT / "benchmarks/longhaul/RUNNING.md"


def cli(*args, timeout=600):
    return subprocess.run(
        [PY, str(ROOT / "tools/longhaul_benchmark.py"), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="mk9-", dir="/tmp"))  # a socket path is short

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def seed(self, arm, seeded, seed=1, long_sessions=6, extra=()):
        proc = cli(
            *["seed", "--track", "T1", "--size", 20, "--group", 0, "--arm", arm],
            *["--seed", seed, "--seeded", self.base / seeded, "--long-sessions", long_sessions],
            *extra,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def run_one(self, arm, seeded, results, mode="oracle", seed=1, rep=1, extra=()):
        agent = f"{STUB} --mode {mode} --mcp-config {{mcp_config}} --settings {{settings}}"
        return cli(
            *["run", "--track", "T1", "--size", 20, "--task", TASK, "--arm", arm, "--rep", rep],
            *["--seed", seed, "--long-sessions", 6, "--agent", agent],
            *["--seeded", self.base / seeded, "--results", self.base / results],
            *["--work", self.base / "w"],
            *extra,
        )


class NamesAndSeedingTests(Base):
    def test_two_seeds_share_one_ledger_and_results_without_colliding(self):
        self.seed("notes", "s1", seed=1)
        self.seed("notes", "s6", seed=6)
        ledger = self.base / "ledger.jsonl"
        extra = ["--ledger", ledger, "--call-cap", 2]
        a = self.run_one("notes", "s1", "res", seed=1, extra=extra)
        b = self.run_one("notes", "s6", "res", seed=6, extra=extra)
        self.assertEqual((a.returncode, b.returncode), (0, 0), a.stderr + b.stderr)
        names = sorted(p.name for p in (self.base / "res/runs").iterdir())
        self.assertEqual(
            names,
            [f"T1-20-L6-s1-{TASK}-notes-r1.json", f"T1-20-L6-s6-{TASK}-notes-r1.json"],
        )
        runs = {json.loads(x)["run"] for x in ledger.read_text().splitlines()}
        self.assertEqual(len(runs), 2)

    def test_a_finished_run_whose_directory_was_left_is_skipped_and_the_directory_removed(self):
        # Found in the rehearsal: a run stopped after its end was in the ledger but before its
        # work directory was removed made the resume refuse it as "already exists".
        self.seed("notes", "left", seed=1)
        ledger = self.base / "ledger-left.jsonl"
        extra = ["--ledger", ledger, "--call-cap", 3, "--keep"]
        first = self.run_one("notes", "left", "res-left", extra=extra)
        self.assertEqual(first.returncode, 0, first.stderr)
        left = self.base / "w" / f"20-L6-s1-{TASK}-notes-r1"
        self.assertTrue(left.is_dir())
        again = self.run_one("notes", "left", "res-left", extra=extra[:-1])
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already finished", json.loads(again.stdout)["skipped"])
        self.assertFalse(left.exists())
        starts = [x for x in ledger.read_text().splitlines() if "run_start" in x]
        self.assertEqual(len(starts), 1)
        # A run announced and never ended (its session may have run) is refused and named lost;
        # repetition 2 of the same instance runs.
        name = f"T1-20-L6-s1-{TASK}-notes-r2"
        with ledger.open("a") as f:
            f.write(json.dumps({"ev": "run_start", "run": name, "long_sessions": 6}) + "\n")
        lost_dir = self.base / "w" / f"20-L6-s1-{TASK}-notes-r2"
        lost_dir.mkdir()
        lost = self.run_one("notes", "left", "res-left", rep=2, extra=extra[:-1])
        self.assertEqual(lost.returncode, 2)
        self.assertIn("a lost run", lost.stderr)
        shutil.rmtree(lost_dir)
        self.assertIn(
            "no end", self.run_one("notes", "left", "res-left", rep=2, extra=extra[:-1]).stderr
        )
        third = self.run_one("notes", "left", "res-left", rep=3, extra=extra[:-1])
        self.assertEqual(third.returncode, 0, third.stderr)

    def test_a_store_of_another_seed_is_refused(self):
        self.seed("notes", "other", seed=6)
        proc = self.run_one("notes", "other", "res-other", seed=1)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("history seed 6", proc.stderr)

    def test_a_failed_seeding_leaves_no_store_that_looks_complete_and_seeding_again_works(self):
        args = SimpleNamespace(
            track="T1",
            size=20,
            seed=1,
            group=0,
            arm="notes",
            seeded=str(self.base / "crash"),
            long_sessions=6,
            ingest="",
            allow_unfaithful_seeding=False,
            product_timeout=None,
        )
        real = lb.load_system

        def failing(name):
            system = real(name)

            def boom(sessions):
                raise RuntimeError("killed halfway")

            system.seed = boom
            return system

        with mock.patch.object(lb, "load_system", failing):
            with self.assertRaises(RuntimeError):
                lb.cmd_seed(args)
        target = lb.seeded_path(self.base / "crash", "notes", "T1", 20, 0)
        self.assertFalse(target.exists())
        self.assertTrue(target.with_name(target.name + ".partial").exists())
        check = lb.cmd_seedcheck(SimpleNamespace(seeded=str(self.base / "crash")))
        self.assertIn("did not finish", " ".join(check["problems"]))
        record = lb.cmd_seed(args)  # seeding again removes the partial store and starts over
        self.assertEqual(record["sessions"], 20)
        self.assertTrue((target / "seed-report.json").is_file())
        self.assertFalse(target.with_name(target.name + ".partial").exists())
        check = lb.cmd_seedcheck(SimpleNamespace(seeded=str(self.base / "crash")))
        self.assertEqual(check["problems"], [])
        self.assertEqual(check["stores"][0]["found"]["sessions"], 20)

    def test_a_store_without_its_seed_record_is_refused_by_run(self):
        target = lb.seeded_path(self.base / "norecord", "notes", "T1", 20, 0)
        target.mkdir(parents=True)
        proc = self.run_one("notes", "norecord", "res-norecord")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no seed record", proc.stderr)

    def test_the_product_time_limit_is_an_option_and_is_recorded(self):
        proc = cli(
            *["seed", "--track", "T1", "--size", 20, "--arm", "notes"],
            *["--seeded", self.base / "limit", "--product-timeout", 5000],
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no long-running step", proc.stderr)
        from longhaul.systems import basic_memory

        self.assertEqual(basic_memory.BasicMemory.step_timeout, 900.0)

    def test_a_go_ahead_for_another_commit_refuses_the_run_and_the_commit_is_recorded(self):
        self.seed("notes", "go")
        go = self.base / "GO"
        go.write_text("0" * 40 + "\n")
        proc = self.run_one("notes", "go", "res-go", extra=["--go", go])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("go-ahead", proc.stderr)
        self.assertFalse((self.base / "res-go/runs").exists())
        state = lb.checkout_state()
        self.assertEqual(len(state["commit"]), 40)
        proc = self.run_one("notes", "go", "res-go")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertEqual(result["checkout"], state)

    def test_seedcheck_counts_a_store_that_holds_too_few_sessions(self):
        self.seed("notes", "short")
        target = lb.seeded_path(self.base / "short", "notes", "T1", 20, 0)
        lines = (target / "sessions.jsonl").read_text().splitlines()
        (target / "sessions.jsonl").write_text("\n".join(lines[:-1]) + "\n")
        check = lb.cmd_seedcheck(SimpleNamespace(seeded=str(self.base / "short")))
        self.assertEqual(len(check["problems"]), 1)
        self.assertIn("expected 20 sessions", check["problems"][0])

    def test_the_memoryking_store_is_counted_by_its_sessions_and_user_records(self):
        self.seed("memoryking", "mk")
        check = lb.cmd_seedcheck(SimpleNamespace(seeded=str(self.base / "mk")))
        self.assertEqual(check["problems"], [])
        found = check["stores"][0]["found"]
        self.assertEqual((found["sessions"], found["user_records"]), (20, 20))
        self.assertGreaterEqual(found["parts"], 20)


class EvidenceTests(Base):
    def test_shown_text_is_what_the_model_was_shown_and_not_what_the_agent_wrote(self):
        events = [
            {"type": "system", "subtype": "hook_response", "hook_event": "SessionStart",
             "stdout": "the delimiter is a semicolon"},
            {"type": "system", "subtype": "hook_response", "hook_event": "SessionEnd",
             "stdout": "written: a pipe"},
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "I will use a tab"},
                {"type": "tool_use", "id": "u1", "name": "mcp__m__search",
                 "input": {"query": "a comma"}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "u1",
                 "content": '{"text": "We chose \\"Order#\\"\\nnext caf\\u00e9"}'}]}},
        ]  # fmt: skip
        shown = grading.shown_text("\n".join(json.dumps(e) for e in events))
        self.assertIn("semicolon", shown)
        self.assertIn('We chose "Order#"\nnext café', shown)
        for absent in ("a pipe", "a tab", "a comma"):
            self.assertNotIn(absent, shown)

    def test_a_run_records_whether_each_needed_fact_was_shown(self):
        self.seed("notes", "ev")
        read = self.run_one("notes", "ev", "res-ev", mode="reader")
        blind = self.run_one("notes", "ev", "res-ev", mode="null", rep=2)
        self.assertEqual((read.returncode, blind.returncode), (0, 0), read.stderr + blind.stderr)
        a = json.loads(Path(json.loads(read.stdout)["result_file"]).read_text())["evidence"]
        b = json.loads(Path(json.loads(blind.stdout)["result_file"]).read_text())["evidence"]
        self.assertTrue(a["all_shown"])
        self.assertEqual({s["slot"] for s in a["slots"]}, {"delimiter", "header"})
        self.assertFalse(b["any_shown"])
        rows = lb.load_runs(self.base / "res-ev")
        e = lb.aggregate(rows, primary="notes")["tracks"]["T1"]["arms"]["notes"]["evidence"]
        self.assertEqual((e["runs"], e["all_shown"], e["failed_none_shown"]), (2, 1, 1))


def row(arm, task, size, seed, passed):
    return {"arm": arm, "task": task, "size": size, "history_seed": seed, "passed": passed}


class PairingTests(unittest.TestCase):
    def test_instances_are_pairs_of_their_own_and_tasks_pool_them(self):
        rows = [
            row("memoryking", "t1-a", 200, 41, True),
            row("memoryking", "t1-a", 200, 42, True),
            row("memoryking", "t1-a", 2000, 41, False),
            row("notes", "t1-a", 200, 41, False),
            row("notes", "t1-a", 200, 42, False),
            row("notes", "t1-a", 2000, 41, False),
        ]
        by_task = lb.paired(rows, "memoryking", "notes")
        self.assertEqual((by_task["tasks"], by_task["a_only"]), (1, 1))
        by_instance = lb.paired(rows, "memoryking", "notes", "instance")
        self.assertEqual(
            (by_instance["tasks"], by_instance["a_only"], by_instance["tied"]), (3, 2, 1)
        )

    def test_report_filters_by_size_and_arms_and_says_how_it_pairs(self):
        base = Path(tempfile.mkdtemp(prefix="mk-lh9r-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, base, True)
        (base / "runs").mkdir()
        n = 0
        for arm, ok in (("memoryking", True), ("notes", False), ("memoryking_060", True)):
            for size in (200, 2000):
                n += 1
                r = row(arm, "t1-a", size, 41, ok)
                r.update(track="T1", variant="", stated_by="user", failure_class=None)
                r.update(stream={}, agent={"seconds": 1.0}, seed={})
                (base / "runs" / f"{n}.json").write_text(json.dumps(r))
        args = SimpleNamespace(
            results=str(base), exclude=None, include_development=False, json=True,
            primary="memoryking", pair_by="instance", size=200, arms="memoryking,notes",
        )  # fmt: skip
        agg = lb.cmd_report(args)
        block = agg["tracks"]["T1"]
        self.assertEqual(agg["pair_by"], "instance")
        self.assertEqual(sorted(block["arms"]), ["memoryking", "notes"])
        self.assertEqual([(c["b"], c["tasks"]) for c in block["paired"]], [("notes", 1)])
        args.json = False
        self.assertIn("Paired by instance (task, size, seed)", lb.cmd_report(args))


class RunListTests(unittest.TestCase):
    def test_the_run_list_is_complete_fixed_and_shuffled(self):
        args = SimpleNamespace(
            track="T1", sizes="20", seeds="1,6", arms="memoryking,notes", reps=1,
            long_sessions=6, shuffle="t9-test", seeded_root="/tmp/mk-t9/seeded",
        )  # fmt: skip
        first = lb.cmd_runlist(args).splitlines()
        self.assertEqual(first, lb.cmd_runlist(args).splitlines())
        self.assertEqual(len(first), 12 * 2 * 2)
        self.assertEqual(len(set(first)), len(first))
        self.assertNotEqual(first, sorted(first))
        self.assertIn("--seed 6 ", next(x for x in first if "/s6" in x))
        args.skip = "notes@20"
        kept = lb.cmd_runlist(args).splitlines()
        self.assertEqual(len(kept), 24)
        self.assertFalse(any("--arm notes " in line for line in kept))
        args.skip = ""
        args.shuffle = "another"
        self.assertNotEqual(first, lb.cmd_runlist(args).splitlines())


class KnowledgeGraphBatchTests(Base):
    def test_seeding_in_batches_writes_the_same_file(self):
        if not mcp_memory.installed():
            raise unittest.SkipTest("the Knowledge Graph Memory server is not installed")
        files = []
        for batch in (1, 7):
            system = mcp_memory.create()
            system.seed_batch = batch
            root = self.base / f"kg-{batch}"
            system.prepare(root)
            try:
                group = lb.suite("T1", 20, 1, 6).groups[0]
                report = system.seed(group.sessions)
            finally:
                system.close()
            self.assertEqual(report.sessions, 20)
            files.append((root / "memory.jsonl").read_bytes())
        self.assertEqual(files[0], files[1])


class Released060Tests(Base):
    def test_the_released_060_is_an_agent_arm_run_by_its_own_package(self):
        venv = memoryking_020.venv_dir("memoryking-0.6.0", "LONGHAUL_MEMORYKING_060")
        if not (venv / "bin/python").is_file():
            raise unittest.SkipTest("no released MemoryKing 0.6.0 environment")
        record = self.seed("memoryking_060", "mk060")
        self.assertEqual((record["system_version"], record["ingest"]), ("0.6.0", "hook"))
        proc = self.run_one("memoryking_060", "mk060", "res-060", mode="reader", extra=["--keep"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertEqual(result["system"], {"name": "memoryking_060", "version": "0.6.0"})
        self.assertTrue(result["passed"])
        bench = next((self.base / "w").glob("*memoryking_060-r1")) / "bench"
        mcp = json.loads((bench / "mcp.json").read_text())["mcpServers"]["memoryking"]
        self.assertTrue(mcp["command"].startswith(str(venv)))
        settings = (bench / "settings.json").read_text()
        self.assertIn(json.dumps(str(venv / "bin/python"))[1:-1], settings)
        lock = (ROOT / "benchmarks/longhaul/tools/locks/memoryking-0.6.0.lock").read_text()
        self.assertIn("2d9f2786b6386d92b668bd7d1255d712701826df8910c444e9addb84671b15c6", lock)


class DeclarationTests(unittest.TestCase):
    def test_running_md_declares_stage_t9(self):
        text = RUNNING.read_text()
        self.assertIn("## Stage T9", text)
        section = text.split("## Stage T9", 1)[1]
        for needed in ("--pair-by instance", "runlist", "seedcheck", "--call-cap"):
            self.assertIn(needed, section)


if __name__ == "__main__":
    unittest.main()
