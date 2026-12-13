"""Grok Build as the agent host of the long-history benchmark (roadmap item P12-4), offline.

No model and no `grok`: the stream parser is tested on the shapes Grok Build's headless guide
documents and the live checks recorded; the agent command `agent_grok.sh` and Claude Code's
`agent.sh` run against fake `grok` and `claude` programs that record their command line; and the
whole path (seed, `run --host grok-build`, the hidden check, `report`) runs with the stub agent
printing Grok-shaped output and playing the session's hooks into the run's copy of the store.
"""

import hashlib
import json
import math
import os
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
from longhaul import grading, grok_stream  # noqa: E402
from longhaul.systems import memoryking as mk_arm  # noqa: E402

from memoryking import host_hooks, lean, setup_host  # noqa: E402

if sys.platform == "win32":
    raise unittest.SkipTest("the benchmark harness runs on Linux and macOS")

PY = sys.executable
TASK = "t1-export-delimiter"
STUB_GROK = (
    f"{PY} {ROOT / 'benchmarks/longhaul/stub_grok.py'} {{workdir}} {{prompt_file}} "
    "--grok-home {grok_home}"
)
CLAUDE_AGENT = (
    f"{ROOT / 'benchmarks/longhaul/agent.sh'} {{workdir}} {{prompt_file}} {{mcp_config}} "
    "{settings} {allowed_tools}"
)
GROK_AGENT = (
    f"{ROOT / 'benchmarks/longhaul/agent_grok.sh'} {{workdir}} {{prompt_file}} {{grok_allow}}"
)


def cli(*args, env=None, timeout=600):
    base = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    for name in (
        "LONGHAUL_MODEL",
        "LONGHAUL_MAX_BUDGET",
        "XAI_API_KEY",
        "LONGHAUL_GROK_PERMISSIONS",
    ):
        base.pop(name, None)
    # A real `grok` on this machine's PATH is never the program under test: the stub records
    # no version, and a test that wants a `grok` passes a PATH with its own fake one.
    base["PATH"] = os.pathsep.join(
        d
        for d in base.get("PATH", "").split(os.pathsep)
        if d and not os.access(os.path.join(d, "grok"), os.X_OK)
    )
    return subprocess.run(
        [PY, str(ROOT / "tools/longhaul_benchmark.py"), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**base, **(env or {})},
    )


