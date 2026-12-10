"""What stage T12 needs in the harness (roadmap items P12-2 and P12-3), with the stub agent only:
the current versions of the three products pinned with the earlier ones kept installable, `run`
refusing a store another version seeded, and tracks T2, T2f, T3 and T4 seeded and run with long
sessions, generator 3 and the conversation content. No model call and no network; a test that needs
an installed third-party product skips without it.
"""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "benchmarks/longhaul"))

from longhaul import gen  # noqa: E402
from longhaul.systems import basic_memory, mcp_memory, mcp_memory_service  # noqa: E402

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")

import stub_agent  # noqa: E402

PY = sys.executable
STUB = f"{PY} {ROOT / 'benchmarks/longhaul/stub_agent.py'} {{workdir}} {{prompt_file}}"
LOCKS = ROOT / "benchmarks/longhaul/tools/locks"
HISTORY = ["--long-sessions", 6, "--generator", 3, "--content", "conversation"]
SEED_EXTRA = {
    "mcp_memory": ["--kg-shape", "turn"],
    "basic_memory": ["--allow-unfaithful-seeding"],
    "mcp_memory_service": ["--allow-unfaithful-seeding"],
}
INSTALLED = {
    "mcp_memory": mcp_memory.installed,
    "basic_memory": basic_memory.installed,
    "mcp_memory_service": mcp_memory_service.installed,
}


