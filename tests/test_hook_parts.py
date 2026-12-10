"""The save hooks keep a whole session, in parts, each turn once (roadmap P9-5).

Transcripts are written here in the shape Claude Code writes them, with invented sentences, and
replayed through the real hook code against a real local store."""

import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from memoryking import hook_cli, hook_cursor, hook_spool, hooks, host_hooks
from memoryking.adapters.local_ipc import Server
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.retrieval import Retrieval

SECRET = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"


def line(role, text):
    if role == "user":
        return {"type": "user", "message": {"role": "user", "content": text}}
    return {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def turn(n, width=600):
    """An invented turn: a marker that appears once in a transcript, then filler."""
    who = "user" if n % 2 == 0 else "assistant"
    body = f"Ledger entry {n:04d} about the kiln at Harrow Quay. " + "Slate and tin. " * (
        width // 15
    )
    return line(who, body)


class PartsCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-parts-")
        self.root = Path(self.temp.name)
        self.credential_file = LocalStore.initialize(self.root / "db", self.root / "ctl")
        self.store = LocalStore(self.root / "db", self.root / "ctl")
        self.server = Server(self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.where = {
            "socket": self.server.path,
            "credential": self.credential_file,
            "project": "demo",
        }
        self.transcript = self.root / "transcript.jsonl"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.store.close()
        self.temp.cleanup()

    def write(self, lines, mode="w"):
        with self.transcript.open(mode) as stream:
            for item in lines:
                stream.write(json.dumps(item) + "\n")

    def event(self, session="sess-one", **extra):
        return {
            "host": "claude",
            "session": session,
            "transcript": str(self.transcript),
            "trigger": "auto",
            **extra,
        }

    def stored(self, like="claude-%"):
        rows = self.store.db.execute(
            "SELECT * FROM observations WHERE source LIKE ? AND deleted=0 ORDER BY position",
            (like,),
        ).fetchall()
        retrieval = Retrieval(self.store)
        return [(r["source"], r["source_event"], retrieval._blob(r).decode("utf-8")) for r in rows]

    def conversation(self):
        return [t for s, _, t in self.stored() if s in {"claude-session", "claude-compact"}]

    def count(self, marker):
        return sum(text.count(marker) for text in self.conversation())

    def save(self, kind="session-end", **extra):
        return host_hooks.save(
            self.event(**extra.pop("event", {})), kind, **{**self.where, **extra}
        )


# What a host writes between the turns of a real session, as shapes with invented values: a
# snapshot of the prompt and the tools' schemas (a property is itself called `type`, and its
# value is an object), and a record of a request's shape.
SNAPSHOT = {
    "type": "attachment",
    "attachment": {
        "type": "prompt_snapshot",
        "systemPrompt": ["You are the harbour office's clerk and answer in one line."],
        "tools": [
            {
                "name": "lookup_sailing",
                "description": "Looks a sailing up in the timetable.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "description": "The kind of sailing."},
                        "content": {"type": "string"},
                    },
                },
            }
        ],
    },
}
REQUEST_SHAPE = {
    "type": "api-request-shape",
    "tools": [{"name": "lookup_sailing", "input_schema": {"properties": {"type": {"a": 1}}}}],
    "messages": [{"role": {"type": "user"}, "type": ["text"]}],
}


