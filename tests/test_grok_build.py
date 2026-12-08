"""Grok Build specifics of setup and the hooks, through real processes where it matters: the
files `memoryking setup grok-build` writes (and `--remove` restores), the events Grok Build sends,
the transcript it keeps, and replayed sessions recalled through the memory tools.

The events have the fields live Grok Build sessions sent (`grok` 1.0.106, the release of Grok Build
2.0; the values here are made up): camelCase keys with Claude's snake_case aliases,
`hookEventName` in snake_case and `hook_event_name` in PascalCase, a transcript path on every event
but the start of a new session, `reason` on `stop` and `session_end`, `source` on `session_start`
and `pre_compact`. The transcript is `updates.jsonl` under the session's directory: one Agent
Client Protocol `session/update` per line (message, reasoning and tool-call updates), with Grok
Build's own `_x.ai/session/update` lines (a hook's run) between them. A model reaches an MCP tool
through Grok Build's `use_tool`, which names it in its input. The config.toml table is what
`grok mcp add` itself wrote.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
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


# The fields of each event as two live runs sent them; values made up. `permissionMode` is
# `bypassPermissions` in a process started with `--always-approve` and `default` otherwise; the
# hooks do not read it.
LIVE_BASE = {
    "sessionId": "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
    "session_id": "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
    "cwd": "/work/repo",
    "workspaceRoot": "/work/repo",
    "timestamp": "2026-12-01T12:00:00.000000001+00:00",
    "permissionMode": "bypassPermissions",
    "permission_mode": "bypassPermissions",
}
LIVE_TRANSCRIPT = {
    "transcriptPath": STOP_EVENT["transcriptPath"],
    "transcript_path": STOP_EVENT["transcriptPath"],
}
LIVE_IDLE = {"stopHookActive": False, "stop_hook_active": False}
LIVE_EVENTS = {
    "session_start new": {
        "hookEventName": "session_start",
        "hook_event_name": "SessionStart",
        **LIVE_BASE,
        "source": "new",
    },
    "session_start load": {
        "hookEventName": "session_start",
        "hook_event_name": "SessionStart",
        **LIVE_BASE,
        **LIVE_TRANSCRIPT,
        "source": "load",
    },
    "stop end_turn": {**STOP_EVENT, **LIVE_BASE},
    "stop shutdown": {
        "hookEventName": "stop",
        "hook_event_name": "Stop",
        "reason": "shutdown",
        **LIVE_BASE,
        **LIVE_TRANSCRIPT,
        **LIVE_IDLE,
    },
    "pre_compact": {
        "hookEventName": "pre_compact",
        "hook_event_name": "PreCompact",
        **LIVE_BASE,
        **LIVE_TRANSCRIPT,
        "source": "manual",
    },
    "session_end": {
        "hookEventName": "session_end",
        "hook_event_name": "SessionEnd",
        "reason": "shutdown",
        **LIVE_BASE,
        **LIVE_TRANSCRIPT,
    },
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


def hook_run(event_name, nested=True):
    """A Grok Build extension line: the run of the hooks of one event."""
    body = {
        "sessionUpdate": "hook_execution",
        "event_name": event_name,
        "runs": [{"name": "memoryking", "status": {"status": "success", "elapsed_ms": 40}}],
    }
    params = {"sessionId": "s1", "update": body} if nested else {"sessionId": "s1", **body}
    return json.dumps({"timestamp": 1, "method": "_x.ai/session/update", "params": params})


def tool_call(call, title, raw):
    return update(
        {
            "sessionUpdate": "tool_call",
            "toolCallId": call,
            "title": title,
            "kind": "other",
            "status": "pending",
            "rawInput": raw,
            "_meta": {},
        }
    )


def tool_done(call, value):
    return update(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call,
            "status": "completed",
            "content": [{"type": "content", "content": {"type": "text", "text": value}}],
        }
    )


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

    def test_the_live_events_read_as_their_moments(self):
        path = LIVE_TRANSCRIPT["transcriptPath"]
        expected = {
            "session_start new": ("session-start", None, None, "new"),
            "session_start load": ("session-start", path, None, "load"),
            "stop end_turn": ("turn", path, "end_turn", None),
            "stop shutdown": ("turn", path, "shutdown", None),
            "pre_compact": ("pre-compact", path, None, "manual"),
            "session_end": ("session-end", path, "shutdown", None),
        }
        for name, body in LIVE_EVENTS.items():
            event = host_hooks.read_event(json.dumps(body), environ={})
            self.assertEqual(("grok", LIVE_BASE["sessionId"]), (event["host"], event["session"]))
            self.assertEqual("/work/repo", event["cwd"])
            found = (event["kind"], event["transcript"], event["reason"], event["source"])
            self.assertEqual(expected[name], found, name)

    def test_the_doctor_replays_the_fields_live_sessions_sent(self):
        from memoryking import hook_check

        steps = hook_check.grok_replay_steps("t", "A fact.", Path("/x/updates.jsonl"))
        live = [
            LIVE_EVENTS[name]
            for name in (
                "session_start new",
                "stop end_turn",
                "pre_compact",
                "stop shutdown",
                "session_end",
                "session_start new",
            )
        ]
        self.assertEqual(len(live), len(steps))
        for (label, _, event), body in zip(steps, live, strict=True):
            self.assertEqual(set(body), set(event), label)
            for field in ("hookEventName", "hook_event_name", "reason", "source"):
                self.assertEqual(body.get(field), event.get(field), (label, field))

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

    def test_a_live_session_s_closing_stop_is_skipped_and_its_end_is_not(self):
        closing = json.dumps(LIVE_EVENTS["stop shutdown"])
        self.assertTrue(hook_cli.foreign_host(self.args("grok"), closing, {}))
        turn = json.dumps(LIVE_EVENTS["stop end_turn"])
        self.assertFalse(hook_cli.foreign_host(self.args("grok"), turn, {}))
        end = json.dumps(LIVE_EVENTS["session_end"])
        self.assertFalse(hook_cli.foreign_host(self.args("grok", "session-end"), end, {}))
        for start in ("session_start new", "session_start load"):
            raw = json.dumps(LIVE_EVENTS[start])
            self.assertFalse(hook_cli.foreign_host(self.args("grok", "session-start"), raw, {}))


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

    def live_lines(self):
        """A turn as a live session wrote it: the prompt (split around the start hook's run), the
        model's reasoning, a message, `search_tool`, `use_tool` with MemoryKing's `remember`, and
        the closing message."""
        first = json.loads(text("user_message_chunk", "Remember for this project: the quokka "))
        first["params"]["update"]["_meta"] = {"modelId": "m", "promptIndex": 0}
        first["params"]["_meta"] = {"eventId": "e1", "agentTimestampMs": 1}
        return [
            json.dumps(first),
            hook_run("session_start"),
            hook_run("session_start", nested=False),
            text("user_message_chunk", "service listens on port 4917."),
            update(
                {
                    "sessionUpdate": "agent_thought_chunk",
                    "content": {"type": "text", "text": "PRIVATE reasoning"},
                }
            ),
            text("agent_message_chunk", "I'll save that."),
            tool_call("t1", "search_tool", {"query": "memoryking remember", "limit": 5}),
            tool_done("t1", "memoryking__remember: Save a decision"),
            tool_call(
                "t2",
                "use_tool",
                {"tool_name": "memoryking__remember", "tool_input": {"text": "INPUT the quokka"}},
            ),
            tool_done("t2", "Saved memory as obs_1."),
            hook_run("stop"),
            text("agent_message_chunk", "Saved: the quokka service listens on port 4917."),
        ]

    def test_a_live_turn_keeps_only_what_the_user_and_the_assistant_said(self):
        pieces, parsed = host_hooks._pieces("\n".join(self.live_lines()) + "\n")
        self.assertTrue(parsed)
        self.assertEqual(
            [
                "User: Remember for this project: the quokka service listens on port 4917.",
                "Assistant: I'll save that.",
                "Assistant: Saved: the quokka service listens on port 4917.",
            ],
            pieces,
        )
        joined = "\n".join(pieces)
        for hidden in ("PRIVATE", "INPUT", "hook_execution", "memoryking__remember", "obs_1"):
            self.assertNotIn(hidden, joined)

    def test_memoryking_s_own_tools_called_through_use_tool_are_not_third_party_text(self):
        said = (
            "the kestrel queue drains every ninety seconds and the amber latch opens every "
            "seventeen minutes as the operators set it last spring"
        )
        page = (
            "the violet spool rests for four hours after each batch and the night crew "
            "restarts it by hand when the alarm sounds"
        )
        lines = [
            text("user_message_chunk", "How often does the kestrel queue drain?"),
            tool_call("t1", "use_tool", {"tool_name": "memoryking__recall", "tool_input": {}}),
            tool_done("t1", "## Recalled\n- " + said),
            # As in the second live run: the model read its own draft back and pasted it.
            tool_call("t2", "read_file", {"path": "draft.md"}),
            tool_done("t2", page),
            text("agent_message_chunk", "From memory: " + said + ". From the page: " + page),
        ]
        data = ("\n".join(lines) + "\n").encode()
        self.assertEqual([page], host_hooks._results_of(data))
        window = host_hooks._Window(data, 0, b"")
        answer = window.cleaned[-1]
        self.assertIn(said, answer)  # what MemoryKing returned stays in the conversation
        self.assertNotIn(page, answer)  # another tool's text goes to the tool-output record
        self.assertEqual(
            [f"{host_hooks.QUOTED_PREFIX}the assistant: {page}"],
            [t.rstrip(".") for t in window.taken[-1]],
        )

    def test_only_memoryking_s_names_make_a_call_its_own(self):
        cases = [
            ({"title": "memoryking__recall", "kind": "other"}, "own"),
            ({"title": "use_tool", "rawInput": {"tool_name": "memoryking__fetch"}}, "own"),
            ({"title": "use_tool", "rawInput": {"tool_name": "other__memoryking__x"}}, "other"),
            ({"title": "use_tool", "rawInput": {"tool": "memoryking__recall"}}, "other"),
            ({"title": "fetch", "rawInput": {"tool_name": "memoryking__recall"}}, "other"),
            ({"title": "cat memoryking.json", "kind": "execute"}, "other"),
            ({"title": "read_file", "kind": "read"}, "other"),
            ({"title": "a.py", "kind": "edit"}, "edit"),
        ]
        for update_, expected in cases:
            found = host_hooks._acp_tool_kind({"sessionUpdate": "tool_call", **update_})
            self.assertEqual(expected, found, update_)

    def test_the_tail_replaces_secrets_in_a_turn(self):
        path = self.write(
            [text("user_message_chunk", "my key is sk-"), text("user_message_chunk", "A" * 30)]
        )
        tail, count = host_hooks._tail(path)
        self.assertEqual(1, count)
        self.assertNotIn("A" * 30, tail)


@unittest.skipUnless(os.name != "nt", "a shell script stands in for grok")
class InspectTests(unittest.TestCase):
    def test_the_released_version_is_reported_as_it_is(self):
        """`grok` 1.0.106 is the release of Grok Build 2.0 the live checks passed on: the doctor
        prints its version as given, compares it with nothing and warns about nothing."""
        from memoryking import hook_check

        report = {
            "projectTrusted": True,
            "hooks": [
                {
                    "event": event,
                    "target": "python -m memoryking hook x",
                    "source": {"type": "user"},
                }
                for event in ("session_start", "stop", "pre_compact", "session_end")
            ],
            "mcpServers": [{"name": "memoryking", "source": {"path": "/g/config.toml"}}],
        }
        with tempfile.TemporaryDirectory() as folder:
            grok = Path(folder) / "grok"
            grok.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = --version ]; then echo "grok 1.0.106 (f00dfeedf00d)"; exit 0; fi\n'
                f"cat <<'JSON'\n{json.dumps(report)}\nJSON\n"
            )
            grok.chmod(0o755)
            old = os.environ["PATH"]
            os.environ["PATH"] = folder + os.pathsep + old
            try:
                lines = hook_check.grok_inspect()
            finally:
                os.environ["PATH"] = old
        self.assertEqual(
            [
                "grok: grok 1.0.106 (f00dfeedf00d)",
                "grok loads MemoryKing hooks for: pre_compact, session_end, session_start, stop",
                "grok loads the memoryking MCP server from: /g/config.toml",
            ],
            lines,
        )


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

    def records(self, until=None, seconds=30.0):
        """(source, text) of each newest record of this folder's project, through the memory
        tools' `recent`; polled until `until` holds of them (the after-turn capture runs in the
        background)."""
        from memoryking import hook_check

        bridge = tomllib.loads((self.home / ".grok" / "config.toml").read_text())
        entry = bridge["mcp_servers"]["memoryking"]
        command = [entry["command"], *entry["args"]]
        deadline = time.monotonic() + seconds
        while True:
            old = os.getcwd()
            os.chdir(self.cwd)
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(self.env)
            try:
                listing = hook_check.bridge_call(command, "recent", {"limit": 20})
            finally:
                os.environ.clear()
                os.environ.update(saved)
                os.chdir(old)
            found = [
                (match.group(1), match.group(2))
                for match in re.finditer(r"^- \S+ \(([^;)]+)[^)]*\): (.*)$", listing, re.M)
            ]
            if until is None or until(found) or time.monotonic() > deadline:
                return found
            time.sleep(0.5)

    def test_a_live_shaped_session_resumed_and_compacted_stores_each_turn_once(self):
        session = "0190aaaa-bbbb-7ccc-8ddd-eeeeffff0001"
        folder = "%2F" + str(self.cwd)[1:].replace("/", "%2F")
        path = self.home / ".grok" / "sessions" / folder / session / "updates.jsonl"
        path.parent.mkdir(parents=True)
        recalled = (
            "the kestrel queue drains every ninety seconds and the amber latch opens every "
            "seventeen minutes as the operators set it"
        )

        def event(name, **more):
            body = {**LIVE_EVENTS[name], "sessionId": session, "session_id": session}
            body.update(cwd=str(self.cwd), workspaceRoot=str(self.cwd), **more)
            if "transcriptPath" in body:
                body.update(transcriptPath=str(path), transcript_path=str(path))
            return body

        def write(*lines):
            with path.open("a", encoding="utf-8") as handle:
                handle.write("".join(line + "\n" for line in lines))

        def run(hook, name, **more):
            done = self.hook(hook, event(name, **more))
            self.assertEqual(0, done.returncode, done.stderr)
            return done

        def said(found, source, words):
            return [text for kind, text in found if kind == source and words in text]

        # A new session: one turn, then the `Stop` it sends as it closes, and its end.
        run("SessionStart", "session_start new")
        write(
            text("user_message_chunk", "Note one: the quokka port is 4917."),
            hook_run("session_start"),
            update(
                {
                    "sessionUpdate": "agent_thought_chunk",
                    "content": {"type": "text", "text": "PRIVATE reasoning"},
                }
            ),
            tool_call("t1", "search_tool", {"query": "memoryking remember", "limit": 5}),
            tool_done("t1", "memoryking__remember: Save a decision"),
            tool_call("t2", "use_tool", {"tool_name": "memoryking__remember", "tool_input": {}}),
            tool_done("t2", "Saved memory as obs_1."),
            text("agent_message_chunk", "Saved one."),
        )
        last = {"lastAssistantMessage": "Saved one.", "last_assistant_message": "Saved one."}
        run("Stop", "stop end_turn", **last)
        self.records(lambda found: said(found, "grok-session", "Note one"))
        run("Stop", "stop shutdown")
        run("SessionEnd", "session_end")
        # Resumed (`source` `load`, with the transcript): a turn that repeats what MemoryKing's
        # recall returned, a compaction, one more turn, and the close.
        self.assertEqual("", run("SessionStart", "session_start load").stdout)
        write(
            text("user_message_chunk", "Note two: how often does the kestrel queue drain?"),
            tool_call("t3", "use_tool", {"tool_name": "memoryking__recall", "tool_input": {}}),
            tool_done("t3", "## Recalled\n- " + recalled),
            text("agent_message_chunk", "Recalled: " + recalled + "."),
        )
        answer = "Recalled: " + recalled + "."
        run("Stop", "stop end_turn", lastAssistantMessage=answer, last_assistant_message=answer)
        self.records(lambda found: said(found, "grok-session", "Note two"))
        run("PreCompact", "pre_compact")
        write(
            text("user_message_chunk", "Note three: the violet spool rests 4 hours."),
            text("agent_message_chunk", "Noted three."),
        )
        third = {"lastAssistantMessage": "Noted three.", "last_assistant_message": "Noted three."}
        run("Stop", "stop end_turn", **third)
        run("Stop", "stop shutdown")
        run("SessionEnd", "session_end")
        found = self.records(lambda found: said(found, "user-grok", "Note three"))
        for note in ("Note one", "Note two", "Note three"):
            self.assertEqual(1, len(said(found, "grok-session", note)), (note, found))
            self.assertEqual(1, len(said(found, "user-grok", note)), (note, found))
        self.assertIn("kestrel queue drains", said(found, "grok-session", "Note two")[0])
        self.assertEqual([], [text for kind, text in found if kind == "grok-tool"], found)
        everything = "\n".join(text for _, text in found)
        for hidden in ("PRIVATE", "obs_1", "Save a decision", "hook_execution"):
            self.assertNotIn(hidden, everything)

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