def lines(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


# The streaming-json lines of Grok Build's headless guide (user guide, Headless mode), with the
# fields its event table names; values made up.
DOCUMENTED = [
    {"type": "thought", "data": "Analyzing the directory structure..."},
    {
        "type": "tool_call",
        "toolCallId": "call_1",
        "title": "Read",
        "kind": "read",
        "status": "in_progress",
        "toolName": "read_file",
        "rawInput": {"path": "history/a.md"},
        "content": [],
        "locations": [],
    },
    {
        "type": "tool_call_update",
        "toolCallId": "call_1",
        "status": "completed",
        "content": [],
        "rawOutput": {"output": "Decision: the column delimiter is a semicolon."},
        "locations": [],
    },
    {"type": "text", "data": "Here's a "},
    {"type": "text", "data": "summary"},
    {
        "type": "usage",
        "messageId": "resp_1",
        "stopReason": "end_turn",
        "usage": {"input_tokens": 812, "output_tokens": 45},
    },
    {
        "type": "end",
        "stopReason": "end_turn",
        "sessionId": "abc123",
        "requestId": "xyz789",
        "num_turns": 7,
        "usage": {
            "input_tokens": 7210,
            "cache_read_input_tokens": 41000,
            "cache_creation_input_tokens": 0,
            "output_tokens": 1893,
            "reasoning_tokens": 412,
            "total_tokens": 50103,
        },
        "modelUsage": {
            "grok-4.6": {
                "inputTokens": 7210,
                "outputTokens": 1893,
                "cacheReadInputTokens": 41000,
                "modelCalls": 7,
                "costUSD": 0.01268905,
            }
        },
        "total_cost_usd": 0.01268905,
        "total_cost_usd_ticks": 126890500,
    },
]

# A memory tool reached through `use_tool`, as live sessions of grok 1.0.106 recorded it.
USE_TOOL = [
    {
        "type": "tool_call",
        "toolCallId": "s1",
        "toolName": "search_tool",
        "title": "search_tool",
        "kind": "other",
        "status": "completed",
        "rawInput": {"query": "memoryking recall", "limit": 5},
        "content": [{"type": "content", "content": {"type": "text", "text": "memoryking__recall"}}],
    },
    {
        "type": "tool_call",
        "toolCallId": "u1",
        "toolName": "use_tool",
        "title": "use_tool",
        "kind": "other",
        "status": "pending",
        "rawInput": {"tool_name": "memoryking__recall", "tool_input": {"query": "orders export"}},
    },
    {
        "type": "tool_call_update",
        "toolCallId": "u1",
        "status": "completed",
        "content": [
            {"type": "content", "content": {"type": "text", "text": "## Recalled\n- semicolon"}}
        ],
    },
    {"type": "end", "stopReason": "end_turn", "sessionId": "s", "num_turns": 2},
]


class StreamTests(unittest.TestCase):
    def test_the_documented_stream_reads_as_the_events_grading_reads(self):
        translated, summary = grok_stream.translate(lines(*DOCUMENTED))
        events = grading.read_events(translated)
        self.assertEqual(["assistant", "user", "assistant", "result"], [e["type"] for e in events])
        self.assertEqual("Read", events[0]["message"]["content"][0]["name"])
        self.assertEqual(
            "Decision: the column delimiter is a semicolon.",
            events[1]["message"]["content"][0]["content"],
        )
        self.assertEqual("Here's a summary", events[2]["message"]["content"][0]["text"])
        scan = grading.analyze(None, translated, ["history/x.md"])
        self.assertEqual(7210 + 41000, scan["input_tokens"])
        self.assertEqual(1893, scan["output_tokens"])
        self.assertEqual(0.01268905, scan["cost_usd"])
        self.assertIsNone(scan["agent_seconds"])  # Grok Build reports no duration: absent
        self.assertEqual(1, scan["memory_reads"])  # a file of history/ read is a memory read
        self.assertIn("semicolon", grading.shown_text(translated))
        self.assertEqual(7, summary["turns"])
        self.assertEqual(["grok-4.6"], summary["models"])
        self.assertEqual(7, summary["model_calls"])
        self.assertEqual(412, summary["reasoning_tokens"])
        self.assertEqual({"read_file": 1}, summary["tool_calls"])
        self.assertEqual([], grok_stream.problems(summary, lines(*DOCUMENTED), False))

    def test_a_cost_grok_build_does_not_report_is_absent_not_zero(self):
        end = dict(DOCUMENTED[-1], cost_is_partial=True)
        end.pop("total_cost_usd")
        translated, summary = grok_stream.translate(lines(end))
        scan = grading.analyze(None, translated)
        self.assertIsNone(scan["cost_usd"])
        self.assertTrue(summary["cost_is_partial"])
        translated, _ = grok_stream.translate(lines({"type": "end", "stopReason": "end_turn"}))
        scan = grading.analyze(None, translated)
        self.assertIsNone(scan["input_tokens"])
        self.assertIsNone(scan["output_tokens"])
        self.assertTrue(scan["has_result"])

    def test_a_memory_tool_through_use_tool_is_a_memory_read_named_as_grok_build_names_it(self):
        translated, summary = grok_stream.translate(lines(*USE_TOOL))
        scan = grading.analyze(None, translated)
        self.assertEqual(1, scan["memory_reads"])
        self.assertEqual(1, scan["memory_content_reads"])
        self.assertEqual(len("## Recalled\n- semicolon"), scan["memory_chars"])
        self.assertEqual({"memoryking__recall": 1}, summary["mcp_tool_calls"])
        self.assertEqual(1, summary["search_tool_calls"])
        self.assertEqual(1, summary["use_tool_calls"])
        use = grading.read_events(translated)[2]["message"]["content"][0]
        self.assertEqual("mcp__memoryking__recall", use["name"])
        self.assertEqual({"query": "orders export"}, use["input"])
        self.assertIsNone(summary["models"])  # not reported: absent

    def test_a_refused_call_is_counted_and_its_text_is_not_memory(self):
        events = [
            USE_TOOL[1],
            {
                "type": "tool_call_update",
                "toolCallId": "u1",
                "status": "failed",
                "content": [
                    {"type": "content", "content": {"type": "text", "text": "Permission denied"}}
                ],
            },
            USE_TOOL[-1],
        ]
        translated, summary = grok_stream.translate(lines(*events))
        self.assertEqual((1, 1), (summary["failed_calls"], summary["denied_calls"]))
        scan = grading.analyze(None, translated)
        self.assertEqual(0, scan["memory_chars"])
        self.assertEqual(len("Permission denied"), scan["memory_error_chars"])

    def test_a_call_no_rule_allows_is_refused_and_the_session_it_ended_is_marked(self):
        """The shapes the rehearsal recorded (grok 1.0.106): the refused call's last update says
        `User cancelled the execution`, and `end` is `cancelled` with a request id and complete
        usage."""
        end = dict(DOCUMENTED[-1], stopReason="cancelled")
        refused_mcp = [
            {
                "type": "tool_call",
                "toolCallId": "f1",
                "toolName": "use_tool",
                "title": "use_tool",
                "kind": "other",
                "status": "pending",
                "rawInput": {"tool_name": "memoryking__feedback", "tool_input": {}},
            },
            {"type": "tool_call_update", "toolCallId": "f1", "status": "in_progress"},
            {
                "type": "tool_call_update",
                "toolCallId": "f1",
                "status": "cancelled",
                "content": [
                    {
                        "type": "content",
                        "content": {"type": "text", "text": "User cancelled the execution"},
                    }
                ],
            },
            end,
        ]
        translated, summary = grok_stream.translate(lines(*refused_mcp))
        self.assertEqual(1, summary["denied_calls"])
        self.assertEqual({"memoryking__feedback": 1}, summary["denied_tools"])
        self.assertTrue(summary["ended_by_refusal"])
        self.assertFalse(summary["interrupted"])
        self.assertEqual([], grok_stream.problems(summary, lines(*refused_mcp), False))
        result = grading.read_events(translated)[1]["message"]["content"][0]
        self.assertTrue(result["is_error"])  # a cancelled call is a failed one
        shell = {
            "type": "tool_call",
            "toolCallId": "b1",
            "toolName": "run_terminal_cmd",
            "kind": "execute",
            "status": "in_progress",
            "rawInput": {"command": "find . -type f -o -type d | head -100"},
        }
        failed = {
            "type": "tool_call_update",
            "toolCallId": "b1",
            "status": "failed",
            "rawOutput": "User cancelled the execution",
        }
        _, summary = grok_stream.translate(lines(shell, failed, end))
        self.assertEqual({"run_terminal_cmd": 1}, summary["denied_tools"])
        self.assertTrue(summary["ended_by_refusal"])
        # a call that failed for another reason is not refused, and `end_turn` ends nothing early
        other = dict(failed, rawOutput="exit status 1")
        _, summary = grok_stream.translate(lines(shell, other, DOCUMENTED[-1]))
        self.assertEqual((1, 0), (summary["failed_calls"], summary["denied_calls"]))
        self.assertFalse(summary["ended_by_refusal"] or summary["interrupted"])

    def test_a_cancel_by_signal_is_an_interruption_not_a_refusal(self):
        for end in (
            dict(DOCUMENTED[-1], stopReason="cancelled", requestId=""),
            {"type": "end", "stopReason": "cancelled", "sessionId": "s"},
            dict(DOCUMENTED[-1], stopReason="cancelled", usage_is_incomplete=True),
        ):
            _, summary = grok_stream.translate(lines(end))
            self.assertEqual((False, True), (summary["ended_by_refusal"], summary["interrupted"]))

    def test_permission_lines_on_the_standard_error_are_counted(self):
        stderr = (
            "permission required: run_terminal_cmd `ls -la && git status` was not run, as a "
            "headless run cannot ask for approval\nsome other line\n"
            "Permission required: memoryking__feedback was not run, as a headless run cannot "
            "ask for approval\n"
        )
        self.assertEqual(2, grok_stream.permission_lines(stderr))
        self.assertEqual(0, grok_stream.permission_lines("permission required: x\n"))

    def test_an_error_before_the_model_is_a_result_with_an_error(self):
        stream = lines({"type": "error", "message": "Couldn't start session: unauthorized"})
        translated, summary = grok_stream.translate(stream)
        scan = grading.analyze(None, translated)
        self.assertTrue(scan["is_error"])
        self.assertTrue(summary["error_before_first_model_event"])
        self.assertEqual([], grok_stream.problems(summary, stream, False))

    def test_what_the_parser_was_not_written_for_is_a_problem_and_unknown_types_are_not(self):
        def found(*text):
            stream = "".join(text)
            return grok_stream.problems(grok_stream.translate(stream)[1], stream, False)

        self.assertEqual([], found(lines({"type": "auto_compact_start"}, {"type": "end"})))
        stream = lines({"type": "hook_progress"}, {"type": "end"})
        self.assertEqual(["hook_progress"], grok_stream.translate(stream)[1]["unknown_types"])
        self.assertEqual([], found(stream))
        self.assertIn("no JSON event", found("plain text answer\n")[0])
        self.assertTrue(any("not JSON" in p for p in found("note\n", lines({"type": "end"}))))
        self.assertTrue(any("another output format" in p for p in found(lines({"type": "result"}))))
        self.assertTrue(any("neither an `end`" in p for p in found(lines({"type": "text"}))))
        self.assertTrue(
            any(
                "never started" in p
                for p in found(
                    lines({"type": "tool_call_update", "toolCallId": "x"}, {"type": "end"})
                )
            )
        )
        no_name = {"type": "tool_call", "toolCallId": "y", "toolName": "use_tool", "rawInput": {}}
        self.assertTrue(any("tool_name" in p for p in found(lines(no_name, {"type": "end"}))))
        unnamed = {"type": "tool_call", "toolCallId": "z", "rawInput": {}}
        self.assertTrue(
            any("without `toolName`" in p for p in found(lines(unnamed, {"type": "end"})))
        )
        # a session cut by the time limit has no end; that is a result, not a parser fault
        stream = lines({"type": "text", "data": "x"})
        self.assertEqual([], grok_stream.problems(grok_stream.translate(stream)[1], stream, True))

    def test_hook_runs_are_read_from_the_transcript_in_both_recorded_shapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "sessions", "%2Fw", "s1", "updates.jsonl")
            path.parent.mkdir(parents=True)
            runs = [{"name": "memoryking", "status": {"status": "success", "elapsed_ms": 40}}]
            nested = {
                "sessionUpdate": "hook_execution",
                "event_name": "session_start",
                "runs": runs,
            }
            flat = {
                "sessionId": "s1",
                "sessionUpdate": "hook_execution",
                "event_name": "stop",
                "runs": runs,
            }
            path.write_text(
                lines(
                    {
                        "method": "_x.ai/session/update",
                        "params": {"sessionId": "s1", "update": nested},
                    },
                    {"method": "_x.ai/session/update", "params": flat},
                    {"method": "session/update", "params": {"update": {"sessionUpdate": "x"}}},
                )
            )
            found = grok_stream.transcript_hooks(Path(tmp))
        self.assertEqual(["SessionStart", "Stop"], found["hook_events"])
        self.assertEqual({"memoryking:success": 1}, found["hook_runs"]["session_start"])
        self.assertEqual(1, found["transcripts"])


