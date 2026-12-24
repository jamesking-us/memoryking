"""What a script may count on from the command line: whole option names, and one JSON object."""

import argparse
import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from memoryking import __main__, hook_check, hook_cli, relay, shared
from memoryking.adapters import stdio
from memoryking.setup_existing import bridge_options


def parsers(parser, name):
    """The parser and every subcommand's, with the words that reach each."""
    yield name, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for word, child in action.choices.items():
                yield from parsers(child, f"{name} {word}")


class WholeNameTests(unittest.TestCase):
    def test_no_command_takes_part_of_an_options_name(self):
        for name, build in (
            ("memoryking", __main__.build_parser),
            ("memoryking-hook", hook_cli.build_parser),
            ("memoryking mcp", stdio.build_parser),
            ("memoryking relay", relay.build_parser),
            ("memoryking-shared", shared.parser),
        ):
            for words, parser in parsers(build(), name):
                self.assertFalse(parser.allow_abbrev, words)

    def test_a_shortened_option_is_refused_and_the_whole_one_is_taken(self):
        words = ["recall", "--query", "x", "--project", "demo"]
        self.assertEqual("demo", __main__.build_parser().parse_args(words).project)
        with (
            contextlib.redirect_stderr(io.StringIO()) as said,
            self.assertRaises(SystemExit) as end,
        ):
            __main__.build_parser().parse_args(["recall", "--query", "x", "--proj", "demo"])
        self.assertEqual(2, end.exception.code)
        self.assertIn("--proj", said.getvalue())

    def test_setup_still_reads_a_shortened_option_in_an_entry_written_by_hand(self):
        found = bridge_options("memoryking", ["mcp", "--store-prof", "work", "--proj", "demo"])
        self.assertEqual(("work", "demo"), (found.store_profile, found.project))


class HostDoctorJsonTests(unittest.TestCase):
    def test_the_printed_lines_become_checks_with_a_level_a_name_and_a_detail(self):
        checks, step = hook_check.as_checks(
            [
                "hooks in /h/settings.json: prompt, session-start",
                "pass no shell (command plus args): SessionStart: 80 ms",
                "FAIL no shell (command plus args): SessionEnd: 90 ms | error: denied",
                "skip: SessionStart: not installed",
                "FAIL store: the memory tools use /a but the hooks use /b: memory is split in two",
                "WARN review: not yet reviewed in Codex",
                "MCP bridge: not found",
                "hooks replay: FAIL",
                "next step: memoryking setup codex",
            ]
        )
        self.assertEqual("memoryking setup codex", step)
        self.assertEqual(
            ["ok", "ok", "fail", "skip", "fail", "warn", "fail", "fail"],
            [check["level"] for check in checks],
        )
        self.assertEqual("store", checks[4]["name"])
        self.assertEqual("review", checks[5]["name"])
        self.assertEqual("hooks in /h/settings.json: prompt, session-start", checks[0]["detail"])

    def windows(self, report, code=0):
        """`doctor --json` where the store is behind a relay, with that side played here."""
        hook = ["memoryking", "--relay", "wsl:U", "--relay-profile", "p-agent", "hook", "x"]
        asked = []

        def quiet(command):
            asked.append(command)
            return SimpleNamespace(stdout=report, returncode=code)

        endpoint = SimpleNamespace(close=lambda: None)
        args = SimpleNamespace(json=True, replay_hooks=False, host=None)
        with (
            mock.patch.object(hook_check, "settings_files", return_value=["settings.json"]),
            mock.patch.object(hook_check, "commands", return_value={"prompt": hook}),
            mock.patch("memoryking.relay_client.connect", return_value=(endpoint, None)),
            mock.patch.object(hook_check, "relay_store", return_value=[]),
            mock.patch.object(hook_check, "folder_line", return_value="project: one per folder"),
            mock.patch("memoryking.setup_windows.on_store_side", side_effect=lambda *a: list(a)),
            mock.patch("memoryking.setup_windows.quiet", side_effect=quiet),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            status = hook_check.doctor(args)
        return status, json.loads(out.getvalue()), asked

    def test_on_windows_the_store_sides_own_checks_are_kept_whole(self):
        theirs = {"passed": True, "checks": [{"level": "ok", "name": "store", "detail": "fine"}]}
        status, report, asked = self.windows(json.dumps(theirs).encode())
        self.assertEqual(0, status)
        self.assertTrue(report["passed"])
        self.assertEqual(theirs, report["store_side"])
        self.assertEqual("--json", asked[0][-1])

    def test_a_store_side_that_answers_no_json_is_said_and_its_failure_kept(self):
        status, report, _ = self.windows(b"usage: memoryking", 2)
        self.assertEqual(1, status)
        self.assertFalse(report["passed"])
        self.assertNotIn("store_side", report)
        self.assertIn(
            ("warn", "store-side checks"),
            [(check["level"], check["name"]) for check in report["checks"]],
        )


if __name__ == "__main__":
    unittest.main()
