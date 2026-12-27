"""Codex as the agent host of the long-history benchmark (roadmap item P14-5), offline.

No model and no Codex. Every Codex-shaped line in this file was written from Codex's public
documentation, read on 2026-12-23, and the published source of Codex CLI 0.166.0 and 0.180.0;
none was captured from a real run. The first session of a stage is what confirms the shapes for
its version (`benchmarks/longhaul/CODEX-STAGE.md`). The whole path (seed, `run --host codex` through
`agent_codex.sh`, the hooks, the memory server, the hidden check, `codexcheck`, `report`) runs
with `fake_codex.py` as the program `codex`.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "tools"))

import longhaul_benchmark as lb  # noqa: E402
from longhaul import codex_stream, fake_codex, grading, grok_stream  # noqa: E402
from longhaul.systems import _package, memoryking_0100, memoryking_020  # noqa: E402
from longhaul.systems import memoryking as mk_arm  # noqa: E402

from memoryking import host_hooks, setup_host  # noqa: E402
from memoryking.adapters import mcp_common  # noqa: E402

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")

PY = sys.executable
LONGHAUL = ROOT / "benchmarks/longhaul"


def package(record):
    return record["codex"]["package"]


TASK = "t1-export-delimiter"
AGENT = f"{LONGHAUL / 'agent_codex.sh'} {{workdir}} {{prompt_file}}"
OURS = ("CODEX_HOME", "CODEX_API_KEY", "PYTHONPATH")

# Written from the documentation (non-interactive mode), values made up: not a recorded run.
DOCUMENTED = [
    {"type": "thread.started", "thread_id": "00000000-0000-7000-8000-000000000001"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "reasoning", "text": "**Plan**"}},
    {
        "type": "item.started",
        "item": {
            "id": "item_1",
            "type": "command_execution",
            "command": "/bin/bash -lc 'grep -rn delimiter history'",
            "aggregated_output": "",
            "exit_code": None,
            "status": "in_progress",
        },
    },
    {
        "type": "item.completed",
        "item": {
            "id": "item_1",
            "type": "command_execution",
            "command": "/bin/bash -lc 'grep -rn delimiter history'",
            "aggregated_output": "history/a.md:3: the delimiter is a pipe\n",
            "exit_code": 0,
            "status": "completed",
        },
    },
    {
        "type": "item.completed",
        "item": {
            "id": "item_2",
            "type": "mcp_tool_call",
            "server": "memoryking",
            "tool": "recall",
            "arguments": {"query": "delimiter"},
            "result": {
                "content": [{"type": "text", "text": "the delimiter is a pipe"}],
                "structured_content": None,
            },
            "error": None,
            "status": "completed",
        },
    },
    {
        "type": "item.completed",
        "item": {
            "id": "item_3",
            "type": "file_change",
            "changes": [{"path": "export.py", "kind": "update"}],
            "status": "completed",
        },
    },
    {"type": "item.completed", "item": {"id": "item_4", "type": "agent_message", "text": "Done."}},
    {
        "type": "turn.completed",
        "usage": {
            "input_tokens": 24763,
            "cached_input_tokens": 24448,
            "output_tokens": 122,
            "reasoning_output_tokens": 0,
        },
    },
]
SAVED = {"files": 1, "models": ["m"]}


def lines(*events):
    return "".join(json.dumps(e) + "\n" for e in events)


def item(**body):
    return {"type": "item.completed", "item": {"id": "item_9", **body}}


def rollout(home, *rows):
    """A session file in the shape the published source describes: not a recorded one."""
    path = Path(home, "sessions/2026/12/23/rollout-2026-12-23T10-00-00-x.jsonl")
    path.parent.mkdir(parents=True)
    path.write_text(
        "".join(json.dumps({"timestamp": "t", "type": k, "payload": p}) + "\n" for k, p in rows)
    )


def developer(text):
    content = [{"type": "input_text", "text": text}]
    return ("response_item", {"type": "message", "role": "developer", "content": content})


def cli(*args, env=None, timeout=600):
    base = {
        k: v
        for k, v in os.environ.items()
        if k not in OURS and not k.startswith(("LONGHAUL_", "MEMORYKING_"))
    }
    return subprocess.run(
        [PY, str(ROOT / "tools/longhaul_benchmark.py"), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**base, **(env or {})},
    )


class StreamTests(unittest.TestCase):
    def test_the_documented_stream_reads_as_the_events_grading_reads(self):
        translated, summary = codex_stream.translate(lines(*DOCUMENTED))
        self.assertEqual([], codex_stream.problems(summary, SAVED, lines(*DOCUMENTED), False))
        scan = grading.analyze(None, translated, ["history/a.md"])
        self.assertEqual(2, scan["memory_reads"])  # the grep of history/ and the recall
        self.assertEqual(24763, scan["input_tokens"])  # cached input is part of it, once
        self.assertEqual(122, scan["output_tokens"])
        self.assertIsNone(scan["cost_usd"])  # not reported, so absent and never zero
        self.assertIsNone(scan["agent_seconds"])
        self.assertEqual({"memoryking__recall": 1}, summary["mcp_tool_calls"])
        self.assertEqual(
            {"Bash": 1, "Edit": 1, "mcp__memoryking__recall": 1}, summary["tool_calls"]
        )
        result = json.loads(translated.splitlines()[-1])
        self.assertEqual(315, result["usage"]["input_tokens"])
        self.assertEqual(24448, result["usage"]["cache_read_input_tokens"])

    def test_the_shell_codex_starts_a_command_with_is_not_a_path_the_agent_named(self):
        self.assertEqual("ls -la", codex_stream.unwrapped("/bin/bash -lc 'ls -la'"))
        self.assertEqual("ls", codex_stream.unwrapped(["/usr/bin/zsh", "-c", "ls"]))
        self.assertEqual("cat a b", codex_stream.unwrapped("cat a b"))
        self.assertEqual("echo 'x", codex_stream.unwrapped("echo 'x"))
        shell = item(
            type="command_execution",
            command="/bin/bash -lc 'cat /srv/other/x'",
            aggregated_output="",
            exit_code=1,
            status="failed",
        )
        for events, count in ((DOCUMENTED, 0), ([shell], 1)):
            translated, _ = codex_stream.translate(lines(*events))
            reach = grok_stream.reach(translated, Path("/w/ws"), Path("/w/home"))
            self.assertEqual(count, reach["count"], reach)

    def test_a_failed_a_refused_and_a_sandboxed_call_are_told_apart(self):
        base = {"type": "command_execution", "command": "x", "aggregated_output": ""}
        _, s = codex_stream.translate(
            lines(
                item(**{**base, "exit_code": 1, "status": "failed"}),
                item(**{**base, "exit_code": None, "status": "declined"}),
                item(
                    **{
                        **base,
                        "aggregated_output": "touch: Read-only file system",
                        "exit_code": 1,
                        "status": "failed",
                    }
                ),
                item(
                    type="mcp_tool_call",
                    server="memoryking",
                    tool="forget",
                    arguments={},
                    result=None,
                    error={"message": "tool call was not approved"},
                    status="failed",
                ),
            )
        )
        self.assertEqual(4, s["failed_calls"])
        self.assertEqual({"Bash": 1, "mcp__memoryking__forget": 1}, s["refused_calls"])
        self.assertEqual(1, s["sandbox_hints"])

    def test_the_usage_limit_and_a_refused_sign_in_are_known_and_a_retry_is_not_one(self):
        def failed(text):
            return codex_stream.translate(
                lines(
                    {"type": "error", "message": text},
                    {"type": "turn.failed", "error": {"message": text}},
                )
            )[1]

        limit = failed("You've hit your usage limit. Try again later.")
        self.assertTrue(limit["usage_limit"] and limit["failed_before_first_model_event"])
        self.assertFalse(limit["sign_in_failed"])
        self.assertTrue(failed("401 Unauthorized")["sign_in_failed"])
        retry = {"type": "error", "message": "stream error 429 Too Many Requests; retrying 1/5"}
        _, s = codex_stream.translate(lines(retry, *DOCUMENTED))
        self.assertFalse(s["usage_limit"] or s["turn_failed"])
        self.assertEqual(1, s["errors"])

    def test_what_the_parser_was_not_written_for_is_a_problem(self):
        def found(stdout, saved=SAVED, timed_out=False):
            return codex_stream.problems(
                codex_stream.translate(stdout)[1], saved, stdout, timed_out
            )

        self.assertIn("no JSON event", found("plain text\n")[0])
        self.assertIn("mystery", found(lines({"type": "mystery"}, *DOCUMENTED))[0])
        self.assertIn("new_thing", found(lines(item(type="new_thing"), *DOCUMENTED))[0])
        self.assertIn("documented fields", found(lines(item(), *DOCUMENTED))[0])
        self.assertIn("no `turn.completed`", found(lines(*DOCUMENTED[:-1]))[0])
        self.assertEqual([], found(lines(*DOCUMENTED[:-1]), timed_out=True))
        no_usage = {"type": "turn.completed", "usage": {}}
        self.assertIn("no input tokens", found(lines(*DOCUMENTED[:-1], no_usage))[0])
        self.assertIn("no session file", found(lines(*DOCUMENTED), {"files": 0, "models": []})[0])
        self.assertIn("names no model", found(lines(*DOCUMENTED), {"files": 1, "models": []})[0])


class SessionFileTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="mk-lhx-"))
        self.addCleanup(shutil.rmtree, self.home, True)

    def tokens(self, total, percent):
        window = {"used_percent": percent, "window_minutes": 300, "resets_at": 1}
        return (
            "event_msg",
            {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": total, "output_tokens": 5}},
                "rate_limits": {"primary": window, "secondary": None, "plan_type": "secret-plan"},
            },
        )

    def test_the_model_the_windows_and_the_hooks_texts_come_from_the_session_file(self):
        start = host_hooks.start_note("codex", "mcp")
        recalled = "## What was decided\n\n1. **[g1]** the delimiter is a pipe\n"
        rollout(
            self.home,
            ("session_meta", {"cli_version": "0.0.0", "id": "x"}),
            (
                "turn_context",
                {"model": "m", "approval_policy": "never", "sandbox_policy": {"type": "ws"}},
            ),
            developer("<permissions>"),
            developer(start + "\nFull hook output saved to: /t/hook_outputs/x/0.txt"),
            developer(recalled),
            self.tokens(10, 4.0),
            self.tokens(30, 6.5),
        )
        saved, texts = codex_stream.session_files(self.home)
        self.assertEqual(["m"], saved["models"])
        self.assertEqual(2, saved["model_responses"])
        self.assertEqual({"input_tokens": 30, "output_tokens": 5}, saved["usage"])
        self.assertEqual(
            {"primary": {"first_percent": 4.0, "last_percent": 6.5, "window_minutes": 300}},
            saved["usage_windows"],
        )
        self.assertEqual(["SessionStart", "UserPromptSubmit"], [e for e, _ in texts])
        self.assertEqual(1, saved["hook_texts_cut"])
        self.assertNotIn("secret-plan", json.dumps(saved))
        self.assertNotIn("pipe", json.dumps(saved))
        translated, _ = codex_stream.translate(lines(*DOCUMENTED), texts)
        scan = grading.analyze(None, translated)
        self.assertEqual(["SessionStart", "UserPromptSubmit"], scan["hook_events"])
        self.assertEqual(len(recalled), scan["hook_chars"]["UserPromptSubmit"])

    def test_a_home_without_sessions_and_a_file_that_is_not_json_are_said(self):
        self.assertEqual(0, codex_stream.session_files(self.home)[0]["files"])
        rollout(self.home)
        next(self.home.rglob("rollout-*")).write_text("not json\n")
        self.assertEqual(1, codex_stream.session_files(self.home)[0]["unreadable_lines"])

    def test_the_sandbox_is_read_from_the_name_or_from_the_permissions(self):
        def turn(**permissions):
            home = Path(tempfile.mkdtemp(dir=self.home))
            rollout(home, ("turn_context", {"model": "m", **permissions}))
            return codex_stream.session_files(home)[0]["sandboxes"]

        self.assertEqual(["read-only"], turn(sandbox_policy={"type": "read-only"}))  # 0.166.0
        asked = fake_codex.permissions(
            "workspace-write", {"sandbox_workspace_write": {"exclude_slash_tmp": True}}
        )
        self.assertEqual(["workspace-write"], turn(permission_profile=asked))  # 0.180.0
        self.assertEqual(
            ["workspace-write, /tmp writable"],
            turn(permission_profile=fake_codex.permissions("workspace-write", {})),
        )
        self.assertEqual(
            ["read-only"], turn(permission_profile=fake_codex.permissions("read-only", {}))
        )
        self.assertEqual(
            ["workspace-write, network on"],
            turn(permission_profile={**asked, "network": "enabled"}),
        )
        self.assertEqual(["disabled"], turn(permission_profile={"type": "disabled"}))

    def test_a_subagent_shows_as_an_item_or_as_a_second_session_file(self):
        saved = {"files": 1}
        self.assertEqual("", codex_stream.subagents({"items": {"tool_call": 3}}, saved))
        for item in ("collab_tool_call", "sub_agent_activity"):
            self.assertEqual(f"2 {item}", codex_stream.subagents({"items": {item: 2}}, saved))
        # 0.166.0 gives no item for the newer agent tools
        self.assertEqual("2 session files", codex_stream.subagents({"items": {}}, {"files": 2}))


class ConfigurationTests(unittest.TestCase):
    def test_a_program_s_message_is_recorded_without_its_directories(self):
        raised = 'File "/srv/k15/w/r-1/ws/app/export.py", line 3\nNotImplementedError\n'
        kept = lb.record_text(raised)
        self.assertEqual('File "export.py", line 3\nNotImplementedError\n', kept)
        self.assertEqual("x and b/c", lb.record_text("~/a/x and b/c"))
        self.assertEqual(lb.RECORD_TEXT_LIMIT, len(lb.record_text("a" * 900 + "end")))
        self.assertTrue(lb.record_text("a" * 900 + "end").endswith("end"))
        self.assertIsNone(lb.record_text(None))
        for text in (raised, "/a//b/c/d", "see ~/x/y/z.py", "/a/" * 200):
            self.assertEqual([], lb.record_leaks({"check": {"probe_error": lb.record_text(text)}}))

    def test_no_memory_tool_needs_an_approval_by_the_rule_codex_states(self):
        """With `approval_policy="never"` a tool that needs one is refused. Codex asks for none
        when a tool says it only reads, or says it neither destroys nor reaches outside."""
        for tool in mcp_common.catalog("lean", False):
            says = tool["annotations"]
            self.assertTrue(
                says.get("readOnlyHint") is True
                or (says.get("destructiveHint") is False and says.get("openWorldHint") is False),
                tool["name"],
            )

    def test_the_sign_in_is_a_link_and_never_a_copy_and_its_place_is_not_recorded(self):
        base = Path(tempfile.mkdtemp(prefix="mk-lhx-"))
        self.addCleanup(shutil.rmtree, base, True)
        login, home = base / "login", base / "home"
        login.mkdir()
        old = {k: os.environ.pop(k, None) for k in (*OURS, "LONGHAUL_CODEX_LOGIN_HOME")}
        self.addCleanup(lambda: os.environ.update({k: v for k, v in old.items() if v}))
        self.addCleanup(os.environ.pop, "LONGHAUL_CODEX_LOGIN_HOME", None)
        os.environ["LONGHAUL_CODEX_LOGIN_HOME"] = str(login)
        with self.assertRaisesRegex(lb.BenchmarkError, "holds no auth.json"):
            lb.codex_env(home)
        (login / "auth.json").write_text("{}")
        env, meta = lb.codex_env(home)
        self.assertEqual({"auth": "login_link"}, meta)
        self.assertTrue((home / ".codex/auth.json").is_symlink())
        self.assertEqual(str(home / "tmp"), env["TMPDIR"])
        self.assertNotIn(str(login), json.dumps(env))

    def test_a_work_directory_below_codex_files_is_refused(self):
        base = Path(tempfile.mkdtemp(prefix="mk-lhx-"))
        self.addCleanup(shutil.rmtree, base, True)
        lb.codex_check_isolated(base / "w/run")
        (base / "AGENTS.md").write_text("x")
        with self.assertRaisesRegex(lb.BenchmarkError, "could be read by Codex"):
            lb.codex_check_isolated(base / "w/run")

    def test_the_protocol_the_runbook_and_the_run_list_agree(self):
        out = cli(
            *["runlist", "--track", "T1", "--sizes", 2000, "--seeds", 94],
            *["--arms", "memoryking,log,off", "--long-sessions", 70],
            *["--shuffle", "t14-20261223", "--seeded-root", "/tmp/mk-t14/seeded"],
            *["--host", "codex"],
        ).stdout
        self.assertEqual(36, len(out.splitlines()))
        running = (LONGHAUL / "RUNNING.md").read_text()
        t14, t15 = running[running.index("## Stage T14") :].split("\n## Stage T15")
        for said in ("--call-cap 40", "--token-cap 40000000", "--window-stop 90"):
            self.assertIn(said, t14)
        self.assertIn(hashlib.sha256(out.encode()).hexdigest(), t14)
        self.assertIn("The owner approved the ceiling.", t14)

        out = cli(
            *["runlist", "--track", "T1", "--sizes", 2000, "--seeds", "101,102,103,104"],
            *["--arms", "memoryking,memoryking_0100,log", "--long-sessions", 70],
            *["--shuffle", "t15-20261227", "--seeded-root", "/tmp/mk-t15/seeded"],
            *["--host", "codex"],
        ).stdout
        self.assertEqual(144, len(out.splitlines()))
        runbook = (LONGHAUL / "CODEX-STAGE.md").read_text()
        for doc in (t15, runbook):
            self.assertIn(hashlib.sha256(out.encode()).hexdigest(), doc)
            for said in ("--call-cap 154", "--call-cap 6", "--token-cap 42000000", "45 million"):
                self.assertIn(said, doc)
        self.assertIn("--window-stop 90", runbook)
        # a draft has places to fill, a declaration has none
        self.assertEqual("DRAFT" in t15, bool(re.findall(r"<(?!prompt>)[a-z][a-z_ ]+>", t15)))
        agent = (LONGHAUL / "agent_codex.sh").read_text()
        settings = agent[agent.index("SETTINGS='") + 10 :].split("'")[0].splitlines()
        self.assertEqual(10, len(settings))
        for setting in settings:
            self.assertIn(f"-c {setting} ", t15.replace("\\\n", ""))

    def test_an_arm_without_a_codex_form_is_refused(self):
        for arm in ("native", "notes"):
            proc = cli(
                *["runlist", "--track", "T1", "--sizes", 20, "--seeds", 1, "--arms", arm],
                *["--shuffle", "x", "--seeded-root", "/tmp/x", "--host", "codex"],
            )
            self.assertEqual(2, proc.returncode)
            self.assertIn("no Codex configuration", proc.stderr)


class Rehearsal(unittest.TestCase):
    """The whole path with the stand-in for `codex` on PATH."""

    arms = ("memoryking", "log")
    env: dict[str, str] = {}

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="mk-lhx-", dir="/tmp"))  # a socket path is short
        for arm in cls.arms:
            proc = cli(
                *["seed", "--track", "T1", "--size", 20, "--group", 0, "--arm", arm],
                *["--seeded", cls.base / "seeded"],
                env=cls.env,
            )
            assert proc.returncode == 0, proc.stderr

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def stand_in(self, *options):
        target = self.base / ("bin" + "".join(options).replace("-", "_"))
        subprocess.run(
            [PY, str(LONGHAUL / "fake_codex.py"), "--install", str(target), *options], check=True
        )
        return {"PATH": f"{target}:{os.environ.get('PATH', '')}"}

    def run_one(self, arm, results, *options, extra=(), env=None, rep=1):
        return cli(
            *["run", "--track", "T1", "--size", 20, "--task", TASK, "--arm", arm, "--rep", rep],
            *["--host", "codex", "--agent", AGENT, "--timeout", 300],
            *["--seeded", self.base / "seeded", "--results", self.base / results],
            *["--work", self.base / "w" / results, *extra],
            env={**self.env, **self.stand_in(*options), **(env or {})},
        )

    def record(self, results):
        (file,) = (self.base / results / "runs").glob("*.json")
        return json.loads(file.read_text())

    def check(self, results, *more):
        proc = cli("codexcheck", "--results", self.base / results, *more)
        return proc.returncode, json.loads(proc.stdout)


class RehearsalTests(Rehearsal):
    def test_the_memoryking_arm_as_setup_installs_it_recalls_and_is_saved(self):
        proc = self.run_one("memoryking", "mk", extra=["--keep"])
        self.assertEqual(0, proc.returncode, proc.stderr)
        record = self.record("mk")
        self.assertTrue(record["passed"])
        self.assertEqual("codex", record["host"])
        self.assertEqual([], record["harness_notes"])
        self.assertTrue(record["evidence"]["all_shown"])
        self.assertEqual({"memoryking__recall": 1}, record["codex"]["mcp_tool_calls"])
        self.assertEqual({}, record["codex"]["hook_failures"])
        self.assertEqual(0, record["codex"]["settle"]["not_stored"])
        runs = record["codex"]["hook_runs"]
        for kind in ("session-start", "prompt", "turn", "session-end"):
            self.assertEqual(1, runs[kind]["runs"], kind)
        self.assertGreaterEqual(record["system_usage"]["observations"], 1)
        self.assertIs(False, record["codex"]["settle"]["semantic_loaded"])
        self.assertEqual(["disabled"], record["codex"]["session_file"]["multi_agent_versions"])
        self.assertEqual(["workspace-write"], record["codex"]["session_file"]["sandboxes"])
        self.assertEqual(lb.package_mark(mk_arm.create())["digest"], package(record)["digest"])
        self.assertEqual(6, package(record)["commands"])  # the memory server and five hooks
        self.assertIn("SessionStart", record["stream"]["hook_chars"])  # Codex shows it the briefing
        self.assertIsNone(record["stream"]["cost_usd"])
        self.assertEqual(48000, record["stream"]["input_tokens"])

        name = lb.codex_run_name(f"T1-20-{TASK}-memoryking-cx-r1")
        self.assertNotIn("memoryking", name)  # the agent sees where it works
        kept = self.base / "w/mk" / name / "home/.codex"
        config = (kept / "config.toml").read_text()
        self.assertTrue(config.startswith(setup_host.CODEX_BEGIN))
        args = tomllib.loads(config)["mcp_servers"]["memoryking"]["args"]
        self.assertEqual(["-m", "memoryking", "mcp"], args[:3])
        hooks = json.loads((kept / "hooks.json").read_text())["hooks"]
        setup = host_hooks._entries(
            "codex", {k: "x" for k in host_hooks.KINDS}, prompts=True, turns=True
        )
        self.assertEqual({e for e, v in setup.items() if v}, set(hooks), "the hook set is setup's")
        raw = self.base / f"mk/raw/T1-20-{TASK}-memoryking-cx-r1"
        self.assertTrue((raw / "codex-rollout-0.jsonl").is_file())

        code, checked = self.check("mk", "--stand-in")
        self.assertEqual((0, []), (code, checked["problems"]))
        self.assertEqual(48600, checked["tokens"])
        code, checked = self.check("mk")  # a rehearsal can never pass for the stage
        self.assertEqual(1, code)
        self.assertEqual(
            ["these are the stand-in's sessions (fake_codex.py), not Codex's"], checked["problems"]
        )
        self.assertEqual((0, []), (lambda c, d: (c, d["problems"]))(*self.check("mk", "--records")))

    def test_the_log_arm_reads_its_files_and_the_floor_fails_and_both_are_reported(self):
        self.assertEqual(0, self.run_one("log", "both").returncode)
        self.assertEqual(0, self.run_one("off", "both", "--mode", "null").returncode)
        code, checked = self.check("both", "--stand-in")
        self.assertEqual((0, []), (code, checked["problems"]))
        self.assertNotIn("passed", json.dumps(checked))  # it is read while a stage runs
        self.assertNotIn("per_run", self.check("both", "--stand-in", "--brief")[1])
        code, checked = self.check("both", "--stand-in", "--passed")
        self.assertEqual(
            {"log": True, "off": False}, {r["arm"]: r["passed"] for r in checked["per_run"]}
        )
        report = cli("report", "--results", self.base / "both", "--include-development")
        self.assertEqual(0, report.returncode, report.stderr)
        self.assertIn("log", report.stdout)

    def test_hooks_that_codex_skips_are_a_harness_fault_not_a_result(self):
        self.assertEqual(0, self.run_one("memoryking", "skipped", "--fault", "no-hooks").returncode)
        note = self.record("skipped")["harness_notes"][0]
        self.assertIn("hooks that did not run: session-start, prompt, turn, session-end", note)
        self.assertEqual(1, self.check("skipped", "--stand-in")[0])

    def test_a_session_that_cannot_count_stops_the_list_and_ends_in_the_ledger(self):
        for fault, said in (
            ("limit", "usage limit is reached"),
            ("sign-in", "sign-in was refused"),
            ("unknown-event", "unknown event types: session.mystery"),
            ("no-session-file", "no session file"),
        ):
            with self.subTest(fault):
                ledger = self.base / f"{fault}.ledger"
                extra = ["--ledger", ledger, "--call-cap", 2]
                proc = self.run_one("log", f"f-{fault}", "--fault", fault, extra=extra)
                self.assertEqual(255, proc.returncode, proc.stderr)  # xargs stops on 255
                self.assertIn(said, proc.stderr)
                events = [json.loads(x) for x in ledger.read_text().splitlines()]
                self.assertEqual(["run_start", "run_end"], [e["ev"] for e in events])
                self.assertEqual({"codex"}, {e["host"] for e in events})
                self.assertEqual(1, self.check(f"f-{fault}", "--stand-in")[0])

    def test_the_window_and_the_token_cap_end_the_list_after_a_run_that_counts(self):
        proc = self.run_one("log", "win", "--percent", "91.5", extra=["--window-stop", 90])
        self.assertEqual(255, proc.returncode)
        self.assertIn("91.5% of the primary usage window", proc.stderr)
        self.assertTrue(self.record("win")["passed"])
        self.assertEqual(
            (0, []), (lambda c, d: (c, d["problems"]))(*self.check("win", "--stand-in"))
        )
        proc = self.run_one("log", "cap", extra=["--token-cap", 48600])
        self.assertEqual(255, proc.returncode)
        self.assertIn("48600 tokens are used", proc.stderr)
        self.assertTrue(self.record("cap")["passed"])
        again = self.run_one("log", "cap", extra=["--token-cap", 48600], rep=2)
        self.assertEqual(255, again.returncode)
        self.record("cap")  # still one run: the second was never started

    def test_a_driver_that_fails_stops_the_list_instead_of_losing_every_run(self):
        work = self.base / ("w" * 90)  # too long for the memory service's socket
        ledger = self.base / "long.ledger"
        extra = ["--work", work, "--ledger", ledger, "--call-cap", 9]
        proc = self.run_one("memoryking", "long", extra=extra)
        self.assertEqual(255, proc.returncode)
        self.assertIn("the driver could not finish this run", proc.stderr)
        again = self.run_one("memoryking", "long", extra=extra)  # lost: named, never run again
        self.assertEqual(2, again.returncode)
        self.assertIn("a lost run", again.stderr)
        self.assertEqual(1, len(ledger.read_text().splitlines()))

    def test_a_store_that_other_code_seeded_is_refused(self):
        other = self.base / "other"
        shutil.copytree(self.base / "seeded", other)
        (report,) = other.glob("memoryking/*/seed-report.json")
        record = json.loads(report.read_text())
        record["package"]["digest"] = "0" * 64
        report.write_text(json.dumps(record))
        proc = self.run_one("memoryking", "other", extra=["--seeded", other])
        self.assertEqual(255, proc.returncode)
        self.assertIn("was seeded by other code than the arm runs", proc.stderr)

    def test_a_session_has_a_python_in_every_arm(self):
        for arm in ("memoryking", "log"):
            proc = self.run_one(arm, f"py-{arm}", extra=["--keep"])
            self.assertEqual(0, proc.returncode, proc.stderr)
            name = lb.codex_run_name(f"T1-20-{TASK}-{arm}-cx-r1")
            home = self.base / "w" / f"py-{arm}" / name / "home"
            shell = {"HOME": str(home), "PATH": "/usr/bin:/bin"}  # as a login shell may reset it
            say = "command -v python && python -c 'import sys; print(sys.version_info[0])'"
            done = subprocess.run(["sh", "-lc", say], env=shell, capture_output=True, text=True)
            self.assertEqual([str(home / ".local/bin/python"), "3"], done.stdout.split())

    def test_a_subagent_is_a_harness_fault_by_itself(self):
        self.assertEqual(0, self.run_one("log", "agent", "--fault", "subagent").returncode)
        self.assertIn("used a subagent (1 sub_agent", self.record("agent")["harness_notes"][0])
        code, checked = self.check("agent", "--stand-in")
        self.assertEqual((1, 1), (code, len(checked["problems"])), checked["problems"])
        self.assertEqual(0, self.run_one("log", "offered", "--fault", "agents-on").returncode)
        self.assertEqual([], self.record("offered")["harness_notes"])
        self.assertIn(
            "subagent tools are on", self.check("offered", "--stand-in")[1]["problems"][0]
        )

    def test_the_estimate_is_of_every_arm_and_window(self):
        def session(arm, tokens, at, first, last):
            window = {"window_minutes": 10080, "first_percent": first, "last_percent": last}
            return {
                "arm": arm,
                "finished_at": at,
                "stream": {"input_tokens": tokens, "output_tokens": 0},
                "codex": {"session_file": {"usage": None, "usage_windows": {"primary": window}}},
            }

        rows = [session("b", 300, "3", 12, 12), session("a", 100, "1", 11, 11)]
        rows += [session("a", 200, "2", 11, 12), session("b", None, "4", 12, 12)]
        rows[-1]["codex"]["session_file"]["usage"] = {"input_tokens": 90, "output_tokens": 10}
        got = lb.codex_estimate(rows, 48)
        self.assertEqual({"a": 150, "b": 200}, got["tokens_per_session"])
        self.assertEqual(
            (96, 48 * 350, 0), tuple(got[k] for k in ("sessions", "tokens", "runs_without_tokens"))
        )
        self.assertEqual(
            [
                {
                    "window_minutes": 10080,
                    "first_percent": 11,
                    "last_percent": 12,
                    "expected_percent": 24.0,
                }
            ],
            got["windows"],
        )

    def test_a_failed_run_leaves_a_record_that_may_leave_the_machine(self):
        self.assertEqual(0, self.run_one("off", "failed", "--mode", "null").returncode)
        self.assertIn("NotImplementedError", self.record("failed")["check"]["probe_error"])
        self.assertEqual(0, self.check("failed", "--records")[0])

    def test_a_command_outside_the_run_and_a_refused_call_are_listed(self):
        for fault, said in (
            ("outside", "reach audit: 1"),
            ("declined", "tool calls refused: Bash"),
        ):
            with self.subTest(fault):
                self.assertEqual(0, self.run_one("log", fault, "--fault", fault).returncode)
                code, checked = self.check(fault, "--stand-in")
                self.assertEqual((1, 1), (code, len(checked["problems"])), checked["problems"])
                self.assertIn(said, checked["problems"][0])

    def test_the_host_check_needs_no_model_and_finds_what_is_missing(self):
        work = self.base / "hw"
        work.mkdir()
        proc = cli("codexhost", "--work", work, env=self.stand_in())
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        seen = json.loads(proc.stdout)
        self.assertIn("recall", seen["memory_tools"])
        self.assertEqual(6, len(seen["hook_replay"]))
        self.assertEqual([], list(work.iterdir()))  # its throwaway store is gone
        proc = cli("codexhost", "--work", work, env=self.stand_in("--fault", "sign-in"))
        self.assertEqual(1, proc.returncode)
        self.assertEqual(["sign-in: exit 1 "], json.loads(proc.stdout)["problems"])
        proc = cli("codexhost", "--work", work, env=self.stand_in("--fault", "no-python"))
        self.assertEqual(["python: exit 127 "], json.loads(proc.stdout)["problems"])


class Released0100Tests(Rehearsal):
    """The arm of the released package beside this checkout's, when it is installed."""

    arms = ("memoryking", "memoryking_0100")

    @classmethod
    def setUpClass(cls):
        venv = memoryking_020.venv_dir("memoryking-0.10.0", "LONGHAUL_MEMORYKING_0100")
        if not (venv / "bin/python").is_file():
            raise unittest.SkipTest("no released MemoryKing 0.10.0 environment")
        cls.venv, cls.env = venv, {"LONGHAUL_MEMORYKING_0100": str(venv)}
        super().setUpClass()

    def test_every_command_of_the_arm_runs_the_release_and_the_arms_differ(self):
        for arm in self.arms:
            proc = self.run_one(arm, "pair", extra=["--keep"])
            self.assertEqual(0, proc.returncode, proc.stderr)
        records = {
            r["arm"]: r
            for r in (json.loads(f.read_text()) for f in (self.base / "pair/runs").glob("*.json"))
        }
        released = records["memoryking_0100"]
        self.assertEqual(memoryking_0100.DIGEST, package(released)["digest"])
        self.assertNotEqual(package(released)["digest"], package(records["memoryking"])["digest"])
        self.assertEqual([], released["harness_notes"])
        self.assertTrue(released["passed"])
        self.assertIs(False, released["codex"]["settle"]["semantic_loaded"])
        self.assertGreaterEqual(released["system_usage"]["observations"], 1)
        for kind in ("session-start", "prompt", "turn", "session-end"):
            self.assertEqual(1, released["codex"]["hook_runs"][kind]["runs"], kind)
        name = lb.codex_run_name(f"T1-20-{TASK}-memoryking_0100-cx-r1")
        kept = self.base / "w/pair" / name / "home/.codex"
        files = {f"~/.codex/{n}": (kept / n).read_text() for n in ("config.toml", "hooks.json")}
        commands = _package.codex_commands(files)
        self.assertEqual({str(self.venv / "bin/python")}, {words[0] for _, words in commands})
        self.assertEqual(
            (0, []), (lambda c, d: (c, d["problems"]))(*self.check("pair", "--stand-in"))
        )
        proc = cli(
            *["codexcompare", "--results", self.base / "pair", "--include-development"],
            *["--arms", "memoryking,memoryking_0100"],
        )
        self.assertIn("| `memoryking_0100` | 1 | 1 |", proc.stdout, proc.stderr)

    def test_the_host_check_covers_the_released_arm(self):
        work = self.base / "hw"
        work.mkdir()
        env = {**self.env, **self.stand_in()}
        proc = cli("codexhost", "--work", work, "--arm", "memoryking_0100", env=env)
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertEqual(memoryking_0100.DIGEST, json.loads(proc.stdout)["package"]["digest"])

    def test_the_lock_holds_the_wheel_of_pypi(self):
        lock = (LONGHAUL / "tools/locks/memoryking-0.10.0.lock").read_text()
        self.assertIn("83e1155a813bb63794bd26f294d619f7d8b59668e5861fcf93f7554a4725d37a", lock)


