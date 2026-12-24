"""Windows setup's choices, hook strings and store-only mode, without a Windows machine.

The end-to-end run (WSL2 or Docker, real hooks through Git Bash and PowerShell) is
`memoryking setup claude-code` followed by `memoryking doctor --replay-hooks` on Windows;
here the parts that decide what it does are checked on every platform, and the store side
it drives (`setup --store-only`) on POSIX through a real process.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

from memoryking import hook_check, setup_windows
from memoryking.adapters import platform_support
from memoryking.domain.local import LocalError


class ChooseTests(unittest.TestCase):
    def choose(self, distros: list[tuple[str, int]], engine: bool, wanted: str | None = None):
        with (
            mock.patch.object(setup_windows, "wsl_distros", return_value=distros),
            mock.patch.object(setup_windows, "docker_engine", return_value=engine),
        ):
            return setup_windows.choose(wanted)

    def refused(self, code: str, *args: object) -> LocalError:
        with self.assertRaises(LocalError) as caught:
            self.choose(*args)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_the_one_back_end_there_is_is_used(self) -> None:
        self.assertEqual(self.choose([("Ubuntu", 2)], False)[:2], ("wsl", "Ubuntu"))
        self.assertEqual(self.choose([], True)[:2], ("docker", "memoryking"))

    def test_several_are_never_guessed_between(self) -> None:
        refused = self.refused("store_backend_ambiguous", [("Ubuntu", 2), ("Debian", 2)], True)
        self.assertEqual(refused.detail["found"], ["wsl:Ubuntu", "wsl:Debian", "docker:memoryking"])
        self.assertEqual(self.choose([("Ubuntu", 2)], True, "docker")[:2], ("docker", "memoryking"))
        self.assertEqual(
            self.choose([("Ubuntu", 2), ("Debian", 2)], False, "wsl:Debian")[:2], ("wsl", "Debian")
        )
        self.refused("store_backend_ambiguous", [("Ubuntu", 2), ("Debian", 2)], False, "wsl")

    def test_nothing_usable_says_what_to_install_and_installs_nothing(self) -> None:
        refused = self.refused("store_backend_missing", [("Legacy", 1)], False)
        self.assertIn("wsl", refused.detail["install"])
        self.assertIn("docker", refused.detail["install"])
        self.refused("store_backend_missing", [("Legacy", 1)], False, "wsl:Legacy")
        self.refused("store_backend_missing", [("Ubuntu", 2)], False, "docker")
        self.refused("relay_invalid", [("Ubuntu", 2)], False, "ssh:Ubuntu")


class HookStringTests(unittest.TestCase):
    def test_words_both_windows_shells_read_the_same(self) -> None:
        for word in ("--relay", "wsl:Ubuntu", "C:/Users/ABCDEF~1/py.exe", '"env=dev box"'):
            self.assertTrue(platform_support.neutral_word(word), word)
        for word in ("$HOME", '"a$b"', '"a`b"', "a,b", "~/x", '"a\\b"', "C:\\x", "a;b", "@x"):
            self.assertFalse(platform_support.neutral_word(word), word)

    def config(self, command: str) -> dict[str, object]:
        return {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": command}]}]}}

    def test_setup_refuses_a_hook_string_that_would_read_differently(self) -> None:
        setup_windows.neutral(self.config("C:/py.exe -m memoryking.hook_cli hook session-start"))
        with self.assertRaises(LocalError) as caught:
            setup_windows.neutral(self.config('C:/py.exe hook session-start --query "a$HOME"'))
        self.assertEqual(caught.exception.code, "hook_command_unsafe")

    def test_doctor_reads_the_relay_back_from_claude_codes_own_settings(self) -> None:
        base = "C:/py.exe -m memoryking.hook_cli --relay wsl:Ubuntu --relay-profile default-agent"
        config = {
            "hooks": {
                event: [
                    {"hooks": [{"type": "command", "command": f"{base} hook {kind} --project p"}]}
                ]
                for kind, event in hook_check.EVENTS.items()
            }
            | {"Stop": [{"hooks": [{"type": "command", "command": "other-tool"}]}]}
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            found = hook_check.commands(path)
        self.assertEqual(sorted(found), sorted(hook_check.EVENTS))
        self.assertEqual(
            hook_check.relay_of(found["prompt"]),
            {"relay": "wsl:Ubuntu", "relay-profile": "default-agent", "project": "p"},
        )

    def test_the_shell_free_form_carries_the_same_words_and_is_still_ours(self) -> None:
        from memoryking import host_hooks

        line = (
            "C:/PROGRA~1/py.exe -m memoryking.hook_cli --relay wsl:Ubuntu --relay-profile "
            'default-agent hook session-start --host claude --project p --binding "env=dev box"'
        )
        config = self.config(line)
        setup_windows.exec_form(config, "C:\\Program Files\\py.exe")
        (hook,) = config["hooks"]["SessionStart"][0]["hooks"]  # type: ignore[index]
        self.assertEqual(hook["command"], "C:\\Program Files\\py.exe")
        self.assertEqual(hook["args"][-2:], ["--binding", "env=dev box"])
        self.assertEqual(hook["args"][:2], ["-m", "memoryking.hook_cli"])
        self.assertTrue(host_hooks._ours(config["hooks"]["SessionStart"][0]))  # type: ignore[index]
        removed = host_hooks.merge(config, {"SessionStart": []}, remove=True)
        self.assertNotIn("hooks", removed)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            found = hook_check.commands(path)
        self.assertEqual(found["session-start"], [hook["command"], *hook["args"]])
        self.assertEqual(hook_check.relay_of(found["session-start"])["relay"], "wsl:Ubuntu")

    def test_the_form_follows_the_installed_claude_code(self) -> None:
        def version(text: str, code: int = 0):
            done = subprocess.CompletedProcess([], code, text.encode(), b"")
            with (
                mock.patch("shutil.which", return_value="claude.exe"),
                mock.patch.object(setup_windows, "quiet", return_value=done),
            ):
                return setup_windows.claude_version()

        self.assertEqual(version("2.1.330 (Claude Code)\n"), (2, 1, 330))
        self.assertGreaterEqual(version("2.1.330 (Claude Code)"), setup_windows.EXEC_FORM_SINCE)
        self.assertLess(version("2.1.101 (Claude Code)"), setup_windows.EXEC_FORM_SINCE)
        self.assertIsNone(version("garbled"))
        self.assertIsNone(version("2.1.330", code=1))
        with mock.patch("shutil.which", return_value=None):
            self.assertIsNone(setup_windows.claude_version())

    def test_no_store_side_path_reaches_a_hook_string(self) -> None:
        # Git Bash rewrites a POSIX-looking argument into a Windows path; the store side is
        # named only by its relay and profile.
        argv = [
            "C:/py.exe",
            "-m",
            "memoryking.hook_cli",
            "--relay",
            "wsl:U",
            "--relay-profile",
            "p",
        ]
        self.assertFalse(any(word.startswith("/") for word in argv))


class SemanticOnTheStoreSideTests(unittest.TestCase):
    """The model is installed where the store is: the Windows side only states and relays."""

    def run_store(self, *, no_semantic: bool, dry_run: bool, reply: bytes = b"{}"):
        from types import SimpleNamespace

        seen: list[list[str]] = []

        def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
            seen.append(argv)
            return subprocess.CompletedProcess(argv, 0, reply, b"")

        args = SimpleNamespace(
            profile=None,
            project="p",
            principal="agent",
            data_dir=None,
            expires=None,
            no_semantic=no_semantic,
            dry_run=dry_run,
        )
        say: dict[str, str] = {}
        out = io.StringIO()
        with (
            mock.patch.object(setup_windows, "quiet", side_effect=quiet),
            contextlib.redirect_stdout(out),
        ):
            setup_windows.store("wsl", "Ubuntu", args, say)
        return say, seen, out.getvalue()

    def reply(self, semantic: str) -> bytes:
        return json.dumps(
            {"agent_profile": "default-agent", "say": {"semantic": semantic}}
        ).encode()

    def test_the_default_states_the_download_first_and_asks_the_store_side_for_it(self) -> None:
        say, seen, printed = self.run_store(
            no_semantic=False, dry_run=False, reply=self.reply("on")
        )
        self.assertIn("pinned SHA-256", printed)
        self.assertIn("huggingface.co", printed)
        self.assertNotIn("--no-semantic", seen[0])
        self.assertEqual(say["semantic"], "on")

    def test_no_semantic_is_passed_on_and_nothing_is_stated_as_a_download(self) -> None:
        say, seen, printed = self.run_store(
            no_semantic=True, dry_run=False, reply=self.reply("skipped (--no-semantic)")
        )
        self.assertIn("--no-semantic", seen[0])
        self.assertNotIn("Downloading", printed)

    def test_a_dry_run_says_what_would_be_downloaded_and_runs_nothing(self) -> None:
        say, seen, printed = self.run_store(no_semantic=False, dry_run=True)
        self.assertEqual(seen, [])
        self.assertIn("would download", say["semantic"])
        self.assertIn("pinned SHA-256", say["semantic"])
        skipped, _, _ = self.run_store(no_semantic=True, dry_run=True)
        self.assertIn("skipped (--no-semantic)", skipped["semantic"])

    def test_a_failed_download_on_the_store_side_names_the_retry_that_works_from_windows(
        self,
    ) -> None:
        say, _, _ = self.run_store(
            no_semantic=False,
            dry_run=False,
            reply=self.reply(
                "off, search uses keywords: the model was not installed (the model host could "
                "not be reached). Setup is otherwise complete; `memoryking semantic enable` "
                "retries when that is fixed"
            ),
        )
        self.assertIn("search uses keywords", say["semantic"])
        self.assertIn("running this same setup command again retries", say["semantic"])
        self.assertNotIn("memoryking semantic enable", say["semantic"])

    def test_the_wsl_install_reinstalls_a_venv_that_lacks_the_semantic_libraries(self) -> None:
        self.assertIn("import onnxruntime, numpy, tokenizers", setup_windows.WSL_INSTALL)

    def test_the_locks_the_wsl_install_uses_carry_the_libraries_with_hashes(self) -> None:
        lock = (Path(setup_windows.__file__).with_name("locks") / "core.lock").read_text()
        for name in ("onnxruntime==1.23.2", "numpy==2.5.4", "tokenizers==0.23.3"):
            self.assertIn(name, lock)


class UpgradeTests(unittest.TestCase):
    def install(self, *replies: bytes) -> tuple[dict[str, str], list[list[str]]]:
        from types import SimpleNamespace

        calls: list[list[str]] = []

        def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, replies[len(calls) - 1], b"")

        say: dict[str, str] = {}
        args = SimpleNamespace(wheel=None, dry_run=False, profile=None)
        with mock.patch.object(setup_windows, "quiet", side_effect=quiet):
            setup_windows.install("wsl", "Ubuntu", args, say)
        return say, calls

    def test_a_new_install_stops_the_daemon_that_ran_the_old_code(self) -> None:
        say, calls = self.install(
            b'{"installed":"now"}\n', b'{"running": false, "stopped": true}\n'
        )
        self.assertEqual(calls[1][-5:], ["-m", "memoryking", "--profile", "default", "stop"])
        self.assertIn("stopped the daemon that ran the earlier install", say["install"])

    def test_no_empty_argument_reaches_wsl_and_a_local_wheel_is_named_by_its_hash(self) -> None:
        # wsl.exe refuses an empty argument outright (E_INVALIDARG).
        _, calls = self.install(b'{"installed":"already"}\n')
        self.assertNotIn("", calls[0])
        with tempfile.TemporaryDirectory() as tmp:
            from types import SimpleNamespace

            from memoryking import __version__

            wheel = Path(tmp) / f"memoryking-{__version__}-py3-none-any.whl"
            wheel.write_bytes(b"one build")
            seen: list[list[str]] = []

            def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
                seen.append(argv)
                return subprocess.CompletedProcess(argv, 0, b'{"installed":"already"}\n', b"")

            args = SimpleNamespace(wheel=wheel, dry_run=False, profile=None)
            with mock.patch.object(setup_windows, "quiet", side_effect=quiet):
                setup_windows.install("wsl", "Ubuntu", args, {})
        import hashlib

        self.assertEqual(seen[0][-1], hashlib.sha256(b"one build").hexdigest())

    def test_a_container_from_an_older_build_of_the_same_tag_is_refused(self) -> None:
        from types import SimpleNamespace

        from memoryking import __version__

        def docker(old: str, new: str):
            def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
                out = {
                    "run": f"memoryking {__version__}\n",
                    "inspect": f"memoryking:local sha256:{old}\n",
                    "image": f"sha256:{new}\n",
                }[argv[1]]
                return subprocess.CompletedProcess(argv, 0, out.encode(), b"")

            return quiet

        args = SimpleNamespace(image="memoryking:local", dry_run=False)
        with (
            mock.patch("importlib.util.find_spec", return_value=None),
            mock.patch.object(setup_windows, "quiet", side_effect=docker("a" * 64, "b" * 64)),
        ):
            with self.assertRaises(LocalError) as caught:
                setup_windows.install("docker", "memoryking", args, {})
        self.assertEqual(caught.exception.code, "store_version_mismatch")
        self.assertIn("docker rm -f memoryking", caught.exception.detail["found"])
        say: dict[str, str] = {}
        with (
            mock.patch("importlib.util.find_spec", return_value=None),
            mock.patch.object(setup_windows, "quiet", side_effect=docker("c" * 64, "c" * 64)),
        ):
            setup_windows.install("docker", "memoryking", args, say)
        self.assertEqual(say["install"], "container memoryking already runs memoryking:local")

    def test_the_same_install_leaves_the_daemon_running(self) -> None:
        say, calls = self.install(b'{"installed":"already"}\n')
        self.assertEqual(len(calls), 1)
        self.assertTrue(say["install"].startswith("already installed"))


class WholeRunTests(unittest.TestCase):
    """`run` from its first line to the summary, with only the store side and Claude Code's
    own program replaced. The summary is shared with the POSIX setup, so a line added there
    must have its text here too: without this a missing one is found only on Windows."""

    def run_setup(self, home: Path, *extra: tuple[str, object]) -> tuple[int, str]:
        from types import SimpleNamespace

        args = SimpleNamespace(
            host="claude-code",
            project="scratch",
            profile=None,
            principal="agent",
            data_dir=None,
            expires=None,
            task=None,
            binding=[],
            scope="user",
            cwd=home,
            backend="wsl:Ubuntu",
            wheel=None,
            image=None,
            dashboard_port=None,
            backup_dir=None,
            no_backups=False,
            no_semantic=False,
            no_hooks=False,
            no_prompt_hook=False,
            no_user_preferences=False,
            user_environment=False,
            register=False,
            remove=False,
            dry_run=False,
        )
        for name, value in extra:
            setattr(args, name, value)
        reply = json.dumps(
            {
                "agent_profile": "default-agent",
                "say": {
                    "store": "created",
                    "credential": "issued",
                    "semantic": "on",
                    "backups": "on: a backup every 1d into /home/ann/.memoryking/default/backups",
                },
            }
        ).encode()
        self.asked: list[list[str]] = []

        def install(kind: str, name: str, args: object, say: dict[str, str]) -> None:
            say["install"] = "installed"

        def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
            self.asked.append(argv)
            return subprocess.CompletedProcess(argv, 0, reply, b"")

        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"LOCALAPPDATA": str(home / "local")}),
            mock.patch.object(Path, "home", return_value=home),
            mock.patch.object(setup_windows, "choose", return_value=("wsl", "Ubuntu", ["WSL2"])),
            mock.patch.object(setup_windows, "install", side_effect=install),
            mock.patch.object(setup_windows, "quiet", side_effect=quiet),
            mock.patch.object(setup_windows, "claude_version", return_value=(2, 1, 330)),
            mock.patch.object(setup_windows, "check", return_value="MemoryKing works"),
            contextlib.redirect_stdout(out),
        ):
            code = setup_windows.run(args)
        return code, out.getvalue()

    def test_a_setup_reaches_its_summary_and_says_where_the_backups_are(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            code, printed = self.run_setup(home)
            self.assertEqual(code, 0, printed)
            for line in (
                "store and daemon: installed; created (wsl:Ubuntu)",
                "scheduled backups: on: a backup every 1d into /home/ann/.memoryking/default/"
                "backups (on the store side, wsl:Ubuntu)",
                "agent credential: issued",
                "MCP bridge: ",
                "session hooks: created ",
                "semantic search: on",
                "user environment: not changed",
                "undo: memoryking setup claude-code --project scratch --remove",
                "MemoryKing works",
            ):
                self.assertIn(line, printed)
            self.assertTrue((home / ".claude" / "settings.json").is_file())
            # The after-turn hook reaches the store through the relay, so the host runs it
            # without waiting for it.
            self.assertIn("saves each finished turn", printed)
            settings = json.loads((home / ".claude" / "settings.json").read_text())
            ((turn,),) = [group["hooks"] for group in settings["hooks"]["Stop"]]
            self.assertTrue(turn["async"])
            self.assertEqual(turn["args"][-1], "--background")
            self.assertIn("turn", turn["args"])

    def test_a_dry_run_reaches_its_summary_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            code, printed = self.run_setup(home, ("dry_run", True))
            self.assertEqual(code, 0, printed)
            self.assertIn("[dry run] scheduled backups: would be on ", printed)
            self.assertIn("[dry run] session hooks: ", printed)
            self.assertNotIn("MemoryKing works", printed)
            self.assertEqual(list(home.iterdir()), [])

    def test_a_backup_directory_is_passed_to_the_store_side_or_refused_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            code, printed = self.run_setup(home, ("backup_dir", Path("/home/ann/bk")))
            self.assertEqual(code, 0, printed)
            (setup,) = [argv for argv in self.asked if "--store-only" in argv]
            self.assertEqual("/home/ann/bk", setup[setup.index("--backup-dir") + 1])
            self.asked.clear()
            with self.assertRaises(LocalError) as caught:
                self.run_setup(home / "other", ("backup_dir", PureWindowsPath(r"D:\Backups")))
            self.assertEqual("backup_dir_unsupported", caught.exception.code)
            self.assertEqual([], self.asked)  # nothing was asked of the store side


class UndoRecordTests(unittest.TestCase):
    def test_remove_puts_files_back_byte_for_byte_and_then_the_record_goes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            edited, created = root / "user.json", root / "new" / "settings.json"
            original = b'{\r\n  "theme": "dark"\r\n}\r\n'
            edited.write_bytes(original)
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(root / "local")}):
                files = setup_windows.WindowsRecord(dry=False)
                self.assertEqual(files.write(edited, '{"hooks": {}}\n'), "changed")
                self.assertEqual(files.write(created, '{"hooks": {}}\n'), "created")
                files.save()
                record = setup_windows.record_path()
                self.assertTrue(record.is_file())
                self.assertNotIn("credential", record.read_text(encoding="utf-8"))
                again = setup_windows.WindowsRecord(dry=False)
                self.assertEqual(again.restore(edited, lambda text: text), "restored")
                self.assertEqual(again.restore(created, lambda text: text), "deleted")
                again.save_removal()
                self.assertEqual(edited.read_bytes(), original)
                self.assertFalse(created.exists())
                self.assertFalse((root / "new").exists())
                self.assertFalse(record.exists())

    def test_user_variables_are_recorded_and_put_back_unless_changed_since(self) -> None:
        stored: dict[str, str] = {"MEMORYKING_RELAY_PROFILE": "mine"}
        announced: list[int] = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.multiple(
                setup_windows,
                read_user_variable=lambda name: stored.get(name),
                write_user_variable=lambda name, value: (
                    stored.pop(name, None) if value is None else stored.__setitem__(name, value)
                ),
                announce_environment=lambda: announced.append(1),
            ),
            mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}),
        ):
            wanted = {"MEMORYKING_RELAY": "wsl:Ubuntu", "MEMORYKING_RELAY_PROFILE": "default"}
            dry = setup_windows.WindowsRecord(dry=True)
            self.assertEqual(sorted(dry.set_environment(wanted)), sorted(wanted))
            dry.save()
            self.assertEqual(stored, {"MEMORYKING_RELAY_PROFILE": "mine"})
            self.assertFalse(setup_windows.record_path().exists())
            files = setup_windows.WindowsRecord(dry=False)
            files.set_environment(wanted)
            files.save()
            self.assertEqual(stored, wanted)
            record = setup_windows.record_path().read_text(encoding="utf-8")
            self.assertNotIn("credential", record)
            again = setup_windows.WindowsRecord(dry=False)
            self.assertEqual(again.set_environment(wanted), [])  # a second run changes nothing
            stored["MEMORYKING_RELAY"] = "docker:memoryking"  # the user changed it since
            undo = setup_windows.WindowsRecord(dry=False)
            self.assertEqual(
                sorted(undo.restore_environment()),
                [
                    "MEMORYKING_RELAY left as it is (changed since setup set it)",
                    "MEMORYKING_RELAY_PROFILE restored",
                ],
            )
            undo.save_removal()
            self.assertEqual(
                stored,
                {"MEMORYKING_RELAY": "docker:memoryking", "MEMORYKING_RELAY_PROFILE": "mine"},
            )
            self.assertFalse(setup_windows.record_path().exists())
            self.assertEqual(len(announced), 2)

    def test_a_dry_run_writes_no_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                files = setup_windows.WindowsRecord(dry=True)
                files.write(Path(tmp) / "s.json", "{}\n")
                files.save()
                self.assertFalse(setup_windows.record_path().exists())
                self.assertFalse((Path(tmp) / "s.json").exists())


@unittest.skipUnless(
    platform_support.LOCAL_STORE_SUPPORTED, "the store side of a Windows setup runs on POSIX"
)
class StoreOnlyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-sw-")
        self.home = Path(self.temp.name)
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")},
            "HOME": str(self.home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("PYTHONPATH", None)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.mk, "--profile", "default", "stop")

    def mk(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "memoryking", *args],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        )

    def test_store_only_creates_the_store_and_agent_credential_and_nothing_for_a_host(self) -> None:
        done = self.mk("setup", "claude-code", "--project", "p", "--store-only")
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(result["agent_profile"], "default-agent")
        self.assertTrue((self.home / ".memoryking/default/control/agent.credential").is_file())
        self.assertFalse((self.home / ".claude").exists())
        again = json.loads(self.mk("setup", "claude-code", "--project", "p", "--store-only").stdout)
        self.assertIn("already valid", again["say"]["credential"])

    def test_store_only_decides_about_semantic_search_and_says_it_in_its_reply(self) -> None:
        done = self.mk("setup", "claude-code", "--project", "p", "--store-only")
        said = json.loads(done.stdout.strip().splitlines()[-1])["say"]["semantic"]
        self.assertIn("skipped (--no-semantic)", said)  # MEMORYKING_SEMANTIC=off here
        env = {k: v for k, v in self.env.items() if k != "MEMORYKING_SEMANTIC"}
        env["MEMORYKING_MODELS"] = str(self.home / "m")
        with mock.patch.dict(os.environ, env, clear=True):
            from memoryking import setup_host

            args = mock.Mock(no_semantic=False, dry_run=True, project="p")
            say: dict[str, str] = {}
            setup_host.semantic_step("default", args, {}, say)
        self.assertRegex(say["semantic"], r"would download|keywords")  # nothing was fetched
        self.assertFalse((self.home / "m").exists())

    def test_a_store_on_a_foreign_file_system_is_refused_before_anything_is_made(self) -> None:
        from memoryking import setup_host

        with mock.patch.object(platform_support, "filesystem_type", return_value="9p"):
            with self.assertRaises(LocalError) as caught:
                setup_host.refuse_foreign_filesystem(self.home / "x")
        self.assertEqual(caught.exception.code, "store_filesystem_unsupported")
        self.assertIsNotNone(platform_support.filesystem_type(self.home))
        self.assertNotIn(platform_support.filesystem_type(self.home), {"9p", "drvfs"})


class CredentialSummaryTests(unittest.TestCase):
    """The summary says what this run did with the agent credential."""

    def run_ensure(self, directory: Path, token: str, usable: bool) -> str:
        from memoryking import setup_host

        owner = directory / "owner.credential"
        owner.write_text("owner-token\n", encoding="utf-8")
        profile = {"credential": str(owner), "socket": str(directory / "s.sock")}
        args = mock.Mock(principal="agent", project="p", expires=None)
        say: dict[str, str] = {}
        with (
            mock.patch.object(setup_host, "credential_usable", return_value=usable),
            mock.patch.object(setup_host, "request", return_value={"credential": token}),
        ):
            setup_host.ensure_credential(profile, args, directory / "agent.credential", False, say)
        return say["credential"]

    def test_a_credential_that_was_already_there_is_kept_not_issued(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            first = self.run_ensure(directory, "tok", usable=False)
            self.assertTrue(first.startswith("issued agent.credential"), first)
            # The store answers the restated grant with the credential the file holds.
            again = self.run_ensure(directory, "tok", usable=False)
            self.assertTrue(again.startswith("agent.credential kept (already there"), again)
            self.assertNotIn("issued", again)
            # A different credential (rotated, or a lost file) is written, and said.
            changed = self.run_ensure(directory, "tok2", usable=False)
            self.assertTrue(changed.startswith("issued agent.credential"), changed)
            self.assertEqual((directory / "agent.credential").read_text(encoding="utf-8"), "tok2")

    def test_a_setup_per_folder_says_issued_once_and_kept_after(self) -> None:
        from memoryking import setup_host

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            profile = {"control": str(directory), "socket": str(directory / "s.sock")}
            args = mock.Mock(principal="agent", expires=None)
            fake = mock.Mock()
            fake.token = "tok"
            fake.project_for.return_value = "demo"
            said = []
            for _ in range(2):
                say: dict[str, str] = {}
                with mock.patch.object(setup_host.folders, "Folders", return_value=fake):
                    setup_host.ensure_folder(
                        profile, args, directory / "agent.credential", "/work/demo", say
                    )
                said.append(say["credential"])
        self.assertTrue(said[0].startswith("issued agent.credential"), said[0])
        self.assertTrue(said[1].startswith("agent.credential kept (already there)"), said[1])
        self.assertIn("is project demo", said[1])

    def test_a_dry_run_does_not_claim_the_credential_was_issued(self) -> None:
        with (
            mock.patch.object(setup_windows, "on_store_side"),
            mock.patch.object(setup_windows, "quiet"),
        ):
            args = mock.Mock(
                profile=None,
                project="p",
                principal="agent",
                data_dir=None,
                expires=None,
                no_semantic=True,
                dry_run=True,
            )
            say: dict[str, str] = {}
            setup_windows.store("wsl", "Ubuntu", args, say)
        self.assertTrue(say["credential"].startswith("would "), say["credential"])


class OtherHostsOnWindowsTests(unittest.TestCase):
    """Setup with a Windows back end covers Claude Code only. Codex and Grok Build are set
    up inside WSL2, and doctor names that step on Windows instead of a setup it refuses."""

    def test_setup_refuses_another_host_and_says_where_to_set_it_up(self) -> None:
        from types import SimpleNamespace

        from memoryking.domain.hints import hint

        for host in ("codex", "grok-build", "generic"):
            with self.assertRaisesRegex(LocalError, "windows_host_unsupported"):
                setup_windows.run(SimpleNamespace(host=host))
        self.assertIn("inside WSL2", hint("windows_host_unsupported"))

    def test_doctor_names_wsl2_for_codex_and_grok_build_on_windows(self) -> None:
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp)
            out = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"CODEX_HOME": str(empty / "codex")}),
                mock.patch.object(Path, "cwd", return_value=empty),
                mock.patch.object(Path, "home", return_value=empty),
                mock.patch.object(hook_check, "on_windows", return_value=True),
                contextlib.redirect_stdout(out),
            ):
                codex = hook_check.codex_doctor(SimpleNamespace(replay_hooks=False))
                grok = hook_check.grok_doctor(SimpleNamespace(replay_hooks=False))
            self.assertEqual((1, 1), (codex, grok))
            text = out.getvalue()
            self.assertIn(
                "next step: on Windows, setup covers Claude Code only: run Codex inside WSL2 "
                "and `memoryking setup codex` there",
                text,
            )
            self.assertIn(
                "run Grok Build inside WSL2 and `memoryking setup grok-build` there", text
            )
            self.assertNotIn("next step: memoryking setup", text)
        # elsewhere the step is the setup itself
        with mock.patch.object(hook_check, "on_windows", return_value=False):
            self.assertEqual(
                "memoryking setup codex", hook_check.setup_for("codex", "memoryking setup codex")
            )


class DockerVolumeNameTests(unittest.TestCase):
    """A container's volumes follow its name; the default container keeps the names it had."""

    DEFAULT = (
        ("memoryking-data", "/data"),
        ("memoryking-control", "/control"),
        ("memoryking-home", "/home/memoryking"),
    )

    def create_command(self, name: str, dry_run: bool) -> tuple[list[str], dict[str, str]]:
        from types import SimpleNamespace

        from memoryking import __version__

        calls: list[list[str]] = []

        def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
            calls.append(argv)
            out = f"memoryking {__version__}\n" if argv[1] == "run" and "--rm" in argv else ""
            code = 1 if argv[1] == "inspect" else 0  # no container of that name yet
            return subprocess.CompletedProcess(argv, code, out.encode(), b"")

        say: dict[str, str] = {}
        args = SimpleNamespace(image="memoryking:local", dry_run=dry_run)
        with (
            mock.patch("importlib.util.find_spec", return_value=None),
            mock.patch.object(setup_windows, "quiet", side_effect=quiet),
        ):
            setup_windows.install("docker", name, args, say)
        created = [c for c in calls if c[1:3] == ["run", "-d"]]
        return (created[0] if created else []), say

    def test_the_default_container_keeps_the_volume_names_it_has_today(self) -> None:
        self.assertEqual(setup_windows.volumes(), self.DEFAULT)
        self.assertEqual(setup_windows.volumes("memoryking"), self.DEFAULT)
        create, say = self.create_command("memoryking", dry_run=False)
        self.assertEqual(
            [create[i + 1] for i, word in enumerate(create) if word == "-v"],
            [f"{v}:{t}" for v, t in self.DEFAULT],
        )
        self.assertIn("memoryking-data, memoryking-control, memoryking-home", say["install"])

    def test_another_name_has_volumes_of_its_own_and_shares_none_with_the_default(self) -> None:
        create, say = self.create_command("mk-check", dry_run=False)
        mounted = [create[i + 1] for i, word in enumerate(create) if word == "-v"]
        self.assertEqual(
            mounted,
            ["mk-check-data:/data", "mk-check-control:/control", "mk-check-home:/home/memoryking"],
        )
        self.assertFalse(any(m.startswith("memoryking-") for m in mounted))
        self.assertIn("mk-check-data, mk-check-control, mk-check-home", say["install"])
        dry, said = self.create_command("mk-check", dry_run=True)
        self.assertIn("mk-check-control:/control", said["install"])
        self.assertNotIn("memoryking-data", said["install"])

    def test_the_backup_directory_rule_follows_the_container(self) -> None:
        from types import SimpleNamespace

        inside = SimpleNamespace(backup_dir=Path("/home/memoryking/backups"), no_backups=False)
        self.assertEqual(
            "/home/memoryking/backups", setup_windows.store_backup_dir("docker", inside, "mk-check")
        )
        outside = SimpleNamespace(backup_dir=Path("/control/backups"), no_backups=False)
        with self.assertRaises(LocalError):
            setup_windows.store_backup_dir("docker", outside, "mk-check")

    def removal_text(self, backend: str | None) -> str:
        from types import SimpleNamespace

        args = SimpleNamespace(
            host="claude-code", remove=True, dry_run=True, backend=backend, cwd=Path("/tmp")
        )
        record = mock.Mock()
        record.restore_environment.return_value = []
        out = io.StringIO()
        with (
            mock.patch.object(setup_windows, "WindowsRecord", return_value=record),
            mock.patch.object(setup_windows.setup_host, "remove", return_value=0),
            mock.patch.object(setup_windows, "clear_cursors", return_value=[]),
            contextlib.redirect_stdout(out),
        ):
            setup_windows.run(args)
        return out.getvalue()

    def test_the_removal_instructions_name_the_containers_own_volumes(self) -> None:
        text = self.removal_text("docker:mk-check")
        self.assertIn("`docker rm -f mk-check`", text)
        self.assertIn("docker volume rm mk-check-data mk-check-control mk-check-home`", text)
        self.assertNotIn("memoryking-data", text)
        default = self.removal_text(None)
        self.assertIn("`docker rm -f memoryking`", default)
        self.assertIn(
            "docker volume rm memoryking-data memoryking-control memoryking-home`", default
        )


