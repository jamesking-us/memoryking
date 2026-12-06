"""Grok Build specifics of setup and the hooks, through real processes where it matters: the
files `memoryking setup grok-build` writes (and `--remove` restores), the events Grok Build sends,
the transcript it keeps, and two replayed sessions recalled through the memory tools.

The shapes below are the ones Grok Build documents; none was recorded from a live session (that
needs an account). The events follow its hooks guide (docs.grok.com/build/features/hooks, and the
fuller user guide `grok` 2.0.13 writes to `$GROK_HOME/docs/user-guide/10-hooks.md`): camelCase keys
with Claude's snake_case aliases, `hookEventName` in snake_case and `hook_event_name` in
PascalCase. The transcript follows its sessions guide (`17-sessions.md`): `updates.jsonl` holds one
Agent Client Protocol `session/update` per line. The config.toml table is what `grok mcp add`
2.0.13 itself wrote (seen in this repository's research, without signing in).
"""

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from argparse import Namespace
from pathlib import Path

from memoryking import hook_cli, host_hooks, setup_host
from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED

ORIGINAL_CONFIG = b'# my settings\n[ui]\ntheme = "auto"\n\n[mcp_servers.other]\ncommand = "x"\n'

# What Grok Build sends a Stop hook at the end of a turn (hooks guide: Input, Stop Decision
# Control, Porting Claude Code stop hooks).
STOP_EVENT = {
    "hookEventName": "stop",
    "hook_event_name": "Stop",
    "sessionId": "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
    "session_id": "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
    "cwd": "/work/repo",
    "workspaceRoot": "/work/repo",
    "timestamp": "2026-12-01T12:00:00Z",
    "permissionMode": "default",
    "permission_mode": "default",
    "promptId": "p-1",
    "reason": "end_turn",
    "stopHookActive": False,
    "stop_hook_active": False,
    "lastAssistantMessage": "Done: the tests pass.",
    "last_assistant_message": "Done: the tests pass.",
    "transcriptPath": "/home/u/.grok/sessions/%2Fwork%2Frepo/s1/updates.jsonl",
    "transcript_path": "/home/u/.grok/sessions/%2Fwork%2Frepo/s1/updates.jsonl",
    "backgroundTasks": [],
    "sessionCrons": [],
}


def update(body):
    return json.dumps(
        {
            "timestamp": 1764590400,
            "timestamp_us": 1764590400000000,
            "method": "session/update",
            "params": {"sessionId": "s1", "update": body, "_meta": {"eventId": "s1-1"}},
        }
    )