class HostRecordTests(PartsCase):
    """A transcript holds records that are not conversation. They are left out and never stop
    a capture: a hook that raised on one stored nothing of the whole session."""

    def lines(self):
        return [
            SNAPSHOT,
            {"type": "user", "message": {"role": "user", "content": "The ferry leaves at nine."}},
            REQUEST_SHAPE,
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Noted: the ferry leaves at nine."}],
                },
            },
            SNAPSHOT,
        ]

    def test_a_session_with_schema_records_is_stored_and_holds_only_what_was_said(self):
        self.write(self.lines())
        summary = self.save()
        self.assertTrue(summary["captured"], summary)
        said = "\n".join(self.conversation())
        self.assertIn("The ferry leaves at nine.", said)
        self.assertIn("Noted: the ferry leaves at nine.", said)
        for not_said in ("harbour office", "timetable", "kind of sailing", "lookup_sailing"):
            self.assertNotIn(not_said, said)
        self.assertEqual(1, self.count("Noted: the ferry leaves at nine."))
        again = self.save()  # and a second run still adds nothing
        self.assertFalse(again["captured"], again)

    def test_the_older_readers_leave_such_records_out_too(self):
        self.write(self.lines())
        tail = host_hooks.transcript_tail(self.transcript)
        self.assertIn("User: The ferry leaves at nine.", tail)
        self.assertNotIn("harbour office", tail)
        host_hooks.third_party_index(self.transcript)  # read to its end, nothing raised

    def test_a_record_the_reader_cannot_read_is_left_out_and_the_rest_is_kept(self):
        real = host_hooks._texts

        def texts(value, out, role=None):
            if isinstance(value, dict) and value.get("type") == "api-request-shape":
                raise TypeError("a shape this version does not know")
            return real(value, out, role)

        self.write(self.lines())
        with patch.object(host_hooks, "_texts", side_effect=texts):
            summary = self.save()
        self.assertTrue(summary["captured"], summary)
        self.assertEqual(1, self.count("Noted: the ferry leaves at nine."))


class WholeSessionTests(PartsCase):
    def test_a_session_far_longer_than_the_old_tail_is_stored_whole_in_parts_and_once(self):
        lines = [turn(n) for n in range(120)]  # about 80 KiB of conversation
        self.write(lines)
        first = self.save()
        self.assertTrue(first["captured"])
        self.assertGreater(first["parts"], 10)
        parts = self.conversation()
        self.assertEqual(len(parts), first["parts"])
        for n in range(120):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)
        # Parts end at turn boundaries and none is far above the part size.
        for text in parts:
            self.assertLessEqual(len(text), host_hooks.PART_CHARS + 700)
            self.assertTrue(text.startswith(("User: ", "Assistant: ")))
        # A second run on the same transcript adds nothing.
        before = len(self.stored("%"))
        again = self.save()
        self.assertFalse(again["captured"])
        self.assertEqual(again["reason"], "nothing_new")
        self.assertEqual(len(self.stored("%")), before)

    def test_a_pre_compaction_capture_then_a_session_end_store_each_turn_once(self):
        self.write([turn(n) for n in range(30)])
        compact = self.save("pre-compact")
        self.write([turn(n) for n in range(30, 55)], "a")
        ended = self.save("session-end")
        self.assertTrue(compact["captured"] and ended["captured"])
        self.assertEqual(ended["from"], compact["to"])
        for n in range(55):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)
        self.assertTrue(any(s == "claude-compact" for s, _, _ in self.stored()))
        self.assertTrue(any(s == "claude-session" for s, _, _ in self.stored()))

    def test_a_line_still_being_written_is_taken_by_the_next_run(self):
        self.write([turn(0), turn(1)])
        half = json.dumps(turn(2))
        with self.transcript.open("a") as stream:
            stream.write(half[:40])
        self.save()
        self.assertEqual(self.count("Ledger entry 0002 "), 0)
        with self.transcript.open("a") as stream:
            stream.write(half[40:] + "\n")
        self.save()
        self.assertEqual(self.count("Ledger entry 0002 "), 1)
        self.assertEqual(self.count("Ledger entry 0001 "), 1)

    def test_one_turn_longer_than_a_capture_is_cut_into_pieces_and_all_of_it_stays(self):
        words = " ".join(f"word{n:05d}" for n in range(9000))  # 90 KB, more than a capture holds
        self.write([line("user", "Start."), line("assistant", words), line("user", "Thanks.")])
        self.save()
        text = "\n".join(self.conversation())
        for n in (0, 4500, 8999):
            self.assertEqual(text.count(f"word{n:05d}"), 1)
        self.assertNotIn("[truncated]", text)
        self.assertGreater(len(self.conversation()), 7)

    def test_the_parts_have_a_key_of_their_own_and_none_is_the_old_kind(self):
        self.write([turn(n) for n in range(8)])
        self.save()
        keys = [k for s, k, _ in self.stored() if s == "claude-session"]
        self.assertTrue(keys)
        for key in keys:
            self.assertRegex(key, r"^hp-[0-9a-f]{16}-[0-9a-f]+-[0-9a-f]{12}$")
        self.assertEqual(len({k.split("-")[1] for k in keys}), 1)


