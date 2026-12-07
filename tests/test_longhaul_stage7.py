"""Tests for what stage T7 needed in the harness before its run: the draw (the 112 questions of the stage T6
pool that the stage T6 draw left, pinned by digest), the two MemoryKing arms fed by their own versions' save hooks
(the checkout and the released 0.4.0 in its own environment), the driver with its cap of 896 and its refusals,
and the declaration in RUNNING.md. No model call and no network. Tests that need the third-party data file or
the released virtualenv skip when they are absent. The real data is only read for question ids, counts and
digests; nothing of a question's text is compared, printed or stored here.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))

from longhaul import lme  # noqa: E402
from longhaul.systems import memoryking_020 as first  # noqa: E402
from longhaul.systems import memoryking_040 as released  # noqa: E402
from longhaul.systems import memoryking_hooks  # noqa: E402

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")

PY = sys.executable
CLI = ROOT / "tools/longhaul_benchmark.py"
DRIVER = ROOT / "tools/longhaul_t7.py"
RUNNING = ROOT / "benchmarks/longhaul/RUNNING.md"
LOCKS = ROOT / "benchmarks/longhaul/tools/locks"

SPEC = importlib.util.spec_from_file_location("longhaul_t7_driver", DRIVER)
driver = importlib.util.module_from_spec(SPEC)
sys.modules["longhaul_t7_driver"] = driver
SPEC.loader.exec_module(driver)

DATA_SHA = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
WHEEL_040 = "6aa9b5f88851edf65770ba26b45719c52cd9b9fff82536205472dde348261a3a"


def synthetic() -> list[dict]:
    types = {"alpha": 90, "beta": 70, "gamma": 50, "delta": 40, "epsilon": 30, "zeta": 20}
    return [
        {"question_id": f"{t}-{i:03d}", "question_type": t}
        for t, n in types.items()
        for i in range(n)
    ]


def real_data():
    if not lme.DEFAULT_DATA.exists():
        raise unittest.SkipTest("the LongMemEval file is not on this machine")
    data, digest = lme.load(lme.DEFAULT_DATA)
    if digest != DATA_SHA:
        raise unittest.SkipTest("another data file")
    return data


def p_two_sided(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n)


def least_wins(losses: int, alpha: float) -> int:
    return next(w for w in range(500) if p_two_sided(w, losses) <= alpha)


class DrawTests(unittest.TestCase):
    def test_the_constants(self):
        self.assertEqual(lme.T7_SIZE, 112)
        self.assertEqual(lme.T6_POOL - lme.T6_SIZE, lme.T7_SIZE)
        self.assertEqual(
            lme.T7_IDS_SHA256, "2753ad94dcbdcd08bcb8ca5bc3745e505fffdf652e15922e21b12c2ebbdb7cdb"
        )
        self.assertEqual(
            lme.T6_IDS_SHA256, "fe2b8db982720bde482edbee818929a7110bbeeba192fc2c3adf299d0094c473"
        )

    def test_another_file_or_set_is_refused(self):
        with self.assertRaises(ValueError) as cm:
            lme.t7_draw(synthetic())  # not the file the constants are for
        self.assertIn("declared", str(cm.exception))

    def test_the_draw_on_the_real_file_is_the_pinned_set_disjoint_from_every_other_draw(self):
        data = real_data()
        chosen = lme.t7_draw(data)
        ids = [q["question_id"] for q in chosen]
        self.assertEqual(len(chosen), 112)
        self.assertEqual(len(set(ids)), 112)
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(lme.ids_digest(chosen), lme.T7_IDS_SHA256)
        used = set(lme.earlier_ids(data))  # the development draws (seeds 1 to 5) and stage T5's
        self.assertEqual(len(used), 268)
        t6 = {q["question_id"] for q in lme.t6_draw(data)}
        self.assertEqual(len(t6), 120)
        self.assertFalse(set(ids) & used)
        self.assertFalse(set(ids) & t6)
        for seed in (1, 2, 3, 4, 5, 20):  # every plain draw of 60 that was made before stage T6
            self.assertFalse(set(ids) & {q["question_id"] for q in lme.select(data, 60, seed)})
        pool = {q["question_id"] for q in lme.t6_pool(data)}
        self.assertEqual(set(ids) | t6, pool)  # all of them, no sampling
        self.assertEqual(
            lme.ids_digest([q for q in data if q["question_id"] in t6]), lme.T6_IDS_SHA256
        )

    def test_the_data_order_does_not_matter(self):
        data = real_data()
        self.assertEqual(lme.t7_draw(list(reversed(data))), lme.t7_draw(data))


class ArmTests(unittest.TestCase):
    def test_the_checkout_arm_is_fed_by_its_own_save_hook_and_asked_as_stage_t6_asks(self):
        system = memoryking_hooks.create()
        self.assertEqual((system.ingest, system.fixed_ingest), ("hooksave", True))
        self.assertTrue(system.semantic and system.via_daemon)  # as `create_semantic`
        self.assertEqual(system.name, "memoryking_hooks")
        from longhaul.systems import memoryking as adapter

        self.assertIs(type(system), adapter.MemoryKing)  # the one adapter, so one way of asking

    def test_the_released_arm_declares_the_same_feeding_and_its_own_version(self):
        self.assertEqual(released.EXPECTED, "0.4.0")
        cls = released.MemoryKingReleased040
        self.assertEqual(
            (cls.name, cls.ingest, cls.fixed_ingest), ("memoryking_040", "hooksave", True)
        )
        self.assertEqual((cls.expected, cls.install), ("0.4.0", "memoryking-0.4.0"))
        for name in ("context_for", "seed", "before_retrieval", "prepare"):
            # no method of its own: whatever differs between the two arms is the package behind the worker
            self.assertNotIn(name, vars(cls))

    def test_the_stage_t6_released_arm_is_unchanged(self):
        from longhaul.systems import memoryking_020 as old

        self.assertEqual(
            (old.MemoryKingReleased.ingest, old.MemoryKingReleased.expected), ("turns", "0.2.0")
        )
        self.assertFalse(getattr(old.MemoryKingReleased, "fixed_ingest", False))
        self.assertEqual(old.MemoryKingReleased.install, "memoryking-0.2.0")

    def fake_venv(self, base: Path, version: str, log: Path | None = None) -> Path:
        """A virtualenv whose interpreter says `memoryking <version>`; run as the worker it records its
        arguments and answers the first request."""
        venv = base / "venv"
        (venv / "bin").mkdir(parents=True)
        py = venv / "bin/python"
        py.write_text(
            f"""#!{PY}