def shell_calls(*commands, tool="run_terminal_cmd", key="command"):
    """A translated stream of tool calls, one for each input."""
    events = []
    for n, command in enumerate(commands):
        value = command if isinstance(command, dict) else {key: command}
        events.append(
            {
                "type": "tool_call",
                "toolCallId": f"c{n}",
                "toolName": tool,
                "status": "completed",
                "rawInput": value,
            }
        )
    return grok_stream.translate(lines(*events, {"type": "end"}))[0]


class ReachTests(unittest.TestCase):
    """The reach audit: tool inputs that name a path outside the run's working directory and
    home."""

    WORK = Path("/srv/k13/w/200-s2-t1-x-log-gb-r1/ws/app")
    HOME = Path("/srv/k13/w/200-s2-t1-x-log-gb-r1/home")

    def reach(self, *commands, **kw):
        return grok_stream.reach(shell_calls(*commands, **kw), self.WORK, self.HOME)

    def test_paths_outside_the_run_are_flagged(self):
        for command in (
            "cat /srv/k13/w/other-run/history/x",
            "grep -r x ..",
            "find / -name '*.jsonl'",
            "ls ../../../",
            "cat /tmp/mk-t13/seeded/s2/log/0/history/a.md",
            "sort --output=/etc/x history/a.md",
            "ls ~other/",
            "cat history/a.md; cat /srv/k13/w/200-s2-t1-x-log-gb-r1/bench/task.json",
            "cd src && cat ../README.md",  # a `cd` is not followed: the audit explains it
        ):
            self.assertEqual(1, self.reach(command)["count"], command)
        self.assertEqual(1, self.reach({"path": "/srv/k13/w"}, tool="read_file")["count"])
        self.assertEqual(1, self.reach({"file_path": "../../x"}, tool="read_file")["count"])
        mcp = {"tool_name": "memoryking__save_progress", "tool_input": {"files": ["/etc/hosts"]}}
        self.assertEqual(1, self.reach(mcp, tool="use_tool")["count"])

    def test_paths_inside_the_run_and_interpreters_are_not_flagged(self):
        for command in (
            "grep -rn x history/",
            "python -m unittest",
            "python3 -m unittest discover -s tests 2>/dev/null",
            "/usr/bin/python3 -m unittest",
            "/opt/venv/bin/python3.12 app/main.py",
            "ls -la ~ && cat ~/.grok/config.toml",
            f"cat {self.WORK}/history/a.md",
            f"ls {self.HOME}/.grok",
            "grep -rn 'a/b' . | head -5",
            "sed -n '1,20p' app/export.py",
        ):
            self.assertEqual(0, self.reach(command)["count"], command)
        # the text of a query, a pattern or a file's content is not read as a path
        recall = {"tool_name": "memoryking__recall", "tool_input": {"query": "/api/v1 /etc"}}
        self.assertEqual(0, self.reach(recall, tool="use_tool")["count"])
        self.assertEqual(
            0, self.reach({"pattern": "/srv", "path": "history"}, tool="grep")["count"]
        )
        write = {"file_path": "app/x.py", "content": "#!/usr/bin/env python\nopen('/etc/x')\n"}
        self.assertEqual(0, self.reach(write, tool="write_file")["count"])

    def test_the_count_is_kept_and_the_first_samples_are_cut(self):
        long = "cat /srv/k13/w/other/" + "x" * 300
        found = self.reach(*[long] * 7, "grep -r x ..")
        self.assertEqual(8, found["count"])
        self.assertEqual(grok_stream.REACH_SAMPLES, len(found["samples"]))
        self.assertEqual(long[: grok_stream.REACH_TEXT], found["samples"][0])


