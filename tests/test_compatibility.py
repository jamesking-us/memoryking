"""The compatibility statement (docs/reference.md): the stable surfaces against their
committed baseline, and the commands earlier releases wrote into host files."""

from __future__ import annotations

import argparse
import copy
import json
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from memoryking import __main__, __version__, hook_cli  # noqa: E402
from memoryking.adapters import platform_support, stdio  # noqa: E402
from tools import compatibility, host_commands  # noqa: E402

HOST_COMMANDS = ROOT / "tests/fixtures/compatibility/host_commands.json"
REFERENCE = ROOT / "docs/reference.md"


@unittest.skipUnless(platform_support.LOCAL_STORE_SUPPORTED, "opens a local store")
class BaselineTests(unittest.TestCase):
    """Nothing stable was removed, renamed, retyped or newly required."""

    def test_the_stable_surfaces_hold_everything_the_baseline_records(self) -> None:
        problems = compatibility.compare(compatibility.load(), compatibility.surfaces(hidden=True))
        self.assertEqual(
            problems,
            [],
            "\nThis breaks what docs/reference.md (Compatibility) promises. Keep the old form "
            "working, or, for a break the statement allows, run `python tools/compatibility.py "
            "--update --allow-incompatible` and say so in CHANGELOG.md.",
        )

    def test_the_baseline_was_recorded_for_this_release(self) -> None:
        self.assertEqual(
            compatibility.load()["release"],
            __version__,
            "\nRun `python tools/compatibility.py --update` in the release commit, so that what "
            "this release adds is held from now on.",
        )


