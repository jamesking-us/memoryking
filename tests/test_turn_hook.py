"""The after-turn hook saves a session as it goes, each turn once (roadmap P10-1).

Transcripts are written here in the shape Claude Code writes them, with invented sentences, and
replayed through the real hook code against a real local store, one turn at a time."""

import io
import json
import threading
import time
from pathlib import Path
from unittest.mock import patch

from test_hook_parts import SECRET, PartsCase, line, turn

from memoryking import hook_cli, hook_cursor, hook_spool, host_hooks
from memoryking.adapters.user_scope import UserScope


class Killed(BaseException):
    """What a hook killed by its host looks like to the code it was running: it stops there."""


class TurnCase(PartsCase):
    def end(self):
        """Where the turn that is finishing ends: the transcript's size."""
        return self.transcript.stat().st_size

    def turn(self, **extra):
        return self.save("turn", limit=self.end(), **extra)

    def exchange(self, n, width=600):
        """User turn n and the assistant's answer n + 1, appended, then the after-turn hook."""
        self.write([turn(n, width), turn(n + 1, width)], "a" if self.transcript.exists() else "w")
        return self.turn()

    def users(self):
        return [t for _, _, t in self.stored("user-claude")]

    def assert_once(self, numbers):
        for n in numbers:
            self.assertEqual(self.count(f"Ledger entry {n:04d} "), 1, n)


class AsItGoesTests(TurnCase):
    def test_a_session_killed_without_a_session_end_has_every_finished_turn(self):
        for n in range(0, 40, 2):
            result = self.exchange(n)
            self.assertTrue(result["captured"], n)
            self.assertEqual(result["source"], "claude-session")
            self.assert_once(range(n + 2))  # at every moment, every finished turn
        # No session end ever runs: nothing more is needed.
        self.assert_once(range(40))

    def test_a_turn_stores_no_record_of_the_users_turns_and_the_session_end_stores_one(self):
        for n in range(0, 12, 2):
            result = self.exchange(n)
            self.assertNotIn("user_observation", result)
            self.assertNotIn("checkpoint", result)
        self.assertEqual(self.users(), [])
        ended = self.save("session-end", task="kiln-work")
        self.assertFalse(ended["captured"])  # every turn is in the store already
        self.assertIn("user_observation", ended)
        (users,) = self.users()
        for n in range(0, 12, 2):
            self.assertEqual(users.count(f"Ledger entry {n:04d} "), 1, n)
        for n in range(1, 12, 2):
            self.assertNotIn(f"Ledger entry {n:04d} ", users)
        self.assert_once(range(12))
        again = self.save("session-end")  # replayed by the host: nothing more
        self.assertNotIn("user_observation", again)
        self.assertEqual(len(self.users()), 1)

    def test_a_turn_still_being_written_is_left_for_a_later_capture(self):
        self.write([turn(0), turn(1)])
        finished = self.end()
        self.write(
            [turn(2), line("assistant", "Working through ledger entry 0003, half done")], "a"
        )
        self.save("turn", limit=finished)
        self.assert_once([0, 1])
        self.assertEqual(self.count("Ledger entry 0002 "), 0)
        self.assertEqual(self.count("half done"), 0)
        self.write([turn(3)], "a")
        self.turn()
        self.assert_once([0, 1, 2, 3])
        self.assertEqual(self.count("half done"), 1)

    def test_a_turn_hook_with_nothing_new_stores_nothing(self):
        self.exchange(0)
        before = len(self.stored("%"))
        again = self.turn()
        self.assertFalse(again["captured"])
        self.assertEqual(again["reason"], "nothing_new")
        self.assertEqual(len(self.stored("%")), before)

    def test_without_a_place_for_a_cursor_a_turn_stores_nothing(self):
        (self.root / "ctl" / hook_cursor.DIRECTORY).write_text("not a directory")
        self.write([turn(0), turn(1)])
        result = self.turn()
        self.assertEqual(result, {"captured": False, "reason": "no_cursor"})
        self.assertEqual(self.stored("%"), [])
        self.assertTrue(self.save("session-end")["captured"])  # the session end still does

    def test_the_last_message_is_not_stored_twice_by_a_session_end_after_the_turns(self):
        self.write([line("user", "Close the sluice."), line("assistant", "The sluice is shut.")])
        self.turn()
        ended = self.save("session-end", event={"last_message": "The sluice is shut."})
        self.assertFalse(ended["captured"])
        self.assertEqual(self.count("The sluice is shut."), 1)