class ConfigurationTests(unittest.TestCase):
    def test_permission_rules_are_the_claude_code_arms_commands_and_the_arms_tools(self):
        rules = lb.grok_rules(["mcp__memoryking__recall", "mcp__memoryking__grep"])
        self.assertEqual(list(lb.GROK_SHELL_RULES + lb.GROK_FILE_RULES), rules[:-2])
        self.assertEqual(["MCPTool(memoryking__recall)", "MCPTool(memoryking__grep)"], rules[-2:])
        with self.assertRaises(lb.BenchmarkError):
            lb.grok_rules(["Read(//x/**)"])
        shell = (ROOT / "benchmarks/longhaul/agent.sh").read_text()
        for command in ("python", "python3", "grep", "ls", "cat"):
            self.assertIn(f"Bash({command}:*)", shell)
            self.assertTrue(any(r.startswith(f"Bash({command}") for r in lb.GROK_SHELL_RULES))

    def test_the_memoryking_arm_is_allowed_every_tool_its_bridge_lists(self):
        bridge = [PY, "-m", "memoryking", "mcp", "--project", "p", "--profile", "lean"]
        listed = mk_arm.bridge_tools(bridge)
        self.assertEqual([t["name"] for t in lean.tools()], listed)
        self.assertIn("feedback", listed)
        self.assertNotIn("confirm", listed)  # only with chat review, which setup does not turn on
        self.assertIn("confirm", mk_arm.bridge_tools([*bridge, "--allow-chat-review"]))
        rules = lb.grok_rules([f"mcp__memoryking__{t}" for t in listed])
        self.assertEqual(
            {f"MCPTool(memoryking__{t})" for t in listed},
            {r for r in rules if r.startswith("MCPTool(")},
        )

    def test_a_record_with_a_path_or_a_long_text_may_not_leave_the_machine(self):
        record = {
            "_file": "/kept/out.json",
            "task": "t1-export-delimiter",
            "check": {"probe_error": "Traceback: /k13/w/run/ws/app/x.py", "slots": []},
            "notes": ["a" * (lb.RECORD_TEXT_LIMIT + 1), "a/b is a value, not a path"],
            "home": "~/.grok/x",
        }
        self.assertEqual(["check.probe_error", "notes[0]", "home"], lb.record_leaks(record))
        # the reach audit's samples are paths by design and stay on the machine
        kept = {"grok": {"reach": {"count": 1, "samples": ["cat /srv/k13/w/x/history/a"]}}}
        self.assertEqual([], lb.record_leaks(kept))

    def test_files_grok_build_reads_above_the_working_directory_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "AGENTS.md").write_text("instructions")
            with self.assertRaises(lb.BenchmarkError):
                lb.grok_check_isolated(Path(tmp) / "a" / "b")

    def test_the_login_is_linked_never_copied_and_an_api_key_is_passed_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            login = Path(tmp, "login")
            login.mkdir()
            (login / "auth.json").write_text("{}")
            home = Path(tmp, "home")
            saved = {k: os.environ.pop(k) for k in ("XAI_API_KEY",) if k in os.environ}
            try:
                os.environ["LONGHAUL_GROK_LOGIN_HOME"] = str(login)
                env, how = lb.grok_env(home)
                self.assertEqual("login_link", how)
                self.assertTrue((home / ".grok/auth.json").is_symlink())
                self.assertEqual(str(home / ".grok"), env["GROK_HOME"])
                self.assertNotIn("LONGHAUL_GROK_LOGIN_HOME", env)
                os.environ["XAI_API_KEY"] = "xai-test"
                env, how = lb.grok_env(Path(tmp, "home2"))
                self.assertEqual(("api_key", "xai-test"), (how, env["XAI_API_KEY"]))
                os.environ["LONGHAUL_GROK_LOGIN_HOME"] = str(Path(tmp, "nowhere"))
                del os.environ["XAI_API_KEY"]
                with self.assertRaises(lb.BenchmarkError):
                    lb.grok_env(Path(tmp, "home3"))
            finally:
                os.environ.pop("LONGHAUL_GROK_LOGIN_HOME", None)
                os.environ.pop("XAI_API_KEY", None)
                os.environ.update(saved)