class ComparisonTests(unittest.TestCase):
    """The comparison finds each kind of break and lets additions pass."""

    def setUp(self) -> None:
        self.old = compatibility.load()
        self.new = copy.deepcopy(self.old)

    def problems(self) -> list[str]:
        return compatibility.compare(self.old, self.new)

    def one(self, *parts: str) -> None:
        found = self.problems()
        self.assertEqual(len(found), 1, found)
        for part in parts:
            self.assertIn(part, found[0])

    def command(self, name: str) -> dict:
        return self.new["programs"]["memoryking"]["commands"][name]

    def tool(self, name: str) -> dict:
        return self.new["tools"]["lean"][name]

    def test_the_same_surfaces_have_no_problem(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_additions_pass(self) -> None:
        plain = {"takes": 1, "repeats": False, "required": False, "choices": None, "number": False}
        self.command("recall")["options"]["--new"] = plain
        self.new["programs"]["memoryking"]["commands"]["new"] = self.command("status")
        self.command("capture")["options"]["--classification"]["choices"].append("secret")
        self.tool("recall")["properties"]["new"] = {"type": "string"}
        self.tool("recall")["properties"]["limit"]["maximum"] = 64
        self.new["tools"]["lean"]["new"] = {"type": "object"}
        self.new["names"]["error code"].append("new_code")
        self.new["results"]["recall"][".new"] = ["string"]
        client = self.new["python"]["memoryking.sdk.LocalClient"]["methods"]
        client["recall"].append({"name": "new", "optional": True, "how": "keyword_only"})
        self.new["python"]["memoryking.memory_api.Briefing"]["fields"].append("new")
        self.assertEqual(self.problems(), [])

    def test_a_removed_or_changed_command_is_found(self) -> None:
        del self.new["programs"]["memoryking"]["commands"]["vault"]["commands"]["import"]
        self.one("memoryking vault", "import removed")

    def test_a_removed_option_is_found(self) -> None:
        del self.command("grep")["options"]["--oldest"]
        self.one("memoryking grep", "--oldest removed")

    def test_a_newly_required_option_is_found(self) -> None:
        self.command("recall")["options"]["--query"]["required"] = True
        self.one("memoryking recall --query", "required")

    def test_a_removed_choice_is_found(self) -> None:
        self.command("setup")["positionals"][0]["choices"].remove("generic")
        self.one("memoryking setup host", "generic")

    def test_options_that_stop_working_together_are_found(self) -> None:
        self.command("recall")["exclusive"].append(["--query", "--task"])
        self.one("--query, --task")

    def test_a_hook_option_a_host_file_holds_is_found(self) -> None:
        for program in ("memoryking", "memoryking-hook"):
            del self.new["programs"][program]["commands"]["hook"]["options"]["--user-level"]
        self.assertEqual(len(self.problems()), 2)

    def test_a_removed_tool_or_argument_is_found(self) -> None:
        del self.new["tools"]["lean"]["forget"]
        self.one("lean tool forget: removed")
        self.setUp()
        del self.tool("remember")["properties"]["supersedes"]
        self.one("lean tool remember", "supersedes removed")

    def test_a_narrower_argument_is_found(self) -> None:
        for change, word in (
            ({"maximum": 8}, "maximum lowered"),
            ({"minimum": 5}, "minimum raised"),
            ({"type": "string"}, "type is string"),
        ):
            with self.subTest(change):
                self.setUp()
                self.tool("recall")["properties"]["limit"].update(change)
                self.one("lean tool recall.limit", word)

    def test_a_newly_required_argument_is_found(self) -> None:
        self.tool("recall")["required"].append("task")
        self.one("task is now required")

    def test_a_removed_action_or_nested_field_of_a_full_tool_is_found(self) -> None:
        self.new["tools"]["full"]["memory_plan"]["oneOf"].pop()
        self.assertTrue(any("memory_plan" in line for line in self.problems()))
        self.setUp()
        del self.new["contracts"]["retrieval"]["$defs"]["Brief"]["properties"]["salience"]
        self.assertTrue(all("salience removed" in line for line in self.problems()))
        self.assertTrue(self.problems())

    def test_a_removed_or_retyped_result_field_is_found(self) -> None:
        for path in list(self.new["results"]["recall"]):
            if path.startswith(".usage"):
                del self.new["results"]["recall"][path]
        self.one("recall", ".usage removed")
        self.setUp()
        self.new["results"]["capture"][".position"] = ["string"]
        self.one("capture", ".position")

    def test_a_removed_name_is_found(self) -> None:
        for what in self.old["names"]:
            with self.subTest(what):
                self.setUp()
                self.new["names"][what].pop()
                self.one(what, "removed")

    def test_a_changed_client_method_is_found(self) -> None:
        methods = self.new["python"]["memoryking.sdk.LocalClient"]["methods"]
        methods["recall"] = [item for item in methods["recall"] if item["name"] != "as_of"]
        self.one("LocalClient.recall", "as_of")
        self.setUp()
        self.new["python"]["memoryking.memory_api.Briefing"]["fields"].remove("receipt")
        self.one("Briefing", "receipt")


class StatementTests(unittest.TestCase):
    """The reference names what the baseline leaves out."""

    def test_every_experimental_name_is_in_the_statement(self) -> None:
        text = REFERENCE.read_text(encoding="utf-8")
        found = re.search(r"\n## Compatibility\n(.*?)\n## ", text, re.DOTALL)
        assert found is not None
        for name in sorted(
            compatibility.EXPERIMENTAL_COMMANDS
            | compatibility.EXPERIMENTAL_METHODS
            | {name for name in compatibility.EXPERIMENTAL_OPTIONS if "consolidate" not in name}
        ):
            self.assertIn(f"`{name}`", found.group(1))
        for name in compatibility.names()["environment variable"]:
            self.assertIn(f"`{name}`", found.group(1))

    def test_experimental_names_exist(self) -> None:
        trees = compatibility.programs()
        self.assertLessEqual(
            compatibility.EXPERIMENTAL_COMMANDS, set(trees["memoryking"]["commands"])
        )


class Refused(Exception):
    pass


def strict(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """The parser without abbreviations (an option that is gone must not pass as the start of
    another) and raising instead of exiting."""

    def error(message: str) -> None:
        raise Refused(message)

    parser.allow_abbrev = False
    parser.error = error  # type: ignore[assignment,method-assign]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                strict(child)
    return parser


class HostCommandTests(unittest.TestCase):
    """A host file keeps the commands of the release that wrote it until setup runs again."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.items = json.loads(HOST_COMMANDS.read_text(encoding="utf-8"))

    def parse(self, words: list[str]) -> argparse.Namespace:
        """The words after the interpreter, through the program that would read them."""
        if words[0] == "memoryking-hook":
            program, rest = "memoryking.hook_cli", words[1:]
        elif words[0] == "memoryking":
            program, rest = "memoryking", words[1:]
        else:
            self.assertEqual(words[1], "-m", words)
            program, rest = words[2], words[3:]
        if program == "memoryking" and rest[0] == "mcp":  # as `memoryking.__main__.main` does
            program, rest = "memoryking.adapters.stdio", rest[1:]
        parser = {
            "memoryking": __main__.build_parser,
            "memoryking.hook_cli": hook_cli.build_parser,
            "memoryking.adapters.stdio": stdio.build_parser,
        }[program]()
        return strict(parser).parse_args(rest)

    def test_every_command_an_earlier_release_wrote_is_still_accepted(self) -> None:
        for item in self.items:
            command = item["command"]
            words = shlex.split(command) if isinstance(command, str) else command
            with self.subTest(releases=item["releases"], command=command):
                try:
                    args = self.parse(words)
                except Refused as exc:
                    self.fail(f"written by {', '.join(item['releases'])}: {exc}")
                self.assertNotEqual(bool(args.project), args.per_folder)
                if item["kind"] == "hook":
                    self.assertEqual(args.command, "hook")
                    self.assertIn(f" {args.kind} ", f" {' '.join(words)} ")

    def test_every_release_is_in_the_fixture(self) -> None:
        """Each release the changelog dates, except one being released: it has no tag yet."""
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        dated = {f"v{name}" for name in re.findall(r"^## (\d\S*) \(", changelog, re.MULTILINE)}
        held = {tag for item in self.items for tag in item["releases"]}
        self.assertLessEqual(dated - {f"v{__version__}"}, held)
        for kind in ("bridge", "hook"):
            self.assertTrue(any(item["kind"] == kind for item in self.items))

    @unittest.skipUnless(platform_support.LOCAL_STORE_SUPPORTED, "runs setup for a local store")
    def test_the_collector_can_read_what_this_code_writes(self) -> None:
        """Else recording a release fails only once it is tagged."""
        for mode, words in (
            ("setup", ["claude-code", "--project", "demo"]),
            ("windows", ["claude-code", "--project", "demo"]),
            ("windows-exec", ["claude-code"]),
            ("install", host_commands.INSTALLS[0]),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as home:
                reply = host_commands.probe(ROOT / "src", Path(home), mode, words)
                self.assertEqual(reply["code"], 0, reply["error"])
                self.assertTrue(reply["hook"])
                self.assertEqual(bool(reply["bridge"]), mode != "install")

    def test_a_command_no_release_wrote_is_refused(self) -> None:
        with self.assertRaises(Refused):
            self.parse(["python", "-m", "memoryking.hook_cli", "hook", "turn", "--gone"])
        with self.assertRaises(Refused):  # an abbreviation of --per-folder is not that option
            self.parse(["python", "-m", "memoryking.hook_cli", "hook", "turn", "--per"])


if __name__ == "__main__":
    unittest.main()