class CursorTests(PartsCase):
    def test_a_transcript_rewritten_by_a_compaction_does_not_store_a_session_twice(self):
        self.write([turn(n) for n in range(40)])
        self.save("pre-compact")
        # The host rewrites the file: a summary replaces the first turns, the rest is kept.
        summary = line("user", "Summary of the earlier conversation: the kiln.")
        self.write([summary] + [turn(n) for n in range(25, 40)] + [turn(n) for n in range(40, 48)])
        ended = self.save("session-end")
        self.assertTrue(ended.get("rewritten"))
        for n in range(48):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_transcript_replaced_by_an_unrelated_one_is_captured_from_its_start(self):
        self.write([turn(n) for n in range(10)])
        self.save("pre-compact")
        self.write([line("user", "A different matter entirely, the harbour tide table.")])
        ended = self.save("session-end")
        self.assertTrue(ended["captured"])
        self.assertTrue(ended["rewritten"])
        self.assertEqual(self.count("harbour tide table"), 1)

    def test_a_lost_cursor_stores_nothing_twice_for_what_it_captures_again(self):
        self.write([turn(n) for n in range(30)])
        self.save()
        stored = len(self.stored())
        for path in (self.root / "ctl" / hook_cursor.DIRECTORY).glob("*.json"):
            path.unlink()
        self.save()
        self.assertEqual(len(self.stored()), stored)

    def test_two_sessions_have_their_own_cursors(self):
        self.write([turn(n) for n in range(6)])
        self.save(event={"session": "alpha"})
        again = self.save(event={"session": "beta"})
        self.assertTrue(again["captured"])  # beta's first capture: a keyed part of its own

    def test_without_a_place_for_a_cursor_the_hook_takes_the_newest_window(self):
        blocker = self.root / "ctl" / hook_cursor.DIRECTORY
        blocker.write_text("not a directory")
        self.write([turn(n) for n in range(10)])
        result = self.save()
        self.assertTrue(result["captured"])
        self.assertTrue(result["stateless"])
        self.assertEqual(self.save()["parts"], result["parts"])  # replays, nothing new stored
        self.assertEqual(self.count("Ledger entry 0003 "), 1)

    def test_two_hooks_of_one_session_at_once_store_each_turn_once(self):
        self.write([turn(n) for n in range(60)])
        results = []

        def run(kind):
            results.append(self.save(kind))

        threads = [threading.Thread(target=run, args=(k,)) for k in ("pre-compact", "session-end")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for n in range(60):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_lock_that_is_never_released_does_not_stop_a_capture_and_replays_cover_it(self):
        self.write([turn(n) for n in range(6)])
        cursor = hook_cursor.Cursor(
            self.root / "ctl" / hook_cursor.DIRECTORY,
            hook_cursor.session_key("claude", "sess-one", str(self.transcript)),
        )
        cursor.lock_file.touch()
        with patch.object(hook_cursor, "LOCK_WAIT", 0.2):
            started = time.monotonic()
            result = self.save()
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(result["captured"])


class DeadlineTests(PartsCase):
    def test_a_run_that_runs_out_of_time_stores_what_it_reached_and_the_next_run_goes_on(self):
        self.write([turn(n) for n in range(90)])
        clock = {"calls": 0}
        real = time.monotonic

        def monotonic():
            clock["calls"] += 1
            return real() + (0 if clock["calls"] < 40 else 10_000)

        with patch.object(host_hooks.time, "monotonic", monotonic):
            first = self.save(budget=60)
        self.assertTrue(first["captured"])
        self.assertGreater(first["remaining"], 0)
        stored = self.conversation()
        self.assertGreater(len(stored), 0)
        self.assertLess(self.count("Ledger entry 0089 "), 1)
        second = self.save()
        self.assertNotIn("remaining", second)
        for n in range(90):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_session_end_finished_by_later_runs_records_the_users_turns_once(self):
        # A run that stops early (here at its bound of parts; a busy machine stops it at its
        # deadline the same way) leaves the user's turns to the run that finishes the session,
        # which records them as one run that had the time would.
        self.write([turn(n, 200) for n in range(30)])
        with patch.object(host_hooks, "RUN_PARTS", 1):
            first = self.save()
            self.assertGreater(first["remaining"], 0)
            self.assertNotIn("user_observation", first)
            runs = 1
            while "remaining" in self.save():
                runs += 1
        self.assertGreater(runs, 1)
        users = [t for _, _, t in self.stored("user-claude")]
        self.assertEqual(len(users), 1)
        for n in range(30):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)
            self.assertEqual(users[0].count(f"Ledger entry {n:04d} "), 1 - n % 2, n)
        # The same transcript stored by one run, as another session: the same record.
        whole = self.save(event={"session": "sess-two"})
        self.assertNotIn("remaining", whole)
        self.assertEqual([t for _, _, t in self.stored("user-claude")], users * 2)

    def test_no_time_at_all_stores_nothing_and_loses_nothing(self):
        self.write([turn(n) for n in range(12)])
        first = self.save(budget=-1)
        self.assertFalse(first["captured"])
        self.save()
        for n in range(12):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_transcript_read_in_several_windows_is_stored_whole(self):
        self.write([turn(n) for n in range(40)])
        with patch.object(host_hooks, "RUN_BYTES", 5_000):
            result = self.save()
        self.assertTrue(result["captured"])
        for n in range(40):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_line_longer_than_a_window_is_read_whole(self):
        big = "Quarry log " + "granite and chalk. " * 700
        self.write(
            [
                line("user", "Begin."),
                line("assistant", big),
                line("user", "Closing stamp of the Tarn ledger."),
            ]
        )
        with patch.object(host_hooks, "RUN_BYTES", 4_000):
            self.save()
        self.assertEqual(self.count("Closing stamp of the Tarn ledger."), 1)
        self.assertEqual(self.count("Quarry log"), 1)

    def test_a_run_stores_at_most_so_many_parts_and_the_next_run_goes_on(self):
        self.write([turn(n) for n in range(50)])
        with patch.object(host_hooks, "RUN_PARTS", 4):
            first = self.save()
        self.assertEqual(first["parts"], 4)
        self.assertGreater(first["remaining"], 0)
        self.save()
        self.save()
        for n in range(50):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_store_with_a_full_queue_stops_the_run_and_the_next_one_goes_on(self):
        self.write([turn(n) for n in range(30)])
        real = host_hooks.hooks.capture
        calls = {"n": 0}

        def busy(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 4:
                raise host_hooks.LocalError("queue_full")
            return real(*args, **kwargs)

        with patch.object(host_hooks.hooks, "capture", busy):
            first = self.save()
        self.assertEqual(first["stopped"], "queue_full")
        self.assertGreater(first["remaining"], 0)
        self.save()
        for n in range(30):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_store_that_fails_halfway_leaves_the_cursor_after_the_last_stored_part(self):
        self.write([turn(n) for n in range(30)])
        real = host_hooks.hooks.capture
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 4:
                raise host_hooks.LocalError("capacity_exceeded")
            return real(*args, **kwargs)

        with patch.object(host_hooks.hooks, "capture", flaky):
            with self.assertRaises(host_hooks.LocalError):
                self.save()
        self.save()
        for n in range(30):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)