import json, sys
if "--version" in sys.argv:
    print("memoryking {version}")
    raise SystemExit(0)
open({str(log)!r}, "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{"ready": True, "version": "{version}"}}), flush=True)
for line in sys.stdin:
    op = json.loads(line)["op"]
    print(json.dumps({{"ok": True, "result": {{}}}}), flush=True)
    if op == "close":
        break
"""
        )
        py.chmod(0o755)
        return venv

    def test_a_missing_environment_says_how_to_make_it(self):
        base = Path(tempfile.mkdtemp(dir="/tmp", prefix="mk-t7-"))
        self.addCleanup(shutil.rmtree, base, True)
        os.environ["LONGHAUL_MEMORYKING_040"] = str(base / "none")
        self.addCleanup(os.environ.pop, "LONGHAUL_MEMORYKING_040", None)
        with self.assertRaises(RuntimeError) as cm:
            released.create()
        self.assertIn("install_systems.py memoryking-0.4.0", str(cm.exception))

    def test_another_version_stops_the_arm(self):
        for other in ("0.2.0", "0.4.1", "0.5.0"):
            base = Path(tempfile.mkdtemp(dir="/tmp", prefix="mk-t7-"))
            self.addCleanup(shutil.rmtree, base, True)
            os.environ["LONGHAUL_MEMORYKING_040"] = str(self.fake_venv(base, other))
            self.addCleanup(os.environ.pop, "LONGHAUL_MEMORYKING_040", None)
            with self.assertRaises(RuntimeError) as cm:
                released.create()
            self.assertIn(other, str(cm.exception))
            self.assertIn("not 0.4.0", str(cm.exception))

    def test_the_worker_is_started_with_the_version_the_name_and_the_save_hook_feeding(self):
        base = Path(tempfile.mkdtemp(dir="/tmp", prefix="mk-t7-"))
        self.addCleanup(shutil.rmtree, base, True)
        log = base / "argv.json"
        os.environ["LONGHAUL_MEMORYKING_040"] = str(self.fake_venv(base, "0.4.0", log))
        self.addCleanup(os.environ.pop, "LONGHAUL_MEMORYKING_040", None)
        system = released.create()
        self.assertEqual(system.version, "0.4.0")
        try:
            system.prepare(base / "store")
        finally:
            system.close()
        argv = json.loads(log.read_text())
        self.assertEqual(argv[-5:-3], ["0.4.0", str(base / "venv")])
        self.assertEqual(argv[-3:], ["memoryking_040", "hooksave", "semantic"])

    def test_the_lock_pins_the_released_wheel_and_every_dependency_by_hash(self):
        text = (LOCKS / "memoryking-0.4.0.lock").read_text()
        self.assertIn(f"memoryking==0.4.0 \\\n    --hash=sha256:{WHEEL_040}", text)
        entries = [x for x in text.replace(" \\\n", " ").splitlines() if x and x[0].isalpha()]
        self.assertGreater(len(entries), 10)
        for entry in entries:
            self.assertIn("--hash=sha256:", entry, entry)
        self.assertNotIn("git+", text)

    def test_the_lock_dependencies_are_the_ones_the_release_pins(self):
        # the dependencies of the 0.4.0 release are those of 0.2.0's (the two requirements-core.lock files
        # are identical); the two locks differ in their first lines only
        new = (LOCKS / "memoryking-0.4.0.lock").read_text()
        old = (LOCKS / "memoryking-0.2.0.lock").read_text()
        self.assertEqual(new[new.index("anyio==") :], old[old.index("anyio==") :])

    def test_the_installer_knows_the_release_and_leaves_it_out_of_the_default(self):
        spec = importlib.util.spec_from_file_location(
            "install_systems", ROOT / "benchmarks/longhaul/tools/install_systems.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertIn("memoryking-0.4.0", mod.INSTALLERS)
        self.assertNotIn("memoryking-0.4.0", mod.DEFAULT)
        self.assertNotIn("memoryking-0.2.0", mod.DEFAULT)

    def test_the_real_environment_reports_0_4_0_and_the_worker_refuses_anything_else(self):
        venv = first.venv_dir("memoryking-0.4.0", "LONGHAUL_MEMORYKING_040")
        if not (venv / "bin/python").is_file():
            self.skipTest(
                "the released 0.4.0 is not installed (install_systems.py memoryking-0.4.0)"
            )
        self.assertEqual(first.released_version(venv), "0.4.0")
        for expected, where in (("0.2.0", venv), ("0.4.0", Path("/nonexistent-venv"))):
            proc = subprocess.run(
                [
                    str(venv / "bin/python"),
                    "-I",
                    str(first.WORKER),
                    str(ROOT),
                    expected,
                    str(where),
                ],
                input="",
                capture_output=True,
                text=True,
                cwd="/",
                timeout=60,
            )
            self.assertEqual(proc.returncode, 3, proc.stderr)
            self.assertIn("wrong memoryking", proc.stderr)

    def test_the_real_worker_runs_none_of_this_checkout(self):
        venv = first.venv_dir("memoryking-0.4.0", "LONGHAUL_MEMORYKING_040")
        if not (venv / "bin/python").is_file():
            self.skipTest("the released 0.4.0 is not installed")
        base = Path(tempfile.mkdtemp(dir="/tmp", prefix="mk-t7-"))
        self.addCleanup(shutil.rmtree, base, True)
        system = released.create()
        try:
            system.prepare(base / "a")
            where = subprocess.run(
                [str(venv / "bin/python"), "-I", "-c", "import memoryking; print(memoryking.__file__)"],
                capture_output=True, text=True, cwd="/",
            ).stdout.strip()  # fmt: skip
            self.assertTrue(where.startswith(str(venv.resolve()) + os.sep), where)
            self.assertNotIn(str(ROOT / "src"), where)
        finally:
            system.close()
        self.assertTrue((base / "a/store/data").exists())


def fake_data():
    data = []
    for t in ("single-session-user", "multi-session", "knowledge-update"):
        for i in range(2):
            qid = f"{t}-{i}"
            data.append(
                {
                    "question_id": qid,
                    "question_type": t,
                    "question": f"What is the code number for {t[:3]}{i}?",
                    "answer": f"{100 + i}",
                    "question_date": "2023/05/30 (Tue) 10:00",
                    "answer_session_ids": [f"{qid}-s1"],
                    "haystack_session_ids": [f"{qid}-s0", f"{qid}-s1"],
                    "haystack_dates": ["2023/05/01 (Mon) 09:00", "2023/05/02 (Tue) 09:00"],
                    "haystack_sessions": [
                        [{"role": "user", "content": "Hello there, nothing relevant."}],
                        [
                            {
                                "role": "user",
                                "content": f"The code number for {t[:3]}{i} is {100 + i} for sure.",
                                "has_answer": True,
                            }
                        ],
                    ],
                }
            )
    return data


def cli(*args):
    return subprocess.run(
        [PY, str(CLI), *map(str, args)], capture_output=True, text=True, timeout=300,
        env={**os.environ, "PYTHONPATH": ""},
    )  # fmt: skip


class CliTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(dir="/tmp", prefix="mk-t7-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.data = self.base / "data.json"
        self.data.write_text(json.dumps(fake_data()))
        self.ledger = self.base / "ledger.jsonl"

    def common(self):
        return ["--data", self.data, "--results", self.base / "res", "--work", self.base / "w"]

    def test_a_dry_run_never_takes_the_stage_t7_draw(self):
        proc = cli("t5-run", "--arm", "log", "--dry", "--t7", "--size", 112, *self.common())
        self.assertEqual(proc.returncode, 2)
        self.assertIn("development draw", proc.stderr)

    def test_the_draw_is_refused_on_another_file_or_size_and_no_call_is_made(self):
        for size in (112, 6):
            proc = cli(
                "t5-run", "--arm", "log", "--t7", "--size", size, "--reader-command", "true",
                "--judge-command", "true", "--ledger", self.ledger, "--call-cap", 896, *self.common(),
            )  # fmt: skip
            self.assertNotEqual(proc.returncode, 0, size)
        self.assertFalse(self.ledger.exists() and self.ledger.read_text().strip())


class DriverTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(dir="/tmp", prefix="mk-t7-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.data = self.base / "data.json"
        self.data.write_text(json.dumps(fake_data()))

    def drive(self, *args, root=None):
        return subprocess.run(
            [PY, str(DRIVER), "--root", str(root or self.base / "root"), *map(str, args)],
            capture_output=True, text=True, timeout=600, env={**os.environ, "PYTHONPATH": ""},
        )  # fmt: skip

    def stub(self, *args, cap=None, root=None):
        base = ["--stub", "--draw-seed", "1", "--size", "6", "--arms", "log,notes,off",
                "--data", str(self.data)]  # fmt: skip
        if cap is not None:
            base += ["--cap", str(cap)]
        return self.drive(*base, *args, root=root)

    def ledger(self):
        path = self.base / "root/stub-s1/ledger.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()]

    def test_the_stage_numbers(self):
        self.assertEqual(
            driver.ARMS,
            ["basic_memory", "memoryking_hooks", "memoryking_040", "mcp_memory_service"],
        )
        self.assertEqual((driver.SIZE, driver.BUDGET), (112, 12000))
        self.assertEqual(driver.CEILING, 896)
        self.assertEqual(driver.CEILING, 4 * 112 * 2)
        self.assertEqual(driver.GO_NAME, "GO-T7")
        self.assertEqual(driver.VERSIONS["memoryking_040"], "0.4.0")
        self.assertEqual(driver.VERSIONS["basic_memory"], "1.0.0")
        self.assertEqual(driver.VERSIONS["mcp_memory_service"], "13.0.0")
        self.assertEqual(driver.HOOKS_ARMS, ("memoryking_hooks", "memoryking_040"))
        # the stage T6 driver is the one it was
        t6 = DRIVER.with_name("longhaul_t6.py").read_text()
        self.assertIn("CEILING = len(ARMS) * SIZE * 2", t6)
        self.assertIn('GO_NAME = "GO-T6"', t6)

    def test_the_state_directory_is_not_that_of_an_earlier_stage(self):
        self.assertEqual(driver.build_parser().parse_args(["plan"]).root, "/tmp/mk-lh-stage7")
        for older in ("/tmp/mk-lh-t6", "/tmp/mk-lh-t7"):
            self.assertIn(
                "belongs to stage T6", self.drive("--root", older, "plan", root=older).stderr
            )

    def test_a_real_run_needs_the_go_ahead_for_a_clean_commit_and_the_declared_numbers(self):
        no_go = self.drive("run")
        self.assertNotEqual(no_go.returncode, 0)
        self.assertIn("go-ahead", no_go.stderr)
        wrong = self.drive("--size", 60, "run")
        self.assertIn("stage T7 is all 112 questions", wrong.stderr)
        seeded = self.drive("--draw-seed", 21, "run")
        self.assertIn("stage T7 is all 112 questions", seeded.stderr)
        self.assertFalse((self.base / "root/real-t7/ledger.jsonl").exists())
        for seed in (21, 20, 0):
            stage_seed = self.drive("--stub", "--draw-seed", seed, "run")
            self.assertIn("development draw", stage_seed.stderr)

    def test_the_go_ahead_must_name_this_commit(self):
        root = self.base / "root"
        root.mkdir()
        (root / "GO-T7").write_text("0" * 40)
        refused = self.drive("run")
        self.assertIn("the go-ahead names " + "0" * 40, refused.stderr)

    def test_the_draw_check_needs_the_go_ahead_and_never_runs_with_a_stub(self):
        self.assertIn("go-ahead", self.drive("check", "--draw").stderr)
        self.assertIn(
            "never combined with --stub",
            self.drive("--stub", "--draw-seed", 1, "check", "--draw").stderr,
        )

    def test_the_real_run_cannot_change_arms_or_the_cap(self):
        self.assertIn("all four arms", self.drive("--arms", "log", "run").stderr)
        self.assertIn("all four arms", self.drive("--cap", 1000, "run").stderr)
        self.assertIn("cap of 896", self.drive("--cap", 1000, "run").stderr)

    def test_a_result_is_accepted_only_with_the_pinned_digest_of_the_stage_draw(self):
        good = {
            "draw": "t7",
            "draw_ids_sha256": lme.T7_IDS_SHA256,
            "questions": 112,
        }
        path = self.base / "r.json"
        path.write_text(json.dumps(good))
        self.assertTrue(driver.draw_is_pinned(path))
        for change in (
            {"draw": "t6"},
            {"draw_ids_sha256": lme.T6_IDS_SHA256},
            {"questions": 111},
        ):
            path.write_text(json.dumps({**good, **change}))
            self.assertFalse(driver.draw_is_pinned(path), change)
        self.assertFalse(driver.draw_is_pinned(self.base / "missing.json"))

    def test_the_stub_run_finishes_resumes_and_never_repeats_a_call(self):
        done = self.stub("run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("stage done", done.stdout)
        calls = [e for e in self.ledger() if e["ev"] in ("reader_start", "judge_start")]
        self.assertEqual(len(calls), 3 * 6 * 2)
        self.assertEqual(len({(e["arm"], e["qid"], e["ev"]) for e in calls}), len(calls))
        for arm in ("log", "notes", "off"):  # an arm is started again with its result file gone
            (self.base / f"root/stub-s1/results/t5/{arm}-6.json").unlink()
        again = self.stub("run")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(
            len([e for e in self.ledger() if e["ev"] in ("reader_start", "judge_start")]), 36
        )
        self.assertIn("reader calls 18, judge calls 18", self.stub("status").stdout)

    def test_the_cap_stops_arms_and_the_fault_is_listed(self):
        run = self.stub("run", cap=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("stopped with arms unfinished", run.stdout)
        self.assertEqual(
            len([e for e in self.ledger() if e["ev"] in ("reader_start", "judge_start")]), 10
        )
        status = self.stub("status", cap=10)
        self.assertIn("fault", status.stdout)
        self.assertIn("cap of 10", status.stdout)
        again = self.stub("run", cap=10)  # an earlier invocation's calls count
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("cap is spent", again.stderr)

    def test_a_call_announced_and_never_answered_is_lost_and_never_asked_again(self):
        first = self.stub("run", cap=10)
        self.assertEqual(first.returncode, 0, first.stderr)
        before = [e for e in self.ledger() if e["ev"] in ("reader_start", "judge_start")]
        # an arm is run again with a cap that is not spent: what was announced is not announced twice
        for arm in ("log", "notes", "off"):
            (self.base / f"root/stub-s1/results/t5/{arm}-6.json").unlink(missing_ok=True)
        again = self.stub("run", cap=100)
        self.assertEqual(again.returncode, 0, again.stderr)
        calls = [e for e in self.ledger() if e["ev"] in ("reader_start", "judge_start")]
        self.assertEqual(len({(e["arm"], e["qid"], e["ev"]) for e in calls}), len(calls))
        self.assertTrue(len(calls) >= len(before))

    def test_plan_names_the_896_calls(self):
        plan = self.drive("plan")
        self.assertIn("4 arms x 112 questions x 2 calls = 896 calls", plan.stdout)
        self.assertIn("cap 896", plan.stdout)


class ThresholdTests(unittest.TestCase):
    def test_the_least_wins_the_declaration_states(self):
        self.assertEqual([least_wins(n, 0.05) for n in range(5)], [6, 8, 10, 12, 13])
        self.assertEqual([least_wins(n, 0.05 / 3) for n in range(5)], [7, 10, 12, 14, 16])


class SaveHookFeedingTests(unittest.TestCase):
    """`ingest = "hooksave"` runs the installed package's own session-end hook; synthetic sessions only."""

    def test_the_hook_is_chosen_by_what_the_package_offers_and_refused_when_there_is_none(self):
        from types import SimpleNamespace
        from unittest import mock

        from longhaul.systems import memoryking as adapter

        def save(event, kind, *, observed_ms=None, **where):  # the tail hook's shape
            return {}

        def save_parts(event, kind, *, observed_ms=None, budget=None, **where):
            return {}

        def undated(event, kind, **where):
            return {}

        def choose(**names):
            fake = SimpleNamespace(**names)
            with mock.patch.object(adapter, "host_hooks", fake):
                return adapter.MemoryKing()._hook_path()

        tail = {"_tail": 1, "user_turns": 1}
        self.assertEqual(choose(save=save, **tail), "tail")
        self.assertEqual(choose(save=save_parts, capture_new=1, **tail), "parts")
        with self.assertRaisesRegex(RuntimeError, "neither"):
            choose(save=save)
        with self.assertRaisesRegex(RuntimeError, "observed_ms"):
            choose(save=undated, **tail)
        with self.assertRaisesRegex(RuntimeError, "no session-end hook"):
            choose()

    def test_the_checkout_stores_parts_once_and_a_long_session_whole(self):
        from longhaul.systems import memoryking as adapter
        from longhaul.systems.base import Scope, Session, Turn

        from memoryking import hooks

        words = "alpha beta gamma delta epsilon zeta eta theta iota kappa "
        long_turns = tuple(
            Turn("user" if n % 2 == 0 else "assistant", f"turn {n} " + words * 12)
            for n in range(60)
        )
        scope = Scope("u", "p", "a")
        sessions = [
            Session("s-short", scope, "2023-05-20T02:21:00Z", (Turn("user", "hello there"),)),
            Session("s-long", scope, "2023-05-21T02:21:00Z", long_turns),
            Session("s-long", scope, "2023-05-22T02:21:00Z", long_turns),  # same id, another day
        ]
        sent: list[tuple[str, int, int | None]] = []
        texts: list[str] = []
        real = hooks.capture

        def spy(text, **kw):
            sent.append((kw["source"], len(text), kw.get("observed_ms")))
            texts.append(kw["source"] + text)
            return real(text, **kw)

        system = adapter.create_semantic()
        system.ingest = "hooksave"
        with tempfile.TemporaryDirectory() as tmp:
            system.prepare(Path(tmp) / "root")
            try:
                hooks_capture = hooks.capture
                hooks.capture = spy
                try:
                    system.seed(sessions)
                finally:
                    hooks.capture = hooks_capture
            finally:
                system.close()
        self.assertEqual(system.hook_path, "parts")
        conv = [n for src, n, _ in sent if src == "claude-session"]
        user = [n for src, n, _ in sent if src == "user-claude"]
        self.assertEqual(len(user), 3 - 1)  # one per session, the repeated id only once
        total = sum(len(t.text) for t in long_turns)
        self.assertGreater(total, 16_384)
        self.assertGreaterEqual(sum(conv), total)  # stored whole, not cut to the newest 16,384
        self.assertTrue(all(n <= 2_100 + 400 for n in conv))
        self.assertGreater(len(conv), 10)
        dated = {ms for src, _, ms in sent if src == "claude-session"}
        self.assertEqual(len(dated), 2)  # one observed time per session, the session's own date
        self.assertTrue(all(ms is not None and ms % 1000 == 0 for ms in dated))
        self.assertEqual(len(texts), len(set(texts)))  # nothing is stored twice


class ProtocolTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = RUNNING.read_text()
        start = text.index("## Stage T7:")
        cls.section = text[start : text.index("## Analysis, fixed before any real run")]

    def test_the_stage_is_declared_with_its_numbers_arms_and_analysis(self):
        for phrase in (
            "112 of the 232", "2753ad94dcbdcd08bcb8ca5bc3745e505fffdf652e15922e21b12c2ebbdb7cdb",
            "896", "memoryking_hooks", "memoryking_040", "MemoryKing 0.4.0", WHEEL_040, "Holm",
            "exact two-sided sign test", "primary comparison", "Wilson", "basic_memory",
            "mcp_memory_service", "12,000 characters", "tools/longhaul_t7.py", "GO-T7", "--version",
            "Only harness faults", "What the design can and cannot show", "Expected duration",
            "not distinguishable", 'ingest = "hooksave"', "claude-session", "user-claude",
            "host_hooks.save", "_hook_path", "observed_ms", "What still differs from a real hook run",
        ):  # fmt: skip
            self.assertIn(phrase, self.section, phrase)

    def test_the_thresholds_in_the_text_are_the_computed_ones(self):
        for losses, plain, holm in ((0, 6, 7), (1, 8, 10), (2, 10, 12)):
            self.assertEqual(least_wins(losses, 0.05), plain)
            self.assertEqual(least_wins(losses, 0.05 / 3), holm)
            words = (
                f"{plain} uncorrected and {holm} after Holm"
                if losses == 0
                else f"{plain} or {holm}"
            )
            self.assertIn(words, self.section)

    def test_the_text_no_longer_expects_a_tie_or_a_harness_shape(self):
        self.assertNotIn("close to a tie", self.section)
        self.assertNotIn("more generous than a real hook", self.section)

    def test_the_commit_and_time_were_filled_in_at_the_go_ahead(self):
        self.assertNotIn("TO BE FILLED IN AT THE GO-AHEAD", self.section)
        self.assertIn("ec076ecf895fde34b810821cc2b7658edaf500fa", self.section)
        self.assertIn("this line was written 2026-12-01 04:50 UTC", self.section)

    def test_no_question_text_is_in_the_section(self):
        # ids, counts and digests only: the section names no question id of the real file
        self.assertNotIn("_abs", self.section)


class RepeatedSessionTests(unittest.TestCase):
    """A haystack that holds one session twice must not stop the Basic Memory arm."""

    def arm(self):
        from longhaul.systems import basic_memory as bm
        from longhaul.systems.base import Scope, Session, Turn

        calls = []

        class Client:
            def call(self, tool, arguments):
                # the product refuses a second write of a note that exists
                refused = any(arguments["identifier"] == c["identifier"] for c in calls)
                calls.append(arguments)
                return None, None, refused

        system = bm.BasicMemory.__new__(bm.BasicMemory)
        system.obs_cap, system.writes, system.repeats = None, 0, 0
        system._client = lambda: Client()
        system._stop_client = lambda: None
        system._cli = lambda *args, **kwargs: ""
        scope = Scope("u", "p", "a")
        turns = (
            Turn("user", "The ferry to the island leaves at nine."),
            Turn("assistant", "Noted."),
        )
        return system, calls, scope, turns, Session

    def test_one_session_twice_in_a_haystack_is_stored_once(self):
        system, calls, scope, turns, Session = self.arm()
        report = system.seed(
            [
                Session("s_1", scope, "2023-03-10T13:21:00Z", turns),
                Session("s_2", scope, "2023-03-11T09:00:00Z", turns),
                Session("s_1", scope, "2023-03-10T17:38:00Z", turns),  # the same session again
            ]
        )
        self.assertEqual(2, report.sessions)
        self.assertEqual(2, len(calls))
        self.assertEqual((2, 1), (system.writes, system.repeats))

    def test_the_same_id_and_day_with_other_turns_is_another_note(self):
        system, calls, scope, turns, Session = self.arm()
        other = turns[:1]
        system.seed(
            [
                Session("s_1", scope, "2023-03-10T13:21:00Z", turns),
                Session("s_1", scope, "2023-03-10T17:38:00Z", other),
            ]
        )
        self.assertEqual(2, len(calls))
        self.assertNotEqual(calls[0]["identifier"], calls[1]["identifier"])
        self.assertTrue(calls[1]["identifier"].endswith(".md"))


if __name__ == "__main__":
    unittest.main()