class PackageTests(unittest.TestCase):
    """Two arms can report one version: what tells them apart is the code."""

    def files(self, python):
        hook = {"type": "command", "command": f"{python} -m memoryking.hook_cli start"}
        config = f'[mcp_servers.memoryking]\ncommand = "{python}"\nargs = ["-m", "memoryking"]\n'
        hooks = {"hooks": {"SessionStart": [{"hooks": [hook]}]}}
        return {"~/.codex/config.toml": config, "~/.codex/hooks.json": json.dumps(hooks)}

    def test_a_command_that_runs_another_copy_is_refused(self):
        env, here = dict(os.environ), _package.here()
        seen = _package.check_codex(self.files(PY), here, env, Path("/"))
        self.assertEqual((here["digest"], 2), (seen["digest"], seen["commands"]))
        self.assertNotIn("file", seen)  # a record holds no path
        for key in ("file", "digest"):
            with self.assertRaisesRegex(_package.WrongPackage, "not the arm's copy"):
                _package.check_codex(self.files(PY), {**here, key: "other"}, env, Path("/"))
        with self.assertRaisesRegex(_package.WrongPackage, "imports no memoryking"):
            _package.check_codex(self.files("/bin/false"), here, env, Path("/"))
        only = {k: v for k, v in self.files(PY).items() if k.endswith("toml")}
        with self.assertRaisesRegex(_package.WrongPackage, "hold"):
            _package.check_codex(only, here, env, Path("/"))

    def test_the_digest_follows_names_and_contents_and_not_what_python_compiles(self):
        base = Path(tempfile.mkdtemp(prefix="mk-lhx-"))
        self.addCleanup(shutil.rmtree, base, True)
        (base / "a.py").write_text("x = 1\n")
        first = _package.digest(base)
        (base / "__pycache__").mkdir()
        (base / "__pycache__/a.pyc").write_text("compiled")
        self.assertEqual(first, _package.digest(base))
        (base / "a.py").rename(base / "b.py")
        self.assertNotEqual(first, _package.digest(base))