class SafetyTests(PartsCase):
    def test_a_secret_is_replaced_in_every_part_and_never_stored(self):
        lines = []
        for n in range(30):
            lines.append(turn(n))
        lines[7] = line("user", f"Use the key {SECRET} for the harbour office, entry 7.")
        lines[22] = line("assistant", f"The deploy token_value={SECRET} was set, entry 22.")
        self.write(lines)
        result = self.save()
        self.assertGreaterEqual(result["redacted"], 2)
        for _, _, text in self.stored():
            self.assertNotIn(SECRET, text)
        self.assertIn("redacted before capture", "\n".join(self.conversation()))

    def test_tool_inputs_are_never_read_and_successful_tool_results_never_stored(self):
        call = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "Bash",
                        "input": {"command": "echo INPUT-MARKER-SEVEN"},
                    }
                ],
            },
        }
        ok = {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "RESULT-MARKER-NINE"}
                ],
            },
        }
        bad = {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t2",
                        "is_error": True,
                        "content": "ERROR-MARKER-ELEVEN: no such cask",
                    }
                ],
            },
        }
        self.write([line("user", "Open the cask."), call, ok, bad, line("assistant", "Done.")])
        self.save()
        everything = "\n".join(t for _, _, t in self.stored("%"))
        self.assertNotIn("INPUT-MARKER-SEVEN", everything)
        self.assertNotIn("RESULT-MARKER-NINE", everything)
        tool = [t for s, _, t in self.stored() if s == "claude-tool"]
        self.assertEqual(len(tool), 1)
        self.assertIn("ERROR-MARKER-ELEVEN", tool[0])
        self.assertNotIn("ERROR-MARKER-ELEVEN", "\n".join(self.conversation()))

    def test_text_copied_from_a_tool_goes_to_the_third_party_record_in_every_part(self):
        copied = "The ferry table lists departures at dawn dusk and midnight from pier nine"
        call = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {}}],
            },
        }
        ok = {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "t1", "content": copied}],
            },
        }
        lines = [turn(n) for n in range(14)] + [call, ok]
        lines += [line("assistant", f"I read it: {copied}.")] + [turn(n) for n in range(20, 30)]
        self.write(lines)
        self.save()
        self.assertNotIn("dawn dusk and midnight", "\n".join(self.conversation()))
        tool = "\n".join(t for s, _, t in self.stored() if s == "claude-tool")
        self.assertIn("dawn dusk and midnight", tool)

    def test_the_users_own_turns_are_kept_once_and_only_the_new_ones_each_run(self):
        self.write([turn(n) for n in range(10)])
        first = self.save("pre-compact")
        self.write([turn(n) for n in range(10, 20)], "a")
        second = self.save("session-end")
        users = [t for _, _, t in self.stored("user-claude")]
        self.assertEqual(len(users), 2)
        for n in range(0, 20, 2):
            self.assertEqual(sum(t.count(f"Ledger entry {n:04d} ") for t in users), 1, n)
        for n in range(1, 20, 2):
            self.assertEqual(sum(t.count(f"Ledger entry {n:04d} ") for t in users), 0, n)
        self.assertIn("user_observation", first)
        self.assertIn("user_observation", second)

    def test_a_preference_is_captured_once_across_runs(self):
        self.write(
            [
                line("assistant", "Should the changelog use dotted dates from now on?"),
                line("user", "Yes, always use dotted dates in every project I work on."),
            ]
        )
        self.save("pre-compact")
        self.write([turn(n) for n in range(6)], "a")
        self.save("session-end")
        said = [t for s, _, t in self.stored("user-claude%") if "preference" in s]
        self.assertLessEqual(len(said), 2)