class OnceTests(TurnCase):
    def test_a_turn_hook_and_a_session_end_at_the_same_moment_store_each_turn_once(self):
        for n in range(0, 20, 2):
            self.exchange(n, 200)
        self.write([turn(n, 200) for n in range(20, 60)], "a")
        results = []

        def run(kind):
            results.append(self.save(kind, limit=self.end() if kind == "turn" else None))

        threads = [threading.Thread(target=run, args=(k,)) for k in ("turn", "session-end")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assert_once(range(60))
        users = self.users()
        self.assertEqual(len(users), 1)
        for n in range(0, 60, 2):
            self.assertEqual(users[0].count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_turn_hook_killed_mid_run_loses_nothing_and_stores_nothing_twice(self):
        self.exchange(0)
        self.write([turn(n) for n in range(2, 40)], "a")
        real = host_hooks.hooks.capture
        calls = {"n": 0}

        def dies(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 4:
                raise Killed()
            return real(*args, **kwargs)

        with patch.object(host_hooks.hooks, "capture", dies), self.assertRaises(Killed):
            self.turn()
        stored = self.conversation()
        self.assertGreater(len(stored), 1)
        # The lock a killed hook leaves is taken over once it is stale; here, at once.
        with patch.object(hook_cursor, "LOCK_WAIT", 0.1):
            self.turn()
            self.save("session-end")
        self.assert_once(range(40))

    def test_a_turn_out_of_time_stores_what_it_reached_and_the_next_capture_goes_on(self):
        self.write([turn(n) for n in range(30)])
        first = self.turn(budget=-1)
        self.assertFalse(first["captured"])
        self.assertGreater(first["remaining"], 0)
        self.exchange(30)
        self.assert_once(range(32))

    def test_a_compaction_that_rewrites_the_transcript_between_two_turns(self):
        for n in range(0, 30, 2):
            self.exchange(n, 200)
        self.save("pre-compact")
        # The host rewrites the file: a summary replaces the first turns, the rest is kept.
        summary = line("user", "Summary of the earlier conversation: the kiln.")
        self.write([summary] + [turn(n, 200) for n in range(20, 30)])
        result = self.exchange(30, 200)
        self.assertTrue(result.get("rewritten"))
        self.exchange(32, 200)
        self.save("session-end")
        self.assert_once(range(34))
        # The user's turns: before the compaction in one record, after it in another, once.
        users = "\n".join(self.users())
        for n in range(0, 34, 2):
            self.assertEqual(users.count(f"Ledger entry {n:04d} "), 1, n)

    def test_a_session_resumed_later_stores_only_what_was_said_after(self):
        for n in range(0, 10, 2):
            self.exchange(n)
        self.save("session-end")
        stored = len(self.stored("%"))
        # Days later the session is resumed: the host appends to the same transcript.
        for n in range(10, 16, 2):
            self.exchange(n)
        self.assertGreater(len(self.stored("%")), stored)
        self.save("session-end")
        self.assert_once(range(16))
        first, second = self.users()
        self.assertIn("Ledger entry 0008 ", first)
        self.assertNotIn("Ledger entry 0010 ", first)
        self.assertIn("Ledger entry 0010 ", second)
        self.assertNotIn("Ledger entry 0008 ", second)

    def test_a_cursor_written_before_the_turn_hook_existed_still_reads_the_same(self):
        self.write([turn(n) for n in range(10)])
        self.save("pre-compact")
        cursor = hook_cursor.Cursor(
            self.root / "ctl" / hook_cursor.DIRECTORY,
            hook_cursor.session_key("claude", "sess-one", str(self.transcript)),
        )
        body = json.loads(cursor.file.read_text())
        body.pop("users", None)  # the cursor as 0.5.0 wrote it
        cursor.file.write_text(json.dumps(body))
        for n in range(10, 16, 2):
            self.exchange(n)
        self.save("session-end")
        self.assert_once(range(16))
        users = "\n".join(self.users())
        for n in range(0, 16, 2):
            self.assertEqual(users.count(f"Ledger entry {n:04d} "), 1, n)


class PreferenceTests(TurnCase):
    def setUp(self):
        super().setUp()
        owner = self.credential_file.read_text().strip()
        token = self.store.grant(owner, "agent", "demo", ["capture", "read"], for_user="@self")
        agent = self.root / "agent.credential"
        agent.write_text(token)
        agent.chmod(0o600)
        self.where = {**self.where, "credential": agent}

    def test_a_preference_said_mid_session_is_kept_once_at_the_end_and_not_on_each_turn(self):
        said = "Whatever the project, I like dates written as 2026-01-31."
        self.write([line("user", said), line("assistant", "Noted.")])
        for n in range(2, 10, 2):
            result = self.exchange(n) if n > 2 else self.turn()
            self.assertNotIn("user_preferences", result)
        self.exchange(10)
        self.assertEqual(self.users(), [])
        ended = self.save("session-end")
        self.assertEqual(ended["user_preferences"], 1)
        again = self.save("session-end")
        self.assertNotIn("user_preferences", again)  # nothing new of the user's: nothing read
        self.assertEqual(sum(t.count("2026-01-31") for t in self.users()), 1)
        self.assertEqual(self.kept(), 1)
        # Said again later in the same session: the same record, not a second one.
        self.write([line("user", said), line("assistant", "Still noted.")], "a")
        self.turn()
        self.save("session-end")
        self.assertEqual(self.kept(), 1)

    def test_a_proposal_accepted_in_the_next_turn_is_kept_across_turn_captures(self):
        self.write(
            [
                line("user", "Which time zone do the stored times use?"),
                line(
                    "assistant",
                    "We settled your standing preference for every project, not only this "
                    "one: UTC for every stored time.",
                ),
            ]
        )
        self.turn()  # the proposal is stored with its turn
        self.write([line("user", "Correct, keep it that way."), line("assistant", "Done.")], "a")
        self.turn()  # the acceptance with the next one
        ended = self.save("session-end")
        self.assertEqual(ended["user_preferences"], 1)
        self.assertEqual(self.kept(), 1)

    def kept(self):
        owner = self.credential_file.read_text().strip()
        return UserScope(self.store).execute(owner, {"action": "show"})["observations"]


class SafetyTests(TurnCase):
    def test_a_turn_capture_scrubs_secrets_and_keeps_tool_output_apart(self):
        call = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "Bash",
                        "input": {"command": "INPUT-7"},
                    }
                ],
            },
        }
        copied = "The ferry table lists departures at dawn dusk and midnight from pier nine"
        ok = {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "t1", "content": copied}],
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
        self.write([line("user", f"Use the key {SECRET} for the harbour office."), call, ok, bad])
        self.write([line("assistant", f"I read it: {copied}.")], "a")
        result = self.turn()
        self.assertGreaterEqual(result["redacted"], 1)
        everything = "\n".join(t for _, _, t in self.stored("%"))
        self.assertNotIn(SECRET, everything)
        self.assertNotIn("INPUT-7", everything)
        conversation = "\n".join(self.conversation())
        self.assertNotIn("ERROR-MARKER-ELEVEN", conversation)
        self.assertNotIn("dawn dusk and midnight", conversation)
        tool = "\n".join(t for s, _, t in self.stored() if s == "claude-tool")
        self.assertIn("ERROR-MARKER-ELEVEN", tool)
        self.assertIn("dawn dusk and midnight", tool)
        self.save("session-end")
        self.assertEqual(len([s for s, _, _ in self.stored() if s == "claude-tool"]), 1)