class CommandLineTests(unittest.TestCase):
    def test_the_command_line_is_the_declared_one(self):
        base = Path(tempfile.mkdtemp(prefix="mk-lhx-"))
        self.addCleanup(shutil.rmtree, base, True)
        fake = base / "bin/codex"
        fake.parent.mkdir()
        fake.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n')
        fake.chmod(0o755)
        (base / "prompt.md").write_text("Do it.\n")
        env = {
            "PATH": f"{fake.parent}:/usr/bin:/bin",
            "LONGHAUL_MODEL": "a-model",
            "LONGHAUL_CODEX_EFFORT": "medium",
        }
        done = subprocess.run(
            [LONGHAUL / "agent_codex.sh", base, base / "prompt.md"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        settings = [
            'model_reasoning_effort="medium"',
            'approval_policy="never"',
            "sandbox_workspace_write.exclude_slash_tmp=true",
            'web_search="disabled"',
            "features.memories=false",
            "agents.enabled=false",
            "features.multi_agent_v2=false",
            "features.multi_agent=false",
            "features.apps=false",
            "check_for_update_on_startup=false",
            'cli_auth_credentials_store="file"',
        ]
        self.assertEqual(
            [
                *["exec", "--json", "--skip-git-repo-check", "--dangerously-bypass-hook-trust"],
                *["--sandbox", "workspace-write", "--model", "a-model"],
                *[word for s in settings for word in ("-c", s)],
                "Do it.",
            ],
            done.stdout.splitlines(),
        )
        self.assertNotIn("--ephemeral", done.stdout)
        self.assertNotIn("--ignore-user-config", done.stdout)


if __name__ == "__main__":
    unittest.main()