class BriefingTests(PartsCase):
    def test_the_start_briefing_shows_how_the_last_session_ended_across_its_parts(self):
        lines = [turn(n, 200) for n in range(40)]
        lines.append(line("assistant", "FINAL-CONCLUSION: the kiln door must stay shut."))
        self.write(lines)
        self.save()
        packet = host_hooks.session_start(self.event(), **self.where)
        self.assertIn("FINAL-CONCLUSION", packet)
        self.assertIn("Ledger entry 0039", packet)  # more than the last short part

    def test_the_prompt_hook_finds_a_turn_in_the_middle_part_of_a_long_session(self):
        lines = [turn(n, 400) for n in range(60)]
        lines[31] = line(
            "assistant", "The saltpetre barrel in the Marlow cellar holds twelve kilograms."
        )
        self.write(lines)
        self.save()
        text = host_hooks.prompt(
            {"host": "claude", "prompt": "How much saltpetre is in the Marlow cellar barrel?"},
            floor=0,
            deadline=30.0,
            **self.where,
        )
        self.assertIn("twelve kilograms", text)
        self.assertEqual(text.count("twelve kilograms"), 1)


class RemainderTests(PartsCase):
    def test_a_session_end_that_ran_out_of_time_hands_the_rest_to_a_worker_that_stores_it(self):
        self.write([turn(n) for n in range(40)])
        argv = [
            "hook",
            "session-end",
            "--host",
            "claude",
            "--socket",
            str(self.where["socket"]),
            "--credential",
            str(self.credential_file),
            "--project",
            "demo",
        ]
        raw = json.dumps(
            {
                "session_id": "sess-one",
                "transcript_path": str(self.transcript),
                "hook_event_name": "SessionEnd",
                "prompt_id": "p",
                "cwd": str(self.root),
            }
        )
        with (
            patch.object(host_hooks, "SESSION_END_SECONDS", -1),
            patch.object(hook_spool, "_worker") as worker,
            patch("sys.stdin", io.StringIO(raw)),
        ):
            self.assertEqual(0, hook_cli.main(argv))
        self.assertEqual(1, worker.call_count)  # the host's deadline does not decide
        self.assertEqual(0, len(self.conversation()))
        records = sorted((self.root / "ctl" / hook_spool.DIRECTORY).glob("*.json"))
        self.assertEqual(1, len(records))
        # What the worker does: the same capture, from the cursor, with no host deadline.
        self.assertEqual(0, hook_cli.main([*argv, "--spool", str(records[0])]))
        for n in range(40):
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)
        self.assertEqual([], sorted((self.root / "ctl" / hook_spool.DIRECTORY).glob("*.json")))