class HookCommandTests(TurnCase):
    def argv(self, *extra):
        return [
            "hook",
            "turn",
            "--host",
            "claude",
            "--socket",
            str(self.where["socket"]),
            "--credential",
            str(self.credential_file),
            "--project",
            "demo",
            *extra,
        ]

    def stop_event(self, message):
        return json.dumps(
            {
                "session_id": "sess-one",
                "transcript_path": str(self.transcript),
                "hook_event_name": "Stop",
                "cwd": str(self.root),
                "prompt_id": "p",
                "stop_hook_active": False,
                "last_assistant_message": message,
                "background_tasks": [{"id": "x", "description": "d" * 5000}],
            }
        )

    def test_the_hook_hands_the_turn_to_a_worker_that_waits_for_the_last_message(self):
        self.write([line("user", "Where is the spare key to the boathouse?")])
        raw = self.stop_event("Under the third flowerpot by the boathouse door.")
        with patch.object(hook_spool, "_worker") as worker, patch("sys.stdin", io.StringIO(raw)):
            started = time.monotonic()
            self.assertEqual(0, hook_cli.main(self.argv()))
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(1, worker.call_count)
        self.assertEqual([], self.stored("%"))
        (record,) = sorted((self.root / "ctl" / hook_spool.DIRECTORY).glob("*.json"))
        body = json.loads(record.read_text())
        event = json.loads(body["event"])
        self.assertNotIn("background_tasks", event)  # only what the capture needs is kept
        self.assertEqual(event["session_id"], "sess-one")

        # The host writes the turn's last message after the hook started.
        def late():
            time.sleep(0.4)
            self.write([line("assistant", "Under the third flowerpot by the boathouse door.")], "a")

        writer = threading.Thread(target=late)
        writer.start()
        self.assertEqual(0, hook_cli.main([*self.argv(), "--spool", str(record)]))
        writer.join()
        self.assertEqual(self.count("third flowerpot"), 1)
        self.assertEqual(self.count("spare key to the boathouse"), 1)
        self.assertFalse(record.exists())

    def test_a_worker_started_again_reads_no_turn_begun_since(self):
        self.write([line("user", "Name the tide gauge."), line("assistant", "It is Gauge Nine.")])
        raw = self.stop_event("It is Gauge Nine.")
        with patch.object(hook_spool, "_worker"), patch("sys.stdin", io.StringIO(raw)):
            hook_cli.main(self.argv())
        (record,) = sorted((self.root / "ctl" / hook_spool.DIRECTORY).glob("*.json"))
        body = json.loads(record.read_text())
        body["limit"] = self.end()  # what a first worker wrote down before it was killed
        record.write_text(json.dumps(body))
        record.chmod(0o600)
        self.write([line("user", "Now the next question, still being answered")], "a")
        self.assertEqual(0, hook_cli.main([*self.argv(), "--spool", str(record)]))
        self.assertEqual(self.count("Gauge Nine"), 1)
        self.assertEqual(self.count("still being answered"), 0)

    def test_the_hook_never_exits_with_the_code_that_keeps_a_turn_going(self):
        for argv in (
            [*self.argv(), "--no-such-flag"],
            ["hook", "turn", "--host", "claude", "--per-folder", "--project", "demo"],
        ):
            with patch("sys.stdin", io.StringIO(self.stop_event("Done."))):
                self.assertNotEqual(2, hook_cli.main(argv), argv)

    def test_the_environment_turns_the_hook_off_for_one_session(self):
        self.write([turn(0), turn(1)])
        with (
            patch.dict("os.environ", {"MEMORYKING_TURN_HOOK": "off"}),
            patch.object(hook_spool, "_worker") as worker,
            patch("sys.stdin", io.StringIO(self.stop_event("x"))),
        ):
            self.assertEqual(0, hook_cli.main(self.argv()))
        worker.assert_not_called()
        self.assertFalse((self.root / "ctl" / hook_spool.DIRECTORY).exists())
        self.assertTrue(hook_cli.turn_wanted({}))
        for value in ("0", "off", "false", "no", " OFF "):
            self.assertFalse(hook_cli.turn_wanted({"MEMORYKING_TURN_HOOK": value}))

    def test_where_it_cannot_hand_off_the_hook_captures_inside_its_bound(self):
        self.write([turn(n) for n in range(6)])
        with (
            patch.object(hook_spool, "eligible", return_value=False),
            patch("sys.stdin", io.StringIO(self.stop_event(""))),
        ):
            started = time.monotonic()
            self.assertEqual(0, hook_cli.main(self.argv()))
        self.assertLess(time.monotonic() - started, host_hooks.TURN_SECONDS + 2)
        self.assert_once(range(6))


class ShapeTests(TurnCase):
    def test_records_per_session_with_a_capture_after_each_turn(self):
        """Turns of about 1,300 characters: a part each, as at a session end; the user's turns
        in one record, as at a session end."""
        for n in range(0, 20, 2):
            self.exchange(n, 1300)
        self.save("session-end")
        turned = len(self.conversation()) + len(self.users())
        # The same session captured once at its end.
        self.transcript = Path(str(self.transcript) + ".end")
        self.write([turn(n, 1300) for n in range(20)])
        before = len(self.stored("%"))
        self.save("session-end", event={"session": "sess-end"})
        once = len(self.stored("%")) - before
        self.assertEqual(turned, once)