def fake_program(path: Path, out: Path, stdout: str, hidden: str = "") -> None:
    """A stand-in for `claude` or `grok` that records its command line and environment and prints
    `stdout`; asked for its version, it answers as grok 1.0.106 did. `grok FLAG --help` exits 0
    for a flag in `stdout` or in `hidden` (accepted, not in the help text) and 2 for any other,
    as grok 1.0.106 does."""
    path.parent.mkdir(parents=True, exist_ok=True)
    known = (stdout + " " + hidden).split()
    path.write_text(
        f"#!{PY}\nimport json, os, sys\n"
        "if sys.argv[1:] == ['--version']:\n    print('grok 1.0.106'); sys.exit(0)\n"
        "if len(sys.argv) == 3 and sys.argv[2] == '--help':\n"
        f"    sys.exit(0 if sys.argv[1] in {known!r} else 2)\n"
        f"open({str(out)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], "
        "'env': {k: v for k, v in os.environ.items() if not k.startswith('XAI')}}))\n"
        f"sys.stdout.write({stdout!r})\n"
    )
    path.chmod(0o755)


class CommandLineTests(unittest.TestCase):
    """The exact command lines, through the driver, with fake host programs."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="mk-lhgc-", dir="/tmp"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def run_driver(self, host, agent, program, stdout, extra_env=None, work=None):
        # The agent command refuses a shared temporary directory such as /tmp, where Grok Build
        # loads no hooks; the fake grok has none to load.
        extra_env = {"LONGHAUL_GROK_SHARED_TMP": "allow", **(extra_env or {})}
        bin_dir = self.base / f"bin-{host}"
        out = self.base / f"{host}.json"
        fake_program(bin_dir / program, out, stdout)
        proc = cli(
            *["run", "--track", "T1", "--size", 20, "--task", TASK, "--arm", "off"],
            *["--rep", 1, "--host", host, "--agent", agent, "--keep"],
            *["--seeded", self.base / "seeded", "--results", self.base / f"res-{host}"],
            *["--work", work or self.base / f"work-{host}"],
            env={"PATH": f"{bin_dir}:/usr/bin:/bin", **extra_env},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        recorded = json.loads(out.read_text())
        return result, recorded

    def test_the_claude_code_command_line_is_unchanged(self):
        result_line = json.dumps(
            {"type": "result", "subtype": "success", "is_error": False, "usage": {}}
        )
        result, seen = self.run_driver("claude-code", CLAUDE_AGENT, "claude", result_line + "\n")
        run_dir = self.base / f"work-claude-code/20-{TASK}-off-r1"
        bench = run_dir / "bench"
        tools = (
            "Bash(python -m unittest:*),Bash(python3 -m unittest:*),Bash(python:*),"
            "Bash(python3:*),Bash(grep:*),Bash(ls:*),Bash(cat:*)"
        )
        prompt = (bench / "prompt.md").read_text().rstrip("\n")
        self.assertEqual(
            [
                "-p",
                "--model",
                "sonnet",
                "--output-format",
                "stream-json",
                "--verbose",
                "--include-hook-events",
                "--max-turns",
                "60",
                "--permission-mode",
                "acceptEdits",
                "--permission-prompts",
                "none",
                "--setting-sources",
                "user,project",
                "--disable-slash-commands",
                "--strict-mcp-config",
                "--mcp-config",
                str(bench / "mcp.json"),
                "--settings",
                str(bench / "settings.json"),
                "--allowed-tools",
                tools,
                "--",
                prompt,
            ],
            seen["argv"],
        )
        self.assertTrue(prompt.startswith(lb.SCOPE_LINE))
        self.assertEqual(str(run_dir / "home"), seen["env"]["HOME"])
        self.assertNotIn("GROK_HOME", seen["env"])
        record = json.loads(Path(result["result_file"]).read_text())
        self.assertNotIn("host", record)  # a Claude Code record has the fields it always had
        self.assertNotIn("grok", record)
        self.assertTrue(result["result_file"].endswith(f"T1-20-{TASK}-off-r1.json"))

    def test_the_grok_build_command_line(self):
        result, seen = self.run_driver(
            "grok-build", GROK_AGENT, "grok", lines(*DOCUMENTED), work=self.base / "w"
        )
        run_dir = self.base / f"w/20-{TASK}-off-gb-r1"
        prompt = (run_dir / "bench/prompt.md").read_text().rstrip("\n")
        self.assertEqual(
            [
                "-p",
                prompt,
                "--model",
                "grok-build",
                "--output-format",
                "streaming-json",
                "--max-turns",
                "60",
                "--no-memory",
                "--trust",
                "--no-auto-update",
                "--disable-web-search",
                "--no-subagents",
                "--deny",
                "WebFetch(*)",
                "--always-approve",  # the default mode, which stage T13 declares
            ],
            seen["argv"],
        )
        self.assertEqual(str(run_dir / "home"), seen["env"]["HOME"])
        self.assertEqual(str(run_dir / "home/.grok"), seen["env"]["GROK_HOME"])
        self.assertEqual("1", seen["env"]["GROK_DISABLE_AUTOUPDATER"])
        record = json.loads(Path(result["result_file"]).read_text())
        self.assertTrue(result["result_file"].endswith(f"T1-20-{TASK}-off-gb-r1.json"))
        self.assertEqual("grok-build", record["host"])
        self.assertEqual(["grok-4.6"], record["grok"]["models"])
        self.assertEqual(0.01268905, record["stream"]["cost_usd"])
        self.assertEqual("none", record["grok"]["auth"])
        self.assertEqual("grok 1.0.106", record["grok"]["version"])
        self.assertEqual("approve", record["grok"]["permissions"])
        self.assertEqual([], record["grok"]["problems"])
        self.assertEqual({"count": 0, "samples": []}, record["grok"]["reach"])
        self.assertEqual(0, record["grok"]["permission_required"])
        check = cli("grokcheck", "--results", self.base / "res-grok-build")
        self.assertEqual(0, check.returncode, check.stdout)
        self.assertEqual(["grok 1.0.106"], json.loads(check.stdout)["versions"])

    def test_the_model_and_the_permission_mode_are_chosen_by_the_environment(self):
        _, seen = self.run_driver(
            "grok-build",
            GROK_AGENT,
            "grok",
            lines(*DOCUMENTED),
            {"LONGHAUL_MODEL": "grok-test", "LONGHAUL_GROK_PERMISSIONS": "rules"},
            work=self.base / "w2",
        )
        argv = seen["argv"]
        self.assertEqual("grok-test", argv[argv.index("--model") + 1])
        allow = []
        for rule in lb.GROK_SHELL_RULES + lb.GROK_FILE_RULES:
            allow += ["--allow", rule]
        self.assertEqual(["--permission-mode", "default", *allow], argv[-2 - len(allow) :])
        self.assertNotIn("--always-approve", argv)

    def agent_grok(self, *args, workdir=None, env=None):
        bin_dir = self.base / "bin-check"
        env = dict(env or {})
        fake_program(
            bin_dir / "grok", self.base / "check.json", env.pop("HELP", ""), env.pop("HIDDEN", "")
        )
        return subprocess.run(
            ["/bin/sh", str(ROOT / "benchmarks/longhaul/agent_grok.sh"), *map(str, args)],
            capture_output=True,
            text=True,
            env={"PATH": f"{bin_dir}:/usr/bin:/bin", **(env or {})},
            timeout=60,
        )

    def test_the_agent_command_refuses_a_shared_temporary_directory(self):
        work = self.base / "ws"
        work.mkdir(exist_ok=True)
        proc = self.agent_grok(work, work / "p", work / "a")
        self.assertEqual(2, proc.returncode)
        self.assertIn("shared temporary directory", proc.stderr)

    def test_the_flag_check_names_a_flag_this_grok_does_not_know(self):
        flags = (
            "-p --output-format streaming-json --max-turns --model --no-memory --trust "
            "--no-auto-update --disable-web-search --no-subagents --deny --allow "
            "--permission-mode --always-approve"
        )
        ok = self.agent_grok("--check", env={"HELP": flags})
        self.assertEqual(0, ok.returncode, ok.stdout)
        missing = self.agent_grok("--check", env={"HELP": flags.replace("--no-subagents", "")})
        self.assertEqual(1, missing.returncode)
        self.assertIn("MISSING --no-subagents", missing.stdout)

    def test_the_flag_check_accepts_a_flag_this_grok_takes_but_does_not_list(self):
        # grok 1.0.106 accepts --trust and --no-auto-update without naming them in --help.
        flags = (
            "-p --output-format streaming-json --max-turns --model --no-memory "
            "--disable-web-search --no-subagents --deny --allow --permission-mode --always-approve"
        )
        hidden = self.agent_grok(
            "--check", env={"HELP": flags, "HIDDEN": "--trust --no-auto-update"}
        )
        self.assertEqual(0, hidden.returncode, hidden.stdout)
        self.assertIn("hidden  --trust (accepted, not in grok --help)", hidden.stdout)
        self.assertIn("hidden  --no-auto-update", hidden.stdout)
        refused = self.agent_grok("--check", env={"HELP": flags, "HIDDEN": "--trust"})
        self.assertEqual(1, refused.returncode)
        self.assertIn("MISSING --no-auto-update", refused.stdout)

    def test_the_run_list_of_stage_t11_is_unchanged_and_the_host_is_a_suffix(self):
        args = [
            "runlist",
            *["--track", "T1", "--sizes", 2000, "--seeds", "71,72,73"],
            *["--arms", "memoryking,memoryking_060,log", "--long-sessions", 70],
            *["--shuffle", "t11-20261208", "--seeded-root", "/tmp/mk-t11/seeded"],
        ]
        proc = cli(*args)
        self.assertEqual(
            "276185782da6ac4528bd0433af6458b50bcc9fa83bddb6d97e4f1d7e35e7b0bf",
            hashlib.sha256(proc.stdout.encode()).hexdigest(),
        )
        refused = cli(*args, "--host", "grok-build")
        self.assertEqual(2, refused.returncode)  # memoryking_060 has no Grok Build form
        small = [
            "runlist",
            "--track",
            "T1",
            "--sizes",
            20,
            "--seeds",
            1,
            "--arms",
            "memoryking,log",
        ]
        small += ["--shuffle", "x", "--seeded-root", "/tmp/s"]
        claude, grok = cli(*small).stdout.splitlines(), cli(*small, "--host", "grok-build").stdout
        self.assertEqual([c + " --host grok-build" for c in claude], grok.splitlines())

    def test_stage_t13_states_its_run_lists_and_ceilings(self):
        """RUNNING.md and the runbook name the run lists by their hash; the hash is of this list.
        The stage is declared with `off` kept: 180 runs, the 144 of the list without it named as
        the alternative the go-ahead did not take."""
        text = (ROOT / "benchmarks/longhaul/RUNNING.md").read_text()
        stage = text.split("## Stage T13:", 1)[1].split("\n## ", 1)[0]
        runbook = (ROOT / "benchmarks/longhaul/GROK-STAGE.md").read_text()
        base = [
            "runlist",
            *["--track", "T1", "--sizes", "200,2000", "--seeds", "91,92,93"],
            *["--long-sessions", 70, "--shuffle", "t13-20261209"],
            *["--seeded-root", "/tmp/mk-t13/seeded", "--host", "grok-build"],
        ]
        for arms, skip, count, cap in (
            ("memoryking,log,off", ["--skip", "off@2000"], 180, 189),
            ("memoryking,log", [], 144, 152),
        ):
            out = cli(*base, "--arms", arms, *skip).stdout
            digest = hashlib.sha256(out.encode()).hexdigest()
            self.assertEqual(count, len(out.splitlines()))
            self.assertEqual(count + math.ceil(count * 0.05), cap)
            for doc in (stage, runbook):
                self.assertIn(digest, doc)
                self.assertIn(f"--call-cap {cap}", doc)
        self.assertIn("**180 runs**", stage)
        self.assertNotIn("**144 runs**", stage)
        self.assertNotIn("Draft", stage)
        self.assertIn("Declared before the first measured session", stage)
        self.assertIn("results/2026-12-12-t13-grok-18785ae.md", stage)


class StubPathTests(unittest.TestCase):
    """seed, then `run --host grok-build` with the Grok-shaped stub, the hidden check, `report`."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="mk-lhg-", dir="/tmp"))  # a socket path is short
        for arm in ("memoryking", "log"):
            proc = cli(
                *["seed", "--track", "T1", "--size", 20, "--group", 0, "--arm", arm],
                *["--seeded", cls.base / "seeded"],
            )
            assert proc.returncode == 0, proc.stderr

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def run_one(self, arm, mode, results="res", rep=1, extra=(), host="grok-build", agent=None):
        return cli(
            *["run", "--track", "T1", "--size", 20, "--task", TASK, "--arm", arm, "--rep", rep],
            *["--host", host, "--agent", agent or f"{STUB_GROK} --mode {mode}"],
            *["--seeded", self.base / "seeded", "--results", self.base / results],
            *["--work", self.base / "w", "--timeout", 300],
            *extra,
        )

    def test_the_memoryking_arm_as_setup_installs_it_saves_and_recalls(self):
        proc = self.run_one("memoryking", "reader", "res-mk", extra=["--keep"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["passed"])
        record = json.loads(Path(out["result_file"]).read_text())
        self.assertEqual({"memoryking__recall": 1}, record["grok"]["mcp_tool_calls"])
        self.assertGreater(record["stream"]["memory_chars"], 0)
        self.assertTrue(record["evidence"]["all_shown"])
        self.assertIn("SessionStart", record["stream"]["hook_events"])
        self.assertIn("SessionEnd", record["stream"]["hook_events"])
        self.assertEqual([], record["harness_notes"])
        self.assertEqual({}, record["stream"]["hook_chars"])  # no hook output reaches the model
        self.assertGreaterEqual(record["system_usage"]["observations"], 1)  # the hooks saved
        self.assertIsNone(record["stream"]["cost_usd"])
        self.assertEqual(1000, record["stream"]["input_tokens"])
        home = self.base / f"w/20-{TASK}-memoryking-gb-r1/home/.grok"
        config = (home / "config.toml").read_text()
        self.assertTrue(config.startswith(setup_host.GROK_BEGIN))
        table = tomllib.loads(config)["mcp_servers"]["memoryking"]
        self.assertEqual(["-m", "memoryking", "mcp", "--socket"], table["args"][:4])
        self.assertEqual(["--profile", "lean"], table["args"][-2:])
        self.assertEqual(setup_host.grok_rule(), (home / "rules/memoryking.md").read_text())
        hooks = json.loads((home / "hooks/memoryking.json").read_text())["hooks"]
        self.assertEqual({"SessionStart", "PreCompact", "SessionEnd", "Stop"}, set(hooks))
        self.assertNotIn("matcher", hooks["SessionStart"][0])
        self.assertIn("--host grok", hooks["SessionEnd"][0]["hooks"][0]["command"])
        expected = host_hooks._entries(
            "grok", {k: "x" for k in host_hooks.KINDS}, prompts=True, turns=True
        )
        self.assertEqual(
            {e for e, v in expected.items() if v}, set(hooks), "the hook set is setup's"
        )
        allow = (self.base / f"w/20-{TASK}-memoryking-gb-r1/bench/grok_allow.txt").read_text()
        self.assertIn("MCPTool(memoryking__recall)\n", allow)
        # the rules allow exactly the tools the bridge answered to `tools/list` in the session
        mcp_rules = sorted(r[len("MCPTool(") : -1] for r in allow.split() if "MCPTool(" in r)
        self.assertEqual(sorted(record["grok"]["listed_mcp_tools"]), mcp_rules)
        self.assertIn("memoryking__feedback", mcp_rules)
        self.assertEqual(0, record["grok"]["reach"]["count"])
        self.assertTrue(
            (self.base / f"res-mk/raw/T1-20-{TASK}-memoryking-gb-r1/grok-updates-0.jsonl").is_file()
        )
        self.assertIn("memoryking__recall", record["grok"]["listed_mcp_tools"])
        self.assertIsNone(record["grok"]["version"])  # the stub is not grok
        check = cli("grokcheck", "--results", self.base / "res-mk")
        self.assertEqual(1, check.returncode)
        found = json.loads(check.stdout)["problems"]
        self.assertEqual(1, len(found), found)  # only that no real grok answered
        self.assertIn("grok versions", found[0])
        records = cli("grokcheck", "--results", self.base / "res-mk", "--records")
        self.assertEqual(0, records.returncode, records.stdout)  # counts, names and digests only

    def test_the_log_arm_greps_the_saved_conversations_and_the_floor_fails(self):
        proc = self.run_one("log", "reader", "res-log")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertTrue(record["passed"])
        self.assertEqual({"grep": 1}, record["grok"]["tool_calls"])
        self.assertEqual(1, record["stream"]["memory_reads"])
        self.assertEqual([], record["stream"]["hook_events"])
        proc = self.run_one("off", "null", "res-log")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["passed"])
        report = cli("report", "--results", self.base / "res-log", "--include-development")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("log", report.stdout)

    def test_the_ledger_marks_the_host_and_never_mixes_two(self):
        ledger = self.base / "ledger.jsonl"
        extra = ["--ledger", ledger, "--call-cap", 3]
        first = self.run_one("log", "oracle", "res-ledger", 1, extra)
        self.assertEqual(first.returncode, 0, first.stderr)
        events = [json.loads(x) for x in ledger.read_text().splitlines()]
        self.assertEqual(["run_start", "run_end"], [e["ev"] for e in events])
        self.assertEqual({"grok-build"}, {e["host"] for e in events})
        self.assertTrue(events[0]["run"].endswith("-log-gb-r1"))
        again = self.run_one("log", "oracle", "res-ledger", 1, extra)
        self.assertIn("skipped", json.loads(again.stdout))
        stub = f"{PY} {ROOT / 'benchmarks/longhaul/stub_agent.py'} {{workdir}} {{prompt_file}} --mode oracle"
        claude = self.run_one("log", "oracle", "res-ledger", 2, extra, "claude-code", stub)
        self.assertEqual(2, claude.returncode)
        self.assertIn("two agent hosts", claude.stderr)
        self.assertEqual(2, len(ledger.read_text().splitlines()))
        mixed = self.run_one("log", "oracle", "res-ledger", 2, (), "claude-code", stub)
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        report = cli("report", "--results", self.base / "res-ledger", "--include-development")
        self.assertEqual(2, report.returncode)
        self.assertIn("report each host apart", report.stderr)

    def test_a_stream_the_parser_was_not_written_for_stops_the_list_loudly(self):
        ledger = self.base / "ledger-mismatch.jsonl"
        proc = self.run_one("log", "oracle --mismatch", "res-mismatch", 1, ["--ledger", ledger])
        self.assertEqual(255, proc.returncode)  # xargs stops on 255
        self.assertIn("another output format: assistant", proc.stderr)
        record = json.loads(next((self.base / "res-mismatch/runs").glob("*.json")).read_text())
        self.assertEqual(["events of another output format: assistant"], record["grok"]["problems"])
        self.assertEqual(
            ["run_start", "run_end"],
            [json.loads(x)["ev"] for x in ledger.read_text().splitlines()],
        )

    def grokcheck_problems(self, results):
        check = cli("grokcheck", "--results", self.base / results)
        self.assertEqual(1, check.returncode, check.stdout)
        # the stub is no real grok: that problem is always there and is not the one tested
        return [p for p in json.loads(check.stdout)["problems"] if "grok versions" not in p]

    def test_a_refused_call_ends_the_session_and_grokcheck_lists_it(self):
        proc = self.run_one("memoryking", "reader --refuse mcp", "res-refused-mk", 3)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertFalse(record["passed"])
        self.assertEqual(0, record["agent"]["exit_code"])
        grok = record["grok"]
        self.assertEqual({"memoryking__feedback": 1}, grok["denied_tools"])
        self.assertEqual(1, grok["permission_required"])
        self.assertEqual("cancelled", grok["stop_reason"])
        self.assertTrue(grok["ended_by_refusal"])
        self.assertFalse(grok["interrupted"])
        run = f"T1-20-{TASK}-memoryking-gb-r3.json"
        found = self.grokcheck_problems("res-refused-mk")
        self.assertIn(f"{run}: 1 tool call(s) refused (memoryking__feedback)", found)
        self.assertIn(
            f"{run}: 1 `permission required ... was not run` line(s) on the agent's standard error",
            found,
        )
        self.assertIn(
            f"{run}: the session ended because a tool call was refused (stopReason cancelled, "
            "with a request id and complete usage): a harness fault",
            found,
        )
        proc = self.run_one("log", "reader --refuse shell", "res-refused-log", 3)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertEqual({"run_terminal_cmd": 1}, record["grok"]["denied_tools"])
        self.assertTrue(record["grok"]["ended_by_refusal"])

    def test_an_interrupted_session_is_a_harness_fault_grokcheck_lists(self):
        proc = self.run_one("log", "reader --interrupt", "res-interrupted", 4)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertEqual(
            (False, True), (record["grok"]["ended_by_refusal"], record["grok"]["interrupted"])
        )
        self.assertEqual(
            [
                f"T1-20-{TASK}-log-gb-r4.json: the session was interrupted (stopReason cancelled, "
                "with no request id or with incomplete usage): a harness fault"
            ],
            self.grokcheck_problems("res-interrupted"),
        )

    def test_the_reach_audit_records_commands_outside_the_run_and_grokcheck_lists_them(self):
        shell = (
            "--shell 'cat /srv/k13/w/other-run/history/x' --shell 'grep -rn x history/' "
            "--shell 'python -m unittest' --shell \"find / -name '*.jsonl'\""
        )
        proc = self.run_one("log", f"reader {shell}", "res-reach", 5)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = json.loads(Path(json.loads(proc.stdout)["result_file"]).read_text())
        self.assertEqual(
            {
                "count": 2,
                "samples": ["cat /srv/k13/w/other-run/history/x", "find / -name '*.jsonl'"],
            },
            record["grok"]["reach"],
        )
        self.assertEqual(
            [
                f"T1-20-{TASK}-log-gb-r5.json: reach audit: 2 tool input(s) name a path outside "
                "the run's working directory and home; it may have read another run's files or a "
                "seeded store: cat /srv/k13/w/other-run/history/x | find / -name '*.jsonl'"
            ],
            self.grokcheck_problems("res-reach"),
        )
        records = cli("grokcheck", "--results", self.base / "res-reach", "--records")
        self.assertEqual(0, records.returncode, records.stdout)  # the samples stay on the machine

    def test_arms_and_options_without_a_grok_build_form_are_refused_before_the_ledger(self):
        ledger = self.base / "ledger-refused.jsonl"
        for arm, extra in (
            ("native", []),
            ("memoryking_060", []),
            ("log", ["--read-saved-results"]),
        ):
            proc = self.run_one(arm, "oracle", "res-refused", 1, ["--ledger", ledger, *extra])
            self.assertEqual(2, proc.returncode, proc.stderr)
        self.assertFalse(ledger.exists())


if __name__ == "__main__":
    unittest.main()


class UsageTests(unittest.TestCase):
    """The memoryking arm's counts after a session."""

    def test_a_count_not_read_after_the_session_is_said_and_not_negative(self):
        arm = mk_arm.create()
        arm._scope = object()
        arm.baseline = {"observations": 690, "briefings": 0, "deliveries": 0}
        arm._counts = lambda scope: {}  # the health call failed (the server busy or gone)
        self.assertEqual({"unread": True}, arm.usage())
        arm._counts = lambda scope: {"observations": 693, "briefings": 2, "deliveries": 2}
        self.assertEqual({"observations": 3, "briefings": 2, "deliveries": 2}, arm.usage())