class RelayShapeTests(PartsCase):
    def test_a_credential_that_is_not_a_path_keeps_its_cursor_in_the_state_directory(self):
        where = hook_cursor.directory(object(), {"XDG_STATE_HOME": str(self.root / "state")})
        self.assertEqual(where, self.root / "state" / "memoryking" / hook_cursor.DIRECTORY)
        windows = hook_cursor.directory(None, {"LOCALAPPDATA": str(self.root / "local")})
        self.assertEqual(windows, self.root / "local" / "MemoryKing" / hook_cursor.DIRECTORY)


def said(role, text):
    """One line of the transcript Grok Build keeps (an Agent Client Protocol update)."""
    update = {"sessionUpdate": f"{role}_message_chunk", "content": {"type": "text", "text": text}}
    return {"method": "session/update", "params": {"sessionId": "s", "update": update}}


class RecallOnceTests(PartsCase):
    """A text recall shows a record once. The hooks store the user's turns on their own and again
    inside the session's part, and a briefing folds the first into the second; the turns beside
    what a briefing shows must not bring the folded record back as an item of its own."""

    def session(self, name, asked, answered):
        self.transcript = self.root / f"{name}.jsonl"
        self.write([said("user", asked), said("agent", answered)])
        done = self.save(event={"host": "grok", "session": name})
        return done["observation"], done["user_observation"]

    def test_the_users_turns_folded_into_their_session_are_not_listed_beside_another_turn(self):
        part, mine = self.session(
            "one",
            "Note that the quokka port is 7311 on the staging gateway host.",
            "Saved: the quokka port is 7311.",
        )
        # A second session in the same project. Its user's turn is too short to be compared
        # (under eight distinct words), so it is shown beside its part, and the first session's
        # record of the user's turns is the turn before it: same source, minutes apart.
        later_part, later_mine = self.session(
            "two", "The quokka port?", "The quokka port is 7311, as you noted."
        )
        sources = dict(
            self.store.db.execute("SELECT id,source FROM observations WHERE deleted=0").fetchall()
        )
        self.assertEqual("grok-session", sources[part])
        self.assertEqual("user-grok", sources[mine])
        packet = hooks.recall("quokka port", **self.where)
        shown = [source["id"] for source in packet["sources"]]
        self.assertEqual(len(shown), len(set(shown)))
        self.assertEqual({part, later_part, later_mine}, set(shown))
        self.assertIn(f"also recorded in {mine}", packet["text"])
        self.assertEqual(1, packet["text"].count(mine))  # named once, never an item of its own
        self.assertEqual(1, packet["text"].count("User: Note that the quokka port"))
        diagnostics, dependencies = self.store.db.execute(
            "SELECT diagnostics,dependencies FROM rendered_artifacts WHERE id=?",
            (packet["receipt"],),
        ).fetchone()
        stage = next(
            t for t in json.loads(diagnostics)["trace"] if t["stage"] == "one_answer_per_fact"
        )
        self.assertEqual(1, stage["contained_collapsed"])
        self.assertEqual(1, stage["neighbours_not_repeated"])
        # The folded record is still what the briefing depends on.
        self.assertIn({"kind": "observation", "id": mine}, json.loads(dependencies))