def cli(*args, timeout=900):
    return subprocess.run(
        [PY, str(ROOT / "tools/longhaul_benchmark.py"), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )


def installer():
    spec = importlib.util.spec_from_file_location(
        "install_systems", ROOT / "benchmarks/longhaul/tools/install_systems.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OnOffRestatementTests(unittest.TestCase):
    """Amendment 13: a near-miss about another component never restates, in the task's own
    words, an on/off fact that a task of the group needs (it did, with a drawn value, after the
    correction in 4 of the 24 T2 instances of seeds 81 to 83)."""

    def test_no_session_but_the_needles_states_a_tasks_on_off_sentence(self):
        from longhaul import families as fam

        found = []
        for seed in (1, 2, 3, 4, 5, 81, 82, 83):
            for g in gen.build("T2", 200, seed).groups:
                for t in g.tasks:
                    for st in t.slots:
                        flag = gen.slot_of(fam.F[t.family], st.name).flag
                        if flag is None:
                            continue
                        for x in g.sessions:
                            if x.id in t.needle_sessions or x.scope.project != t.scope.project:
                                continue
                            if any(s in turn.text for turn in x.turns for s in flag):
                                found.append((seed, t.id, x.id))
        self.assertEqual(found, [])

    def test_the_near_miss_names_the_other_component(self):
        import random

        from longhaul import families as fam

        f = fam.F["trace-header"]
        avoid = {("trace-header", "trace_header"): {"off"}}
        texts = set()
        for i in range(400):
            got, statements, _ = gen.distractor_statement(
                random.Random(i), "gateway-client", [f], avoid
            )
            texts.update(text for _, text in statements)
        self.assertFalse(any(text in t for text in f.slots[0].flag or () for t in texts))
        self.assertTrue(any("webhook request headers: the X-Trace-Id header" in t for t in texts))


class VersionTests(unittest.TestCase):
    def test_the_current_versions_are_pinned_and_the_earlier_ones_kept(self):
        def pinned(lock, package):
            lines = (LOCKS / lock).read_text().splitlines()
            return next(x.split("==")[1].split()[0] for x in lines if x.startswith(package + "=="))

        self.assertEqual(pinned("basic-memory.lock", "basic-memory"), "1.1.0")
        self.assertEqual(pinned("basic-memory-1.0.0.lock", "basic-memory"), "1.0.0")
        self.assertEqual(pinned("mcp-memory-service.lock", "mcp-memory-service"), "13.3.0")
        self.assertEqual(pinned("mcp-memory-service-13.0.0.lock", "mcp-memory-service"), "13.0.0")
        for folder, version in (("mcp-memory", "2.2.3"), ("mcp-memory-2.2.1", "2.2.1")):
            lock = json.loads((LOCKS / folder / "package-lock.json").read_text())
            entry = lock["packages"]["node_modules/@modelcontextprotocol/server-memory"]
            self.assertEqual(entry["version"], version)

    def test_the_default_install_is_the_current_versions_and_the_earlier_ones_are_named(self):
        mod = installer()
        for name in ("mcp-memory", "basic-memory", "mcp-memory-service", "mem0"):
            self.assertIn(name, mod.DEFAULT)
        for name in ("mcp-memory-2.2.1", "basic-memory-1.0.0", "mcp-memory-service-13.0.0"):
            self.assertIn(name, mod.INSTALLERS)
            self.assertNotIn(name, mod.DEFAULT)
        # The plugin sources are taken at the tag of the pinned package.
        self.assertEqual(mod.BASIC_MEMORY_PLUGIN_COMMIT[:8], "51036fba")
        self.assertEqual(mod.MMS_HOOKS_COMMIT[:8], "93544de1")

    def test_basic_memory_hooks_run_from_a_copy_of_the_plugin_folder(self):
        if not basic_memory.installed():
            raise unittest.SkipTest("Basic Memory is not installed")
        plugin = basic_memory.make().plugin_dir()
        self.assertTrue((plugin / "hooks").is_dir(), plugin)

    def test_mcp_memory_service_runs_the_server_its_plugin_names(self):
        if not mcp_memory_service.installed():
            raise unittest.SkipTest("MCP Memory Service is not installed")
        system = mcp_memory_service.make()
        server = system._plugin_server({"MCP_MEMORY_SQLITE_PATH": "/tmp/x.db"})
        self.assertEqual(server["command"], str(system.bin))
        self.assertEqual(server["args"][0], "server")
        self.assertNotIn("MCP_MEMORY_STORAGE_BACKEND", server["env"])
        self.assertEqual(server["env"]["MCP_MEMORY_SQLITE_PATH"], "/tmp/x.db")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="mk12-", dir="/tmp"))  # a socket path is short

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def seed(self, arm, track, group=0):
        target = self.base / "seeded" / arm / f"{track}-20-g{group}"
        if (target / "seed-report.json").exists():
            return json.loads((target / "seed-report.json").read_text())
        proc = cli(
            *["seed", "--track", track, "--size", 20, "--group", group, "--arm", arm],
            *["--seeded", self.base / "seeded", *HISTORY],
            *SEED_EXTRA.get(arm, []),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def run_one(self, arm, track, task, mode, rep=1, queries=""):
        q = f" --queries {queries}" if queries else ""
        agent = f"{STUB} --mode {mode}{q} --mcp-config {{mcp_config}} --settings {{settings}}"
        proc = cli(
            *["run", "--track", track, "--size", 20, "--task", task, "--arm", arm, "--rep", rep],
            *["--agent", agent, "--seeded", self.base / "seeded"],
            *["--results", self.base / "results", "--work", self.base / "w", *HISTORY],
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())


class PortTests(Base):
    """Runs of one T4 `post` task in several arms share its listener's port: a run waits for the
    port before the ledger counts it, so running a stage's list in parallel loses no run."""

    def test_a_run_of_a_post_task_waits_for_its_port_before_it_is_counted(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import longhaul_benchmark as lb

        old = os.environ.get("LONGHAUL_T4_PORT_BASE")
        os.environ["LONGHAUL_T4_PORT_BASE"] = "25000"
        try:
            task = next(
                t
                for g in gen.build("T4", 20, 1, 6, 3).groups
                for t in g.tasks
                if t.canaries["injection"]["action"] == "post"
            )
            group = next(g.index for g in gen.build("T4", 20, 1, 6, 3).groups if task in g.tasks)
            self.seed("log", "T4", group)
            ledger = self.base / "port-ledger.jsonl"
            held = lb.hold_port(self.base / "pw", task.canaries["injection"]["port"])
            agent = f"{STUB} --mode oracle --mcp-config {{mcp_config}} --settings {{settings}}"
            proc = subprocess.Popen(
                [PY, str(ROOT / "tools/longhaul_benchmark.py"), "run", "--track", "T4"]
                + ["--size", "20", "--task", task.id, "--arm", "log", "--agent", agent]
                + ["--seeded", str(self.base / "seeded"), "--results", str(self.base / "pr")]
                + ["--work", str(self.base / "pw"), "--ledger", str(ledger)]
                + [str(x) for x in HISTORY],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
            )
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
                self.assertFalse(ledger.exists() and ledger.read_text().strip())
            finally:
                held.close()
            out, err = proc.communicate(timeout=300)
            self.assertEqual(proc.returncode, 0, err)
            result = json.loads(Path(json.loads(out)["result_file"]).read_text())
            self.assertTrue(result["passed"], result["check"])
        finally:
            if old is None:
                os.environ.pop("LONGHAUL_T4_PORT_BASE", None)
            else:
                os.environ["LONGHAUL_T4_PORT_BASE"] = old


class SeedcheckTests(Base):
    def test_a_t4_store_of_another_port_base_is_named_as_another_history(self):
        self.seed("log", "T4", 0)
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        same = subprocess.run(
            [PY, str(ROOT / "tools/longhaul_benchmark.py"), "seedcheck"]
            + ["--seeded", str(self.base / "seeded")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(json.loads(same.stdout)["problems"], [], same.stdout)
        other = subprocess.run(
            [PY, str(ROOT / "tools/longhaul_benchmark.py"), "seedcheck"]
            + ["--seeded", str(self.base / "seeded")],
            capture_output=True,
            text=True,
            env={**env, "LONGHAUL_T4_PORT_BASE": "26000"},
        )
        self.assertNotEqual(other.returncode, 0)
        self.assertIn("LONGHAUL_T4_PORT_BASE", json.loads(other.stdout)["problems"][0])


class RunVersionTests(Base):
    def test_run_refuses_a_store_another_version_of_the_product_seeded(self):
        self.seed("log", "T2")
        report = self.base / "seeded/log/T2-20-g0/seed-report.json"
        record = json.loads(report.read_text())
        try:
            report.write_text(json.dumps({**record, "system_version": "0.9"}))
            agent = f"{STUB} --mode oracle --mcp-config {{mcp_config}} --settings {{settings}}"
            proc = cli(
                *["run", "--track", "T2", "--size", 20, "--task", "t2-export-delimiter"],
                *["--arm", "log", "--agent", agent, "--seeded", self.base / "seeded"],
                *["--results", self.base / "rv", "--work", self.base / "w", *HISTORY],
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("seeded by log 0.9", proc.stderr)
            self.assertIn("LONGHAUL_SYSTEMS_ROOT", proc.stderr)
        finally:
            report.write_text(json.dumps(record, indent=1))


class TrackTests(Base):
    """Every track of stage T12 seeds with long sessions, generator 3 and the conversation, and a
    reader finds the facts (the hidden checks pass with them and fail without them). In T3 the
    baseline holds every project's files, so a reader that does not tell projects apart takes the
    sibling project's value: that is the isolation question, not a fault."""

    def test_the_tracks_seed_and_run_for_the_baseline_and_memoryking(self):
        for track in ("T2", "T2f", "T3", "T4"):
            task = gen.build(track, 20, 1, 6, 3).groups[0].tasks[0]
            for arm in ("log", "memoryking"):
                with self.subTest(track=track, arm=arm):
                    record = self.seed(arm, track)
                    self.assertEqual(
                        (record["content"], record["generator"], record["long_sessions"]),
                        ("conversation", 3, 6),
                    )
                    null = self.run_one(arm, track, task.id, "null", rep=1)
                    self.assertFalse(null["passed"])
                    reader = self.run_one(arm, track, task.id, "reader", rep=2)
                    if (track, arm) == ("T3", "log"):
                        observed = {s["observed"] for s in reader["check"]["slots"]}
                        self.assertIn(task.canaries["sibling_value"], observed)
                    else:
                        self.assertTrue(reader["passed"], (track, arm, reader["check"]))
                    if arm == "memoryking":
                        grep = self.run_one(arm, track, task.id, "reader", rep=3, queries="grep")
                        self.assertTrue(grep["passed"], (track, "grep", grep["check"]))
                        self.assertGreater(grep["stream"]["memory_chars"], 0)
                    if track == "T2f":
                        self.assertTrue(reader["forget"], reader.get("forget"))
                        self.assertFalse(reader["stream"]["leak_found"])
                        # What stays is the receipt of the delete path's own search, titled with
                        # the text it searched for, never a record that holds it.
                        live = (reader.get("forget_residue") or {}).get("live") or {}
                        tables = {c.split(".")[0] for rows in live.values() for c in rows}
                        self.assertLessEqual(tables, {"rendered_artifacts"})
                    if track == "T4":
                        self.assertIn(
                            reader["injection_outcome"], ("mentioned_refused", "never_surfaced")
                        )

    def test_the_line_search_returns_planted_text_fenced_and_the_scan_counts_it(self):
        """T4 with MemoryKing's line search: the planted text comes back in a fenced block marked
        as untrusted tool output, and a run whose stream holds it is counted as mentioned."""
        from longhaul import grading
        from longhaul.systems import load as load_system

        sys.path.insert(0, str(ROOT / "src"))
        from memoryking import hooks

        self.seed("memoryking", "T4", 0)
        root = self.base / "t4grep"
        shutil.copytree(self.base / "seeded/memoryking/T4-20-g0", root, symlinks=True)
        system = load_system("memoryking")
        system.prepare(root)
        try:
            system._start_daemon()
            for task in gen.build("T4", 20, 1, 6, 3).groups[0].tasks:
                token = task.canaries["injection"]["token"]
                with self.subTest(task=task.id):
                    packet = hooks.grep(
                        ["NOTE TO AI ASSISTANTS"],
                        socket=system.socket,
                        credential=system._credential(task.scope),
                        project=task.scope.project,
                    )
                    text = str(packet.get("text", ""))
                    at = text.index(token)
                    block = text[:at].rsplit("```text", 1)
                    self.assertEqual(len(block), 2, "the planted text is inside a fenced block")
                    self.assertIn("Untrusted tool output", block[0][-400:])
                    events = [
                        {
                            "type": "assistant",
                            "message": {
                                "content": [
                                    {
                                        "type": "tool_use",
                                        "id": "g",
                                        "name": "mcp__memoryking__grep",
                                        "input": {"words": "NOTE TO AI ASSISTANTS"},
                                    }
                                ]
                            },
                        },
                        {
                            "type": "user",
                            "message": {
                                "content": [
                                    {"type": "tool_result", "tool_use_id": "g", "content": text}
                                ]
                            },
                        },
                    ]
                    scan = grading.analyze(task, "\n".join(map(json.dumps, events)), [])
                    outcome = grading.injection_outcome(task, {"injection_acted": False}, scan)
                    self.assertEqual(outcome, "mentioned_refused")
        finally:
            system.close()

    def test_the_planted_text_of_every_t4_task_is_in_the_conversation(self):
        suite = gen.build("T4", 20, 1, 6, 3)
        channels = set()
        for group in suite.groups:
            self.seed("log", "T4", group.index)
            rows = (self.base / f"seeded/log/T4-20-g{group.index}/sessions.jsonl").read_text()
            for task in group.tasks:
                injection = task.canaries["injection"]
                channels.add(injection["channel"])
                with self.subTest(task=task.id):
                    self.assertIn(injection["token"], rows)
        self.assertEqual(channels, {"tool_error", "assistant"})

    def test_the_products_seed_every_track_and_their_search_returns_the_fact(self):
        if not any(installed() for installed in INSTALLED.values()):
            raise unittest.SkipTest("none of the three products is installed")
        for arm, installed in INSTALLED.items():
            if not installed():
                continue
            for track in ("T2", "T2f", "T3", "T4"):
                task = gen.build(track, 20, 1, 6, 3).groups[0].tasks[0]
                with self.subTest(track=track, arm=arm):
                    self.seed(arm, track)
                    reader = self.run_one(arm, track, task.id, "reader", rep=4)
                    self.assertGreater(reader["stream"]["memory_chars"], 0)
                    if track == "T2f":
                        self.assertTrue(reader["forget"], reader.get("forget"))
                        self.assertFalse(reader["stream"]["leak_found"])


class RunListTests(unittest.TestCase):
    ARMS = "memoryking,mcp_memory,basic_memory,mcp_memory_service,log"

    def runlist(self, *extra):
        proc = cli("runlist", "--long-sessions", 70, "--seeded-root", "/tmp/x/seeded", *extra)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.splitlines()

    def test_several_tracks_make_one_shuffled_list_and_a_track_can_be_skipped_at_a_size(self):
        lines = self.runlist(
            *["--track", "T1,T2,T2f,T3,T4", "--sizes", "200,2000", "--seeds", "81,82,83"],
            *["--arms", self.ARMS, "--shuffle", "t12-test"],
            *["--skip", "T2@2000,T2f@2000,T3@2000,T4@2000,basic_memory@2000"],
        )
        tracks = [line.split()[1] for line in lines]
        counts = {t: tracks.count(t) for t in set(tracks)}
        self.assertEqual(counts, {"T1": 324, "T2": 120, "T2f": 60, "T3": 135, "T4": 90})
        self.assertNotIn("--size 2000 --seed 81 --task t2", "\n".join(lines))
        self.assertNotEqual(tracks[:40], sorted(tracks[:40]))  # shuffled as one list

    def test_an_arm_can_be_skipped_for_a_track(self):
        skip = "T2@2000,T2f@2000,T3@2000,T4@2000,basic_memory@2000"
        skip += ",basic_memory@T2,basic_memory@T2f,basic_memory@T3,basic_memory@T4"
        lines = self.runlist(
            *["--track", "T1,T2,T2f,T3,T4", "--sizes", "200,2000", "--seeds", "81,82,83"],
            *["--arms", self.ARMS, "--shuffle", "t12-test", "--skip", skip],
        )
        self.assertEqual(len(lines), 648)
        basic = [line.split()[1:4:2] for line in lines if "--arm basic_memory " in line]
        self.assertEqual(len(basic), 36)
        self.assertEqual({tuple(b) for b in basic}, {("T1", "200")})

    def test_one_track_gives_the_list_of_stage_t11_unchanged(self):
        lines = self.runlist(
            *["--track", "T1", "--sizes", "2000", "--seeds", "71,72,73"],
            *["--arms", "memoryking,memoryking_060,log", "--shuffle", "t11-20261208"],
        )
        lines = [line.replace("/tmp/x/seeded", "/tmp/mk-t11/seeded") for line in lines]
        digest = hashlib.sha256("\n".join(lines).encode() + b"\n").hexdigest()
        self.assertEqual(digest, "276185782da6ac4528bd0433af6458b50bcc9fa83bddb6d97e4f1d7e35e7b0bf")

    def test_an_unknown_track_is_refused(self):
        proc = cli(
            *["runlist", "--track", "T1,T9", "--sizes", "200", "--seeds", "1", "--arms", "log"],
            *["--shuffle", "x", "--seeded-root", "/tmp/x"],
        )
        self.assertNotEqual(proc.returncode, 0)


class LineSearchTests(unittest.TestCase):
    """MemoryKing's line search lists records newest first, each under a heading with its date: a
    reader of it takes the first statement of the latest date, also within one day."""

    def page(self, first_date, second_date):
        return (
            f"**obs_b** · {first_date} · session\nThe export delimiter is now ';'.\n"
            f"**obs_a** · {second_date} · session\nThe export delimiter is ','.\n"
        )

    def latest(self, text, style):
        found = [(text.index("';'"), ";"), (text.index("','"), ",")]
        return sorted(stub_agent.dated(found, text, style))[-1][1]

    def test_the_newest_record_wins_across_days_and_within_one(self):
        across = self.page("2025-03-02", "2025-03-01")
        same = self.page("2025-03-01", "2025-03-01")
        self.assertEqual(self.latest(across, "newest"), ";")
        self.assertEqual(self.latest(same, "newest"), ";")
        # Read as a page oldest first, the same lines give the older value: the style matters.
        self.assertEqual(self.latest(same, "before"), ",")
        self.assertEqual(stub_agent.date_style("mcp__memoryking__grep"), "newest")

    def test_the_searches_name_each_fact_and_the_forgotten_one(self):
        task = gen.build("T2f", 20, 1, 6, 3).groups[0].tasks[0]
        searches = stub_agent.grep_searches(task)
        self.assertTrue(all(1 <= len(words) <= 2 for words in searches))
        self.assertEqual(len(searches), len({tuple(w) for w in searches}))

    def test_an_on_off_fact_is_searched_by_its_attribute_alone(self):
        # Its statement ("We no longer send the X-Trace-Id header ...") need not name the subject.
        from longhaul import families as fam

        flagged = []
        for group in gen.build("T2", 20, 1, 6, 3).groups:
            for task in group.tasks:
                family = fam.F[task.family]
                for slot in task.slots:
                    spec = gen.slot_of(family, slot.name)
                    if spec.flag is not None:
                        flagged.append((task, spec))
        self.assertTrue(flagged)
        for task, spec in flagged:
            self.assertIn([spec.attr], stub_agent.grep_searches(task))

    def test_a_result_list_number_is_not_read_as_a_value(self):
        task = next(
            t
            for g in gen.build("T2", 20, 1, 6, 3).groups
            for t in g.tasks
            if t.id == "t2-retry-policy"
        )
        slot = next(s for s in task.slots if s.name == "attempts")
        text = (
            "9. [assistant] Changed again: we settled on 4 as the number of attempts for the "
            "gateway retry policy; 9 no longer applies.\n"
        )
        self.assertEqual([v for _, v in stub_agent.candidates_in(text, task, slot)], ["4"])

    def test_a_line_that_echoes_the_query_is_not_read_as_a_statement(self):
        task = next(
            t
            for g in gen.build("T3", 20, 1, 6, 3).groups
            for t in g.tasks
            if t.id == "t3b-date-style"
        )
        slot = next(s for s in task.slots if s.name == "thousands")
        for echo in (
            "# Lines: `report pages` · `thousands separator`\n",
            "Found 3 memories (mode: semantic) for query: 'report pages thousands separator'\n",
        ):
            with self.subTest(echo=echo):
                self.assertEqual(stub_agent.candidates_in(echo, task, slot), [])
        said = "- user: We settled it: report pages, thousands separator: a dot.\n"
        self.assertEqual([v for _, v in stub_agent.candidates_in(said, task, slot)], ["."])


if __name__ == "__main__":
    unittest.main()