def text(role, value):
    return update({"sessionUpdate": role, "content": {"type": "text", "text": value}})


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-grok-")
        self.home = Path(self.temp.name)
        self.cwd = self.home / "proj"
        self.cwd.mkdir()
        (self.cwd / ".git").mkdir()
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")},
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for name in ("PYTHONPATH", "GROK_HOME", "GROK_HOOK_EVENT", "CODEX_HOME"):
            self.env.pop(name, None)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.stop)

    def stop(self):
        self.mk("--profile", "default", "stop", check=False)

    def mk(self, *args, check=True, env=None, cwd=None, stdin=""):
        done = subprocess.run(
            [sys.executable, "-m", "memoryking", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env or self.env,
            cwd=cwd or self.cwd,
            timeout=120,
        )
        if check:
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done


class EventShapeTests(unittest.TestCase):
    def test_a_grok_build_stop_event_reads_as_a_turn_of_the_grok_host(self):
        event = host_hooks.read_event(json.dumps(STOP_EVENT), environ={})
        self.assertEqual("grok", event["host"])
        self.assertEqual("Stop", event["event"])
        self.assertEqual("turn", event["kind"])
        self.assertEqual(STOP_EVENT["sessionId"], event["session"])
        self.assertEqual("/work/repo", event["cwd"])
        self.assertEqual(STOP_EVENT["transcriptPath"], event["transcript"])
        self.assertEqual("Done: the tests pass.", event["last_message"])
        self.assertEqual("end_turn", event["reason"])

    def test_camel_case_alone_is_read_too(self):
        camel = {k: v for k, v in STOP_EVENT.items() if "_" not in k}
        event = host_hooks.read_event(json.dumps(camel), environ={})
        self.assertEqual(("grok", "turn"), (event["host"], event["kind"]))
        self.assertEqual("Done: the tests pass.", event["last_message"])
        self.assertEqual(STOP_EVENT["transcriptPath"], event["transcript"])

    def test_the_environment_grok_build_sets_fills_what_stdin_lacks(self):
        event = host_hooks.read_event(
            "",
            environ={
                "GROK_HOOK_EVENT": "session_end",
                "GROK_SESSION_ID": "s9",
                "GROK_WORKSPACE_ROOT": "/work/other",
            },
        )
        self.assertEqual(
            ("grok", "s9", "/work/other"), (event["host"], event["session"], event["cwd"])
        )


class ForeignHostTests(unittest.TestCase):
    def args(self, host, kind="turn"):
        return Namespace(host=host, kind=kind)

    def test_a_claude_code_hook_that_grok_build_runs_says_and_saves_nothing(self):
        raw = json.dumps({**STOP_EVENT})
        grok = {"GROK_HOOK_EVENT": "stop"}
        self.assertTrue(hook_cli.foreign_host(self.args("claude"), raw, grok))
        self.assertTrue(hook_cli.foreign_host(self.args("codex", "session-end"), raw, grok))
        self.assertFalse(hook_cli.foreign_host(self.args("claude"), raw, {}))
        self.assertFalse(hook_cli.foreign_host(self.args("grok"), raw, grok))

    def test_only_a_turn_that_ended_is_a_turn(self):
        for reason, skipped in (("end_turn", False), ("shutdown", True), ("channel_closed", True)):
            raw = json.dumps({**STOP_EVENT, "reason": reason})
            self.assertEqual(skipped, hook_cli.foreign_host(self.args("grok"), raw, {}), reason)
        no_reason = json.dumps({k: v for k, v in STOP_EVENT.items() if k != "reason"})
        self.assertFalse(hook_cli.foreign_host(self.args("grok"), no_reason, {}))
        ending = json.dumps({**STOP_EVENT, "reason": "shutdown"})
        self.assertFalse(hook_cli.foreign_host(self.args("grok", "session-end"), ending, {}))


class TranscriptTests(unittest.TestCase):
    def write(self, lines):
        handle = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        handle.write("\n".join(lines) + "\n")
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def lines(self):
        return [
            text("user_message_chunk", "Remember that the zebrafish deploy "),
            text("user_message_chunk", "needs the blue key."),
            update(
                {
                    "sessionUpdate": "agent_thought_chunk",
                    "content": {"type": "text", "text": "hmm private"},
                }
            ),
            text("agent_message_chunk", "Checking "),
            text("agent_message_chunk", "the config."),
            update(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "c1",
                    "title": "cat secrets.env",
                    "kind": "execute",
                    "status": "pending",
                    "rawInput": {"command": "cat secrets.env"},
                }
            ),
            json.dumps({"timestamp": 1, "method": "_x.ai/session/update", "params": {"usage": 3}}),
            update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "c1",
                    "status": "completed",
                    "content": [
                        {"type": "content", "content": {"type": "text", "text": "TOKEN=abc123"}}
                    ],
                }
            ),
            update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "c2",
                    "status": "failed",
                    "content": [
                        {"type": "content", "content": {"type": "text", "text": "no such file"}}
                    ],
                }
            ),
            update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "c3",
                    "status": "completed",
                    "content": [
                        {"type": "diff", "path": "a.py", "oldText": "x", "newText": "BODY"}
                    ],
                }
            ),
            text("agent_message_chunk", "Noted: the zebrafish deploy "),
            text("agent_message_chunk", "needs the blue key."),
        ]

    def test_chunks_of_one_message_are_one_turn_and_tool_output_is_left_out(self):
        pieces, parsed = host_hooks._pieces(Path(self.write(self.lines())).read_text())
        self.assertTrue(parsed)
        self.assertEqual(
            [
                "User: Remember that the zebrafish deploy needs the blue key.",
                "Assistant: Checking the config.",
                host_hooks.TOOL_ERROR_PREFIX + "no such file",
                "Assistant: Noted: the zebrafish deploy needs the blue key.",
            ],
            pieces,
        )
        joined = "\n".join(pieces)
        for hidden in ("hmm private", "cat secrets.env", "TOKEN=abc123", "BODY"):
            self.assertNotIn(hidden, joined)

    def test_the_byte_ranges_of_a_joined_turn_cover_its_chunks(self):
        data = ("\n".join(self.lines()) + "\n").encode()
        pieces, through = host_hooks._line_pieces(data, 100)
        self.assertEqual(len(data), through)
        first = pieces[0]
        self.assertEqual(100, first[1])
        second_line_end = 100 + len("\n".join(self.lines()[:2]).encode()) + 1
        self.assertEqual(second_line_end, first[2])
        self.assertEqual(100 + len(data), pieces[-1][2])

    def test_tool_results_are_known_for_quoting_but_not_memoryking_s_or_an_editor_s(self):
        lines = [
            update(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "m",
                    "title": "memoryking__recall",
                    "kind": "other",
                }
            ),
            update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "m",
                    "status": "completed",
                    "content": [{"type": "content", "content": {"type": "text", "text": "OWN"}}],
                }
            ),
            update(
                {"sessionUpdate": "tool_call", "toolCallId": "e", "title": "a.py", "kind": "edit"}
            ),
            update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "e",
                    "status": "completed",
                    "content": [{"type": "content", "content": {"type": "text", "text": "EDIT"}}],
                }
            ),
            update(
                {"sessionUpdate": "tool_call", "toolCallId": "f", "title": "fetch", "kind": "fetch"}
            ),
            update(
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "f",
                    "status": "completed",
                    "content": [{"type": "content", "content": {"type": "text", "text": "PAGE"}}],
                }
            ),
        ]
        self.assertEqual(["PAGE"], host_hooks._results_of(("\n".join(lines) + "\n").encode()))

    def test_the_tail_replaces_secrets_in_a_turn(self):
        path = self.write(
            [text("user_message_chunk", "my key is sk-"), text("user_message_chunk", "A" * 30)]
        )
        tail, count = host_hooks._tail(path)
        self.assertEqual(1, count)
        self.assertNotIn("A" * 30, tail)