class DoctorOutputTests(unittest.TestCase):
    """What `memoryking doctor` prints on the relay path, with the store side faked."""

    BASE = "C:/py.exe -m memoryking.hook_cli --relay wsl:Ubuntu --relay-profile default-agent"

    def run_doctor(
        self, kinds: list[str], project: str | None, folders_reply: object = None
    ) -> str:
        events = {**hook_check.EVENTS, **hook_check.OPTIONAL}
        tail = f" --project {project}" if project else ""
        config = {
            "hooks": {
                events[kind]: [
                    {"hooks": [{"type": "command", "command": f"{self.BASE} hook {kind}{tail}"}]}
                ]
                for kind in kinds
            }
        }
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            args = mock.Mock(replay_hooks=False, json=False, settings=str(path))
            if folders_reply is None:
                connect = mock.patch(
                    "memoryking.relay_client.connect", side_effect=LocalError("relay_unavailable")
                )
                with connect, contextlib.redirect_stdout(out):
                    hook_check.doctor(args)
                return out.getvalue()
            done = mock.Mock(returncode=0, stdout=b"")
            with (
                mock.patch("memoryking.relay_client.connect", return_value=(mock.Mock(), "c")),
                mock.patch.object(setup_windows, "on_store_side", return_value=[]),
                mock.patch.object(setup_windows, "quiet", return_value=done),
                mock.patch("memoryking.folders.session_key", return_value="c:\\work\\demo"),
                mock.patch("memoryking.folders.through_relay", return_value=folders_reply) as seen,
                contextlib.redirect_stdout(out),
            ):
                hook_check.doctor(args)
            self.assertEqual(seen.call_args.args[1], "list")  # reads the record, writes nothing
        return out.getvalue()

    def test_the_after_turn_hook_is_listed_when_installed(self) -> None:
        text = self.run_doctor([*hook_check.EVENTS, "turn"], None)
        self.assertIn("turn", text.splitlines()[0])
        self.assertIn("after-turn hook: installed", text)

    def test_the_after_turn_hook_is_said_to_be_left_out(self) -> None:
        text = self.run_doctor(list(hook_check.EVENTS), None)
        self.assertIn("after-turn hook: not installed (left out with --no-turn-hook", text)

    def test_a_setup_without_a_project_is_a_project_per_folder_not_a_question_mark(self) -> None:
        text = self.run_doctor(list(hook_check.EVENTS), None)
        self.assertIn("a project per folder", text)
        self.assertNotIn("project ?", text)
        self.assertIn("project demo", self.run_doctor(list(hook_check.EVENTS), "demo"))

    def test_doctor_names_this_folders_project_without_making_one(self) -> None:
        kinds = list(hook_check.EVENTS)
        known = {"items": [{"folder": "c:\\work\\demo", "project": "demo", "granted": True}]}
        self.assertIn("this folder: project demo", self.run_doctor(kinds, None, known))
        text = self.run_doctor(kinds, None, {"items": []})
        self.assertIn("this folder: no project yet (made when a session opens it)", text)


if __name__ == "__main__":
    unittest.main()