class CursorFileTests(unittest.TestCase):
    def test_a_damaged_cursor_is_ignored_and_pruning_removes_only_old_files(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            where = Path(temp) / "cursors"
            cursor = hook_cursor.Cursor(where, "k" * 32)
            cursor.file.write_text("{not json")
            self.assertEqual(cursor.load(), {})
            cursor.file.write_text(json.dumps({"v": 1, "offset": "x", "anchor": "", "tail": []}))
            self.assertEqual(cursor.load(), {})
            old = where / "old.json"
            old.write_text("{}")
            past = time.time() - 200 * 86_400
            os.utime(old, (past, past))
            cursor.prune()
            self.assertFalse(old.exists())
            self.assertTrue(cursor.file.exists())


class SplitTests(unittest.TestCase):
    def test_parts_split_at_turn_boundaries_and_keep_every_character(self):
        turns = [f"User: turn {n} " + "x" * 300 for n in range(20)]
        parts = host_hooks.split_parts(turns, 1000)
        self.assertTrue(all(len(p) <= 1000 for p in parts))
        self.assertEqual("\n\n".join(parts), "\n\n".join(turns))
        for part in parts:
            self.assertTrue(part.startswith("User: turn "))

    def test_a_turn_longer_than_the_size_is_a_part_of_its_own_and_a_huge_one_is_cut(self):
        turns = ["User: short", "User: " + "a" * 2500, "User: tail", "User: " + "b " * 3000]
        parts = host_hooks.split_parts(turns, 1000, 4000)
        self.assertIn("User: short", parts)
        self.assertIn("User: " + "a" * 2500, parts)
        self.assertEqual(re.sub(r"\s", "", "".join(parts)), re.sub(r"\s", "", "".join(turns)))
        self.assertTrue(all(len(p) <= 4000 for p in parts))


if __name__ == "__main__":
    unittest.main()