class EntryTests(unittest.TestCase):
    def entries(self, **more):
        return host_hooks._entries("grok", dict.fromkeys(host_hooks.KINDS, "x"), **more)

    def test_what_grok_build_is_given(self):
        entries = self.entries()
        self.assertNotIn("matcher", entries["SessionStart"][0])  # it tests new or load
        self.assertEqual([], entries["UserPromptSubmit"])  # its output would be discarded
        self.assertEqual(10, entries["SessionEnd"][0]["hooks"][0]["timeout"])
        self.assertEqual(30, entries["PreCompact"][0]["hooks"][0]["timeout"])
        self.assertEqual(host_hooks.TURN_HOST_SECONDS, entries["Stop"][0]["hooks"][0]["timeout"])
        self.assertEqual([], self.entries(turns=False)["Stop"])

    def test_the_tools_are_named_as_grok_build_lists_them(self):
        names = host_hooks.tool_names("grok", "mcp")
        self.assertEqual("memoryking__remember", names["remember"])
        self.assertIn("memoryking__recall", setup_host.grok_rule())

    def test_the_grok_home_is_followed_when_set(self):
        home = Path("/h")
        old = os.environ.pop("GROK_HOME", None)
        try:
            self.assertEqual(home / ".grok", host_hooks.grok_dir(home))
            os.environ["GROK_HOME"] = "/elsewhere/g"
            self.assertEqual(Path("/elsewhere/g"), host_hooks.grok_dir(home))
            path = host_hooks.config_path("grok", "user", Path("/w"), home)
            self.assertEqual(Path("/elsewhere/g/hooks/memoryking.json"), path)
            os.environ["GROK_HOME"] = " "
            self.assertEqual(home / ".grok", host_hooks.grok_dir(home))
        finally:
            os.environ.pop("GROK_HOME", None)
            if old is not None:
                os.environ["GROK_HOME"] = old


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX setup with its store and daemon")
class SetupTests(Base):
    def test_setup_writes_the_bridge_rule_and_hooks_and_remove_restores_byte_for_byte(self):
        grok = self.home / "grokhome"
        grok.mkdir()
        (grok / "config.toml").write_bytes(ORIGINAL_CONFIG)
        env = {**self.env, "GROK_HOME": str(grok)}
        done = self.mk("setup", "grok-build", env=env)
        for path in ("config.toml", "rules/memoryking.md", "hooks/memoryking.json"):
            self.assertIn(str(grok / path), done.stdout)
        text = (grok / "config.toml").read_text()
        self.assertTrue(text.startswith(ORIGINAL_CONFIG.decode()))  # comments and all kept
        entry = tomllib.loads(text)["mcp_servers"]["memoryking"]
        self.assertEqual(sys.executable, entry["command"])
        self.assertEqual(
            ["-m", "memoryking", "mcp", "--store-profile", "default-agent", "--per-folder"],
            entry["args"][:6],
        )
        self.assertEqual("x", tomllib.loads(text)["mcp_servers"]["other"]["command"])
        hooks = json.loads((grok / "hooks" / "memoryking.json").read_text())["hooks"]
        self.assertEqual({"SessionStart", "PreCompact", "SessionEnd", "Stop"}, set(hooks))
        for groups in hooks.values():
            command = groups[0]["hooks"][0]["command"]
            self.assertIn("--host grok", command)
            self.assertIn("--per-folder --user-level", command)
        rule = (grok / "rules" / "memoryking.md").read_text()
        self.assertTrue(rule.startswith(setup_host.GROK_RULE_MARK))
        self.assertIn("use_tool", rule)
        self.assertIn("no start briefing", done.stdout)
        self.assertFalse((self.home / ".grok").exists())
        again = self.mk("setup", "grok-build", env=env)
        self.assertEqual(3, again.stdout.count("unchanged"))
        gone = self.mk("setup", "grok-build", "--remove", env=env)
        self.assertIn("restored", gone.stdout)
        self.assertEqual(ORIGINAL_CONFIG, (grok / "config.toml").read_bytes())
        self.assertFalse((grok / "hooks").exists())
        self.assertFalse((grok / "rules").exists())
        self.assertEqual(["config.toml"], sorted(p.name for p in grok.iterdir()))

    def test_without_grok_home_it_is_the_home_directory_and_a_new_file_is_removed(self):
        self.mk("setup", "grok-build")
        grok = self.home / ".grok"
        self.assertTrue((grok / "config.toml").exists())
        self.mk("setup", "grok-build", "--remove")
        self.assertFalse(grok.exists())

    def test_a_dry_run_names_the_paths_and_writes_nothing(self):
        grok = self.home / "grokhome"
        done = self.mk("setup", "grok-build", "--dry-run", env={**self.env, "GROK_HOME": str(grok)})
        self.assertIn(str(grok / "config.toml"), done.stdout)
        self.assertIn("[mcp_servers.memoryking]", done.stdout)
        self.assertIn(str(grok / "rules" / "memoryking.md"), done.stdout)
        self.assertFalse(grok.exists())

    def test_project_scope_writes_into_the_directory(self):
        self.mk("setup", "grok-build", "--scope", "project", "--project", "demo")
        base = self.cwd / ".grok"
        entry = tomllib.loads((base / "config.toml").read_text())["mcp_servers"]["memoryking"]
        self.assertIn("demo", entry["args"])
        self.assertTrue((base / "hooks" / "memoryking.json").exists())
        self.assertTrue((base / "rules" / "memoryking.md").exists())
        self.mk("setup", "grok-build", "--scope", "project", "--project", "demo", "--remove")
        self.assertFalse(base.exists())

    def test_an_existing_entry_and_a_rule_of_the_user_are_kept(self):
        grok = self.home / ".grok"
        (grok / "rules").mkdir(parents=True)
        original = b'[mcp_servers.memoryking]\ncommand = "mine"\n'
        (grok / "config.toml").write_bytes(original)
        (grok / "rules" / "memoryking.md").write_text("my own notes\n")
        done = self.mk("setup", "grok-build")
        self.assertIn("existing entry kept", done.stdout)
        self.assertIn("existing file kept", done.stdout)
        self.assertEqual(original, (grok / "config.toml").read_bytes())
        self.assertEqual("my own notes\n", (grok / "rules" / "memoryking.md").read_text())
        self.mk("setup", "grok-build", "--remove")
        self.assertEqual(original, (grok / "config.toml").read_bytes())
        self.assertEqual("my own notes\n", (grok / "rules" / "memoryking.md").read_text())

    def test_the_hooks_installer_writes_grok_build_s_shape(self):
        done = self.mk(
            "hooks", "install", "--host", "grok", "--scope", "project", "--project", "demo"
        )
        result = json.loads(done.stdout)
        self.assertEqual(["PreCompact", "SessionEnd", "SessionStart", "Stop"], result["events"])
        self.assertIn("output", result["note"])


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX setup with its store and daemon")
class SessionTests(Base):
    def setUp(self):
        super().setUp()
        self.mk("setup", "grok-build")
        hooks = json.loads((self.home / ".grok" / "hooks" / "memoryking.json").read_text())
        self.command = {
            event: groups[0]["hooks"][0]["command"] for event, groups in hooks["hooks"].items()
        }

    def hook(self, event, body, cwd=None, extra=None):
        return subprocess.run(
            ["/bin/sh", "-c", self.command[event]],
            input=json.dumps(body),
            text=True,
            capture_output=True,
            env={**self.env, "GROK_HOOK_EVENT": "x", **(extra or {})},
            cwd=cwd or self.cwd,
            timeout=60,
        )

    def test_the_session_start_hook_prints_nothing_grok_build_would_drop(self):
        body = {
            "hookEventName": "session_start",
            "hook_event_name": "SessionStart",
            "sessionId": "s1",
            "cwd": str(self.cwd),
            "workspaceRoot": str(self.cwd),
            "source": "new",
        }
        done = self.hook("SessionStart", body)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual("", done.stdout)

    def test_two_replayed_sessions_are_recalled_through_the_memory_tools(self):
        done = self.mk("doctor", "--host", "grok-build", "--replay-hooks", check=False)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("pass recall through the memory tools", done.stdout)
        self.assertIn("hooks replay: pass", done.stdout)

    def test_doctor_reports_the_files_without_grok_on_the_path(self):
        env = {**self.env, "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin"}
        done = self.mk("doctor", "--host", "grok-build", env=env, check=False)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("pre-compact, session-end, session-start, turn", done.stdout)
        self.assertIn("rule for the model", done.stdout)

    def test_two_repositories_are_kept_apart(self):
        other = self.home / "other"
        other.mkdir()
        (other / ".git").mkdir()

        def session(folder, word):
            path = folder / "updates.jsonl"
            path.write_text(
                text("user_message_chunk", f"Note the {word} port is 7311.")
                + "\n"
                + text("agent_message_chunk", f"Saved: the {word} port is 7311.")
                + "\n"
            )
            body = {
                "hookEventName": "session_end",
                "hook_event_name": "SessionEnd",
                "sessionId": f"s-{word}",
                "cwd": str(folder),
                "workspaceRoot": str(folder),
                "transcriptPath": str(path),
                "reason": "exit",
            }
            done = self.hook("SessionEnd", body, cwd=folder)
            self.assertEqual(0, done.returncode, done.stderr)

        session(self.cwd, "quokka")
        session(other, "wombat")
        bridge = tomllib.loads((self.home / ".grok" / "config.toml").read_text())
        entry = bridge["mcp_servers"]["memoryking"]
        command = [entry["command"], *entry["args"]]

        def recall(folder, word):
            from memoryking import hook_check

            old = os.getcwd()
            os.chdir(folder)
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(self.env)
            try:
                return hook_check.bridge_recall(command, f"{word} port")
            finally:
                os.environ.clear()
                os.environ.update(saved)
                os.chdir(old)

        # The briefing's heading repeats the query, so look for what was said.
        self.assertIn("the quokka port is", recall(self.cwd, "quokka"))
        self.assertNotIn("the wombat port is", recall(self.cwd, "wombat"))
        self.assertIn("the wombat port is", recall(other, "wombat"))
        self.assertNotIn("the quokka port is", recall(other, "quokka"))

    def test_a_claude_code_hook_run_by_grok_build_stores_nothing(self):
        path = self.cwd / "updates.jsonl"
        path.write_text(text("user_message_chunk", "Remember the narwhal flag.") + "\n")
        claude = self.command["SessionEnd"].replace("--host grok", "--host claude")
        done = subprocess.run(
            ["/bin/sh", "-c", claude],
            input=json.dumps(
                {"session_id": "c1", "cwd": str(self.cwd), "transcript_path": str(path)}
            ),
            text=True,
            capture_output=True,
            env={**self.env, "GROK_HOOK_EVENT": "session_end"},
            cwd=self.cwd,
            timeout=60,
        )
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual("", done.stderr)  # silent: it did not even report a capture


if __name__ == "__main__":
    unittest.main()
