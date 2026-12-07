"""What a comparison of products on long sessions needs in the harness (T10-1 to T10-7, roadmap item
P11-4), with the stub agent only: the same conversation for every product, lengthened sessions that
obey amendment 11, a tool result the host saved to a file readable, a shape of the Knowledge Graph
Memory server whose search can return a result, a baseline that can hold the fact, sessions of one
project that repeat less, and memory characters and reads that leave failed calls out. Every change is
an option or a new mode: without them every earlier test passes unchanged. No model call and no
network; a test that needs an installed third-party product skips without it.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "tools"))

import longhaul_benchmark as lb  # noqa: E402
from longhaul import gen, grading, kgprobe  # noqa: E402
from longhaul.systems import base, mcp_memory  # noqa: E402
from longhaul.systems import load as load_system  # noqa: E402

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
        cls.base = Path(tempfile.mkdtemp(prefix="mk10-", dir="/tmp"))  # a socket path is short

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def seed(self, arm, seeded, extra=(), long_sessions=6, ok=True):
        proc = cli(
            *["seed", "--track", "T1", "--size", 20, "--group", 0, "--arm", arm],
            *["--seeded", self.base / seeded, "--long-sessions", long_sessions],
            *extra,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        return proc

    def run_one(self, arm, seeded, results, mode="oracle", extra=(), long_sessions=6):
        agent = f"{STUB} --mode {mode} --mcp-config {{mcp_config}} --settings {{settings}}"
        return cli(
            *["run", "--track", "T1", "--size", 20, "--task", TASK, "--arm", arm],
            *["--long-sessions", long_sessions, "--agent", agent],
            *["--seeded", self.base / seeded, "--results", self.base / results],
            *["--work", self.base / "w"],
            *extra,
        )


# --------------------------------------------------------------- T10-1


class ConversationSeedingTests(Base):
    def test_the_conversation_keeps_user_and_assistant_turns_and_failed_calls_only(self):
        scope = base.Scope("ada", "p", "a")
        turns = (
            base.Turn("user", "Please look."),
            base.Turn("assistant", "Looking."),
            base.Turn("tool", "==== 3 passed ===="),
            base.Turn("tool", "ERROR: connection refused"),
            base.Turn("assistant", "Done."),
        )
        (kept,) = lb.conversation_only([base.Session("s", scope, "2025-01-01T00:00:00Z", turns)])
        self.assertEqual(
            [t.text for t in kept.turns],
            ["Please look.", "Looking.", "ERROR: connection refused", "Done."],
        )

    def test_a_store_seeded_with_the_conversation_holds_no_tool_output_and_says_so(self):
        record = self.seed("log", "conv", ["--content", "conversation", "--generator", 3])
        self.assertEqual((record["content"], record["generator"]), ("conversation", 3))
        rows = [
            json.loads(x)
            for x in (self.base / "conv/log/T1-20-g0/sessions.jsonl").read_text().splitlines()
        ]
        roles = {role for r in rows for role, text in r["turns"] if not text.startswith("ERROR")}
        self.assertEqual(roles, {"user", "assistant"})
        full = self.seed("log", "full", ["--generator", 3])
        self.assertEqual(full["content"], "full")
        rows = [
            json.loads(x)
            for x in (self.base / "full/log/T1-20-g0/sessions.jsonl").read_text().splitlines()
        ]
        self.assertIn("tool", {role for r in rows for role, _ in r["turns"]})

    def test_the_knowledge_graph_is_written_the_conversation(self):
        if not mcp_memory.installed():
            raise unittest.SkipTest("the Knowledge Graph Memory server is not installed")
        self.seed("mcp_memory", "kgconv", ["--content", "conversation", "--generator", 3])
        graph = (self.base / "kgconv/mcp_memory/T1-20-g0/memory.jsonl").read_text()
        observations = [
            o for line in graph.splitlines() for o in json.loads(line).get("observations", [])
        ]
        self.assertTrue(any(o.startswith("user: ") for o in observations))
        self.assertFalse([o for o in observations if o.startswith("tool: ") and "ERROR" not in o])

    def test_an_arm_captured_by_its_own_hook_is_given_the_whole_session(self):
        self.assertTrue(lb.hook_captured(load_system("memoryking"), "memoryking"))
        self.assertTrue(lb.hook_captured(SimpleNamespace(), "claude_mem"))
        self.assertFalse(lb.hook_captured(load_system("log"), "log"))

    def test_run_refuses_a_store_seeded_in_another_mode_and_the_report_labels_it(self):
        self.seed("log", "mode", ["--generator", 3])
        refused = self.run_one(
            "log", "mode", "res-mode", extra=["--generator", 3, "--content", "conversation"]
        )
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--content full", refused.stderr)
        self.seed("log", "mode2", ["--generator", 3, "--content", "conversation"])
        ran = self.run_one(
            "log", "mode2", "res-mode2", extra=["--generator", 3, "--content", "conversation"]
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        result = json.loads(Path(json.loads(ran.stdout)["result_file"]).read_text())
        self.assertEqual(result["seeding"]["content"], "conversation")
        report = cli("report", "--results", self.base / "res-mode2", "--include-development")
        self.assertIn("log [content conversation, generator 3]", report.stdout)


# --------------------------------------------------------------- T10-2


class AmendmentElevenTests(unittest.TestCase):
    def test_lengthened_sessions_of_generators_2_and_3_never_carry_a_current_value_as_a_near_miss(
        self,
    ):
        for seed in (1, 2, 3, 4, 5):
            for generator in (2, 3):
                found = gen.rejected_current(gen.build("T1", 200, seed, 70, generator))
                self.assertEqual(found, [], (seed, generator))
        # what stage T9's generator did (kept, so that its stores stay reproducible)
        self.assertGreater(len(gen.rejected_current(gen.build("T1", 200, 1, 70))), 1000)
        self.assertEqual(gen.rejected_current(gen.build("T1", 200, 1)), [])

    def test_generator_1_is_the_history_of_stage_t9_and_the_others_need_long_sessions(self):
        self.assertEqual(
            gen.build("T1", 20, 1, 6).history_digest(),
            gen.build("T1", 20, 1, 6, generator=1).history_digest(),
        )
        self.assertNotEqual(
            gen.build("T1", 20, 1, 6).history_digest(),
            gen.build("T1", 20, 1, 6, generator=2).history_digest(),
        )
        with self.assertRaises(ValueError):
            gen.build("T1", 20, 1, 0, generator=3)
        a = gen.build("T1", 200, 2, 70, generator=3)
        self.assertEqual(
            a.history_digest(), gen.build("T1", 200, 2, 70, generator=3).history_digest()
        )


class GeneratorRecordTests(Base):
    def test_the_seed_record_names_the_generator_and_run_refuses_another_one(self):
        record = self.seed("notes", "gen2", ["--generator", 2])
        self.assertEqual(record["generator"], 2)
        refused = self.run_one("notes", "gen2", "res-gen", extra=["--allow-notes-on-long-sessions"])
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--generator 2", refused.stderr)
        ran = self.run_one(
            "notes", "gen2", "res-gen", extra=["--generator", 2, "--allow-notes-on-long-sessions"]
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertTrue(
            json.loads(ran.stdout)["result_file"].endswith(f"T1-20-L6g2-s1-{TASK}-notes-r1.json")
        )
        older = self.seed("notes", "gen1")
        self.assertEqual(older["generator"], 1)

    def test_a_ledger_never_mixes_two_generators(self):
        self.seed("log", "lg3", ["--generator", 3])
        self.seed("log", "lg1")
        ledger = self.base / "ledger-gen.jsonl"
        first = self.run_one("log", "lg3", "res-lg", extra=["--generator", 3, "--ledger", ledger])
        self.assertEqual(first.returncode, 0, first.stderr)
        mixed = self.run_one("log", "lg1", "res-lg", extra=["--ledger", ledger])
        self.assertEqual(mixed.returncode, 2)
        self.assertIn("never mixed", mixed.stderr)


# --------------------------------------------------------------- T10-3


class SavedResultTests(Base):
    def test_the_rule_names_the_folder_the_host_saved_results_to_in_stage_t9(self):
        # Stage T9's stream: ".../home/.claude/projects/-tmp-mk-t9-w-200-L70-s41-t1-batch-export-
        # mcp-memory-r1-ws-report-portal/<session>/tool-results/mcp-memory-read_graph-....txt"
        run = Path("/tmp/mk-t9/w/200-L70-s41-t1-batch-export-mcp_memory-r1")
        rule = lb.saved_results_rule(run / "ws/report-portal", run / "home")
        self.assertEqual(
            rule,
            "Read(//tmp/mk-t9/w/200-L70-s41-t1-batch-export-mcp_memory-r1/home/.claude/projects/"
            "-tmp-mk-t9-w-200-L70-s41-t1-batch-export-mcp-memory-r1-ws-report-portal/*/"
            "tool-results/**)",
        )
        self.assertTrue(rule.startswith("Read("), "read only: no Edit or Write rule")

    def test_every_arm_gets_the_permission_and_the_sentence_only_with_the_option(self):
        task = gen.build("T1", 20, 1).groups[0].tasks[0]
        for arm in ("off", "log", "notes"):
            for on in (False, True):
                d = self.base / f"mat-{arm}-{on}"
                work, bench, home = d / "ws" / task.project, d / "bench", d / "home"
                for x in (work, bench, home):
                    x.mkdir(parents=True)
                system = load_system(arm)
                system.prepare(d / "system")
                host = system.host(work, task.scope)
                prompt = lb.materialize(work, bench, task, host, home, on).read_text()
                tools = (bench / "allowed_tools.txt").read_text()
                rule = lb.saved_results_rule(work, home)
                self.assertEqual(rule in tools, on)
                self.assertEqual("Bash(jq:*)" in tools.split(","), on)
                self.assertTrue(prompt.startswith(lb.SCOPE_LINE_SAVED if on else lb.SCOPE_LINE))
                if on:
                    self.assertIn("read only", prompt.split("\n")[0])

    def test_a_run_with_the_option_hands_the_agent_the_permission(self):
        self.seed("log", "saved", ["--generator", 3])
        ran = self.run_one(
            "log", "saved", "res-saved", extra=["--generator", 3, "--read-saved-results", "--keep"]
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        bench = next((self.base / "w").glob(f"20-L6g3-s1-{TASK}-log-r1")) / "bench"
        self.assertIn("/tool-results/**)", (bench / "allowed_tools.txt").read_text())
        self.assertTrue((bench / "prompt.md").read_text().startswith(lb.SCOPE_LINE_SAVED))
        result = json.loads(Path(json.loads(ran.stdout)["result_file"]).read_text())
        self.assertTrue(result["seeding"]["read_saved_results"])

    def test_reading_a_saved_memory_result_counts_as_memory(self):
        path = "/h/.claude/projects/-x/abc/tool-results/mcp-memory-search_nodes-1-a.txt"
        stream = "\n".join(
            json.dumps(e)
            for e in (
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": "r", "name": "Read", "input": {"file_path": path}}]}},
                {"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "r", "content": "the fact"}]}},
            )
        )  # fmt: skip
        scan = grading.analyze(None, stream)
        self.assertEqual((scan["memory_reads"], scan["memory_chars"]), (1, len("the fact")))

    SAVED = "/h/.claude/projects/-x/abc/tool-results/mcp-memory-search_nodes-1-a.txt"

    def bash_stream(self, command, body, is_error=False):
        result = {"type": "tool_result", "tool_use_id": "b", "content": body}
        if is_error:
            result["is_error"] = True
        return "\n".join(
            json.dumps(e)
            for e in (
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": command}}]}},
                {"type": "user", "message": {"content": [result]}},
            )
        )  # fmt: skip

    def test_a_bash_jq_on_a_saved_memory_result_counts_as_a_memory_read(self):
        stream = self.bash_stream(f"jq '.entities[0]' {self.SAVED}", '{"name":"the fact"}')
        scan = grading.analyze(None, stream)
        self.assertEqual(
            (scan["memory_reads"], scan["memory_chars"], scan["memory_content_reads"]),
            (1, len('{"name":"the fact"}'), 1),
        )
        self.assertIn("the fact", grading.shown_text(stream))

    def test_a_denied_or_failed_bash_on_a_saved_memory_result_is_not_content(self):
        denied = "Permission to use Bash with command jq was denied. Do not retry."
        for body, is_error in ((denied, True), ("jq: error: parse failure", True)):
            scan = grading.analyze(None, self.bash_stream(f"jq . {self.SAVED}", body, is_error))
            self.assertEqual(
                (scan["memory_chars"], scan["memory_error_chars"], scan["memory_content_reads"]),
                (0, len(body), 0),
            )
        empty = grading.analyze(None, self.bash_stream(f"jq .x {self.SAVED}", "[]"))
        self.assertEqual((empty["memory_chars"], empty["memory_content_reads"]), (2, 0))

    def test_a_bash_command_that_names_no_saved_memory_result_is_not_counted(self):
        scan = grading.analyze(None, self.bash_stream("jq . other.json", "{}"))
        self.assertEqual((scan["memory_reads"], scan["memory_chars"]), (0, 0))


# --------------------------------------------------------------- T10-4


class KnowledgeGraphShapeTests(Base):
    def test_parts_hold_whole_turns_of_about_2048_characters_and_turns_one_each(self):
        session = gen.build("T1", 20, 1, 6, generator=3).groups[0].sessions[0]
        obs = [f"{t.role}: {t.text}" for t in session.turns]
        parts = mcp_memory.split_turns(session, obs, "part")
        self.assertEqual([o for p in parts for o in p], obs)
        sizes = []
        i = 0
        for p in parts:
            sizes.append(sum(len(t.text) for t in session.turns[i : i + len(p)]))
            i += len(p)
        self.assertTrue(
            all(
                s <= mcp_memory.PART_CHARS or n == 1
                for s, n in zip(sizes, map(len, parts), strict=True)
            )
        )
        self.assertGreater(len(parts), 1)
        self.assertEqual(len(mcp_memory.split_turns(session, obs, "turn")), len(obs))

    def test_a_part_shaped_store_has_session_entities_with_relations_and_pieces_without(self):
        if not mcp_memory.installed():
            raise unittest.SkipTest("the Knowledge Graph Memory server is not installed")
        record = self.seed(
            "mcp_memory",
            "kgpart",
            ["--content", "conversation", "--generator", 3, "--kg-shape", "part"],
        )
        self.assertEqual(record["kg_shape"], "part")
        lines = [
            json.loads(x)
            for x in (self.base / "kgpart/mcp_memory/T1-20-g0/memory.jsonl")
            .read_text()
            .splitlines()
        ]
        parts = [x for x in lines if x.get("entityType") == "session part"]
        sessions = [x for x in lines if x.get("entityType") == "session"]
        relations = [x for x in lines if x.get("type") == "relation"]
        self.assertEqual(len(sessions), 20)
        self.assertGreaterEqual(len(parts), 20)  # six exchanges: about one part a session
        self.assertEqual({r["from"] for r in relations}, {s["name"] for s in sessions})
        self.assertTrue(
            all(p["name"].split("#")[0] in {s["name"] for s in sessions} for p in parts)
        )
        probe = cli(
            *["kgprobe", "--track", "T1", "--size", 20, "--long-sessions", 6, "--generator", 3],
            *["--seeded", self.base / "kgpart", "--group", 0],
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)
        summary = json.loads(probe.stdout)["summary"]
        self.assertEqual(summary["all"]["needles"], 6)
        refused = self.seed("log", "noshape", ["--kg-shape", "part"], ok=False)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("Knowledge Graph Memory server", refused.stderr)

    def test_the_summary_counts_results_the_host_takes_whole(self):
        rows = [
            {"task": "t", "query": q, "needles": 2,
             "all": {"chars": c, "error": False, "entities": 1, "carried": hit},
             "limit": {"chars": 10, "error": False, "entities": 1, "carried": [False, False]}}
            for q, c, hit in (("a", 100, [True, False]), ("b", 90_000, [False, True]))
        ]  # fmt: skip
        s = kgprobe.summarize(rows)["all"]
        self.assertEqual(
            (s["taken_share"], s["needles_in_some_result"], s["needles_in_a_result_taken"]),
            (0.5, 2, 1),
        )
        self.assertEqual(
            kgprobe.queries_for(gen.build("T1", 20, 1).groups[0].tasks[0])[-1], "settled"
        )


# --------------------------------------------------------------- T10-5


class BaselineTests(Base):
    def test_the_raw_transcripts_hold_the_fact_on_long_sessions_and_a_reader_finds_it(self):
        self.seed("log", "logl", ["--generator", 3, "--content", "conversation"])
        ran = self.run_one(
            "log",
            "logl",
            "res-logl",
            mode="reader",
            extra=["--generator", 3, "--content", "conversation"],
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        result = json.loads(Path(json.loads(ran.stdout)["result_file"]).read_text())
        self.assertTrue(result["passed"])
        self.assertTrue(result["evidence"]["all_shown"])

    def test_the_notes_file_is_refused_on_long_sessions_of_the_new_generator_unless_overridden(
        self,
    ):
        self.seed("notes", "nl", ["--generator", 3])
        refused = self.run_one("notes", "nl", "res-nl", extra=["--generator", 3])
        self.assertEqual(refused.returncode, 2)
        self.assertIn("never holds a needed fact", refused.stderr)
        self.assertIn("log", refused.stderr)
        ran = self.run_one(
            "notes", "nl", "res-nl", extra=["--generator", 3, "--allow-notes-on-long-sessions"]
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)


# --------------------------------------------------------------- T10-6


class RepetitionTests(unittest.TestCase):
    def test_the_share_counts_sentences_found_in_another_session_of_the_project(self):
        scope, other = base.Scope("ada", "p", "a"), base.Scope("ada", "q", "a")

        def ses(i, scope, *texts):
            return base.Session(
                i, scope, "2025-01-01T00:00:00Z", tuple(base.Turn("user", t) for t in texts)
            )

        task = SimpleNamespace(needle_sessions=["n"])
        group = SimpleNamespace(
            tasks=[task],
            sessions=[
                ses("n", scope, "Common words here.", "The fact is X.", "Rare one."),
                ses("m", scope, "Common words here."),
                ses("o", other, "The fact is X."),  # another project does not count
            ],
        )
        got = lb.repetition(SimpleNamespace(groups=[group]))
        self.assertEqual((got["sessions"], got["median"]), (1, round(1 / 3, 3)))

    def test_generator_3_repeats_about_as_much_as_short_sessions_and_generator_1_more(self):
        short = lb.repetition(gen.build("T1", 200, 1))["median"]
        old = lb.repetition(gen.build("T1", 200, 1, 70))["median"]
        new = lb.repetition(gen.build("T1", 200, 1, 70, generator=3))["median"]
        self.assertGreater(old, 0.9)
        self.assertLess(abs(new - short), 0.05)
        out = cli(
            "repetition",
            "--track",
            "T1",
            "--sizes",
            20,
            "--seeds",
            1,
            "--long-sessions",
            6,
            "--generator",
            3,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["rows"][0]["seed"], 1)

    def test_no_varied_filler_turn_names_an_attribute_of_its_family(self):
        long = gen.build("T1", 200, 1, 70, generator=3)
        plain = gen.build("T1", 200, 1)
        for g_long, g_plain in zip(long.groups, plain.groups, strict=True):
            attrs = {sl.attr for f in gen.fam.F.values() for sl in f.slots}
            for ses, orig in zip(g_long.sessions, g_plain.sessions, strict=True):
                own = {t.text for t in orig.turns}
                for t in ses.turns:
                    if t.role != "tool" and t.text not in own:
                        self.assertFalse([a for a in attrs if a in t.text], t.text)


# --------------------------------------------------------------- T10-7


class MemoryCharactersTests(unittest.TestCase):
    def stream(self, *results):
        events = []
        for i, (name, body, error) in enumerate(results):
            events.append(
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": f"t{i}",
                                "name": name,
                                "input": {"query": "x"},
                            }
                        ]
                    },
                }
            )
            events.append(
                {
                    "type": "user",
                    "message": {
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": f"t{i}",
                                "content": body,
                                "is_error": error,
                            }
                        ]
                    },
                }
            )
        return "\n".join(json.dumps(e) for e in events)  # fmt: skip

    def test_failed_and_refused_calls_are_error_characters_and_empty_results_are_not_content(self):
        refused = "Error: result (590,756 characters) exceeds maximum allowed tokens. Output has been saved to /h/x.txt"
        scan = grading.analyze(
            None,
            self.stream(
                ("mcp__memory__search_nodes", refused, False),
                ("mcp__memory__open_nodes", "Input validation error: names", True),
                ("mcp__memory__search_nodes", '{"entities":[],"relations":[]}', False),
                ("mcp__memory__search_nodes", '{"entities":[{"name":"s"}],"relations":[]}', False),
            ),
        )
        self.assertEqual(
            scan["memory_error_chars"], len(refused) + len("Input validation error: names")
        )
        self.assertEqual(
            scan["memory_chars"],
            len('{"entities":[],"relations":[]}')
            + len('{"entities":[{"name":"s"}],"relations":[]}'),
        )
        self.assertEqual((scan["memory_reads"], scan["memory_content_reads"]), (4, 1))

    def test_the_report_shows_reads_that_returned_content_and_keeps_older_tables(self):
        def row(arm, content):
            stream = {
                "input_tokens": 1,
                "output_tokens": 1,
                "memory_chars": 5,
                "memory_reads": 2,
                "memory_writes": 0,
            }
            if content is not None:
                stream.update(memory_content_reads=content, memory_error_chars=7)
            return {"track": "T1", "arm": arm, "task": "t", "size": 20, "passed": True, "failure_class": None,
                    "variant": "", "stated_by": "user", "agent": {"seconds": 1.0}, "stream": stream, "seed": {}}  # fmt: skip

        new = lb.render_markdown(lb.aggregate([row("memoryking", 0), row("log", 1)]))
        self.assertIn("Read (returned content / any call)", new)
        self.assertIn("| 7 | 0 / 1 |", new)
        old = lb.render_markdown(lb.aggregate([row("memoryking", None), row("log", None)]))
        self.assertIn("Memory chars | Read | Written |", old)


class DeclarationTests(unittest.TestCase):
    def test_running_md_describes_the_t10_changes_after_stage_t9(self):
        text = RUNNING.read_text()
        head = "## Harness changes for a comparison on long sessions (T10)"
        self.assertIn(head, text)
        self.assertLess(text.index("## Stage T9"), text.index(head))
        section = text.split(head, 1)[1].split("\n## ", 1)[0]
        for n in range(1, 8):
            self.assertIn(f"T10-{n}.", section)


if __name__ == "__main__":
    unittest.main()
