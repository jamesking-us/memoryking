"""Every Windows entry point, run from its first line to its last on every platform.

Windows runs the agent's side (setup, the hooks, the MCP bridge, `memoryking folders`) and
reaches the store in WSL2 or a container through `memoryking relay`. A fault on that path
used to be found only on Windows (0.5.0's setup crashed at its summary there). Here each
entry point is the real function, called as Windows calls it, with exactly two things
replaced:

- the far side of the relay: `relay_client.store_argv`, which on Windows builds the
  `wsl.exe` or `docker exec` command line, runs the same MemoryKing on this machine in a
  scratch home instead, so the store side is a real store, daemon, record and owner
  credential (`StoreSide`);
- the operating system's own answers: the spelling of a path (`folders.spelled`, so a
  scratch directory reads as `C:\\Users\\Ann\\...`), `sys.platform`'s branch in
  `folders.WINDOWS`, the user's home and `%LOCALAPPDATA%`, which back ends `wsl -l` and
  `docker info` report, and the installed Claude Code's version.

What only a real Windows machine can show is listed in tools/windows-checks.md.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from typing import Any
from unittest import mock

from memoryking import (
    __version__,
    folders,
    hook_check,
    hook_cli,
    relay_client,
    setup_host,
    setup_windows,
)
from memoryking.adapters import platform_support
from memoryking.domain.local import LocalError

SRC = Path(__file__).resolve().parents[1] / "src"
SPEC = "wsl:Ubuntu"
NEEDED = sorted(folders.NEEDED)
POSIX_STORE = unittest.skipUnless(
    platform_support.LOCAL_STORE_SUPPORTED,
    "the store side runs on POSIX here (on Windows it is WSL2 or the container)",
)


def make_repo(path: Path) -> Path:
    (path / ".git").mkdir(parents=True)
    return path


class WindowsKeyTests(unittest.TestCase):
    """The key a Windows folder crosses the relay as (pure; no file system)."""

    def test_one_folder_however_it_is_spelled_is_one_key(self):
        key = r"c:\users\ann\src\app"
        for spelling in (
            r"C:\Users\Ann\src\App",
            r"c:\users\ann\src\app",
            "C:/Users/Ann/src/App/",
            r"C:\Users\Ann\src\.\tools\..\App",
            r"\\?\C:\Users\Ann\src\App",
            r"C:\Users\Ann\src\App\\",
        ):
            self.assertEqual(key, folders.windows_key(spelling), spelling)

    def test_shares_and_long_paths_and_drive_roots(self):
        self.assertEqual(r"\\srv\team\app", folders.windows_key(r"\\SRV\Team\App"))
        self.assertEqual(r"\\srv\team\app", folders.windows_key(r"\\?\UNC\srv\team\app"))
        self.assertEqual("d:\\", folders.windows_key("D:\\"))
        deep = "C:\\" + "\\".join(["segment"] * 600)  # past MAX_PATH, under the limit
        self.assertEqual(deep.lower(), folders.windows_key(deep))

    def test_what_is_not_a_windows_folder_is_refused(self):
        for bad in (
            "/home/ann/app",
            "relative\\app",
            "C:relative",
            r"\\.\PhysicalDrive0",
            r"\\server",
            "C:\\app\nnext",
            "C:\\" + "a" * folders.WINDOWS_KEY_LIMIT,
        ):
            with self.assertRaises(LocalError, msg=bad) as caught:
                folders.windows_key(bad)
            self.assertEqual("folder_path_unsupported", caught.exception.code)

    def test_the_encoded_key_survives_any_command_line_and_refuses_anything_else(self):
        for key in (r"c:\users\ann smith\src\café app", r"\\srv\team\-app", "c:\\"):
            encoded = folders.encode_key(key)
            self.assertRegex(encoded, r"^k[A-Za-z0-9_-]+$")
            self.assertEqual(key, folders.decode_key(encoded))
        for bad in ("", "-x", "k", "k!!", folders.encode_key("/home/ann/app")[:-1] + "x"):
            with self.assertRaises(LocalError):
                folders.decode_key(bad)
        posix = "k" + folders.encode_key("x")[1:]  # a key that decodes but is not Windows
        with self.assertRaises(LocalError):
            folders.decode_key(posix)

    def test_project_names_come_from_the_windows_base_name(self):
        self.assertEqual("my-app-v2", folders.project_name(r"c:\src\my app (v2)", set())[0])
        self.assertEqual("folder", folders.project_name("c:\\", set())[0])
        taken = folders.project_name(r"c:\src\app", {"app"})[0]
        self.assertRegex(taken, r"^app-[0-9a-f]{6}$")


class PlatformBranchTests(unittest.TestCase):
    """Code that branches on the platform, both branches by parameter, not by the machine."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mk-wb-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.repo = make_repo(self.root / "src" / "App")
        (self.repo / "pkg").mkdir()

    def spelled(self, path: Path) -> str:
        return "C:\\Users\\Ann\\" + str(path.relative_to(self.root)).replace("/", "\\")

    def test_session_key_on_each_platform(self):
        self.assertEqual(str(self.repo), folders.session_key(self.repo / "pkg", windows=False))
        with mock.patch.object(folders, "spelled", self.spelled):
            self.assertEqual(
                r"c:\users\ann\src\app", folders.session_key(self.repo / "pkg", windows=True)
            )
            with mock.patch.object(folders, "WINDOWS", True):
                self.assertEqual(r"c:\users\ann\src\app", folders.session_key(self.repo))
        with mock.patch.object(folders, "WINDOWS", False):
            self.assertEqual(str(self.repo), folders.session_key(self.repo))

    def test_whether_a_listed_folder_exists_is_seen_where_it_is(self):
        self.assertTrue(folders.exists_here(str(self.repo)))
        self.assertFalse(folders.exists_here(str(self.root / "gone")))
        with mock.patch.object(folders, "WINDOWS", False):
            self.assertIsNone(folders.exists_here(r"c:\users\ann\src\app"))
        with (
            mock.patch.object(folders, "WINDOWS", True),
            mock.patch.object(os.path, "isdir", return_value=True),
        ):
            self.assertTrue(folders.exists_here(r"c:\users\ann\src\app"))

    def test_a_relay_spoken_to_from_posix_is_not_given_a_folder(self):
        """A POSIX client through a relay (a container on Linux, say) has no Windows key, so
        a per-folder hook or bridge there is refused, not filed under a POSIX path."""
        # The folder as a POSIX machine resolves it (on any machine running this test).
        posix = mock.patch.object(
            folders, "repository_root", return_value=PurePosixPath("/home/ann/src/App")
        )
        with mock.patch.object(folders, "WINDOWS", False), posix:
            args = SimpleNamespace(
                per_folder=True,
                kind="session-start",
                host="claude",
                deadline=None,
                stdin_text=json.dumps({"cwd": str(self.repo)}),
            )
            with self.assertRaises(LocalError) as caught:
                hook_cli.relayed_folder(args)
        self.assertEqual("per_folder_unsupported", caught.exception.code)

    def test_the_relay_command_carries_the_folder_and_nothing_else_new(self):
        encoded = folders.encode_key(r"c:\users\ann\src\app")
        argv = relay_client.relay_argv(
            SPEC, None, None, None, "default-agent", folder=encoded, folder_seconds=1.5
        )
        self.assertEqual(argv[:4], ["wsl.exe", "-d", "Ubuntu", "--exec"])
        tail = argv[argv.index("memoryking.relay") + 1 :]
        self.assertEqual(
            tail,
            ["--profile", "default-agent", "--folder", encoded, "--folder-seconds", "1.50"],
        )
        docker = relay_client.relay_argv("docker:memoryking", None, None, None, "p", folder=encoded)
        self.assertEqual(docker[:5], ["docker", "exec", "-i", "memoryking", "python"])
        with self.assertRaises(LocalError):
            relay_client.relay_argv(SPEC, None, None, None, "p", folder="c:\\app")

    def test_setup_picks_the_windows_or_the_posix_setup_by_the_platform(self):
        called = []
        argv = ["memoryking", "setup", "claude-code", "--project", "p", "--dry-run"]
        for supported, module in ((False, setup_windows), (True, setup_host)):
            with (
                mock.patch.object(platform_support, "LOCAL_STORE_SUPPORTED", supported),
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(
                    module, "run", side_effect=lambda a, m=module: called.append(m) or 0
                ),
            ):
                from memoryking import __main__

                self.assertEqual(0, __main__.main())
        self.assertEqual([setup_windows, setup_host], called)

    def test_a_report_on_windows_holds_this_side_and_says_where_the_rest_is(self):
        from memoryking import __main__

        home, out = self.root / "home", self.root / "report.json"
        (home / ".claude").mkdir(parents=True)
        shell = f"C:/py.exe -m memoryking.hook_cli --relay {SPEC} --relay-profile default-agent"
        hook = {"type": "command", "command": f"{shell} hook prompt --host claude"}
        settings = {"hooks": {"UserPromptSubmit": [{"hooks": [hook]}]}}
        (home / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        bridge = {
            "type": "stdio",
            "command": "C:/py.exe",
            "args": ["-m", "memoryking", "mcp", "--relay", SPEC]
            + ["--relay-profile", "default-agent", "--per-folder"],
        }
        servers = {"mcpServers": {"memoryking": bridge}}
        (home / ".claude.json").write_text(json.dumps(servers), encoding="utf-8")
        away = {name: str(home / name) for name in ("CODEX_HOME", "GROK_HOME", "LOCALAPPDATA")}
        for more in ([], ["--relay", SPEC, "--relay-profile", "default-agent"]):
            said = io.StringIO()
            with (
                mock.patch.object(platform_support, "LOCAL_STORE_SUPPORTED", False),
                mock.patch.object(hook_check, "on_windows", return_value=True),
                mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home), **away}),
                mock.patch.object(Path, "cwd", return_value=self.repo),
                mock.patch.object(
                    sys, "argv", ["memoryking", *more, "report", "--output", str(out)]
                ),
                contextlib.redirect_stdout(said),
            ):
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
                self.assertEqual(0, __main__.main())
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual("none", report["authority"])
            self.assertEqual("local_store_unsupported", report["not_reported"]["authority"])
            self.assertEqual("local_store_unsupported", report["not_reported"]["records"])
            for name in ("service", "store", "records", "semantic", "hook_runs"):
                self.assertIsNone(report[name], name)
            claude = report["hosts"]["claude-code"]
            self.assertEqual(["prompt"], claude["hooks"])
            self.assertTrue(claude["memory_tools"])
            self.assertIn({"check": "claude_hooks", "level": "ok", "error": None}, report["doctor"])
            self.assertIn("run it there for the rest", said.getvalue())
            text = out.read_text(encoding="utf-8")
            for private in (self.root.name, "py.exe", "Ubuntu", "default-agent"):
                self.assertNotIn(private, text)

    def test_a_command_that_opens_a_store_is_still_refused_on_windows(self):
        from memoryking import __main__

        said = io.StringIO()
        words = ["memoryking", "init", "--store", "s", "--control", "c"]
        with (
            mock.patch.object(platform_support, "LOCAL_STORE_SUPPORTED", False),
            mock.patch.object(sys, "argv", words),
            contextlib.redirect_stderr(said),
        ):
            self.assertEqual(2, __main__.main())
        self.assertEqual("local_store_unsupported", json.loads(said.getvalue())["error"])


class InstallWordingTests(unittest.TestCase):
    """The store side's install, as `sh` runs it there, says where the installed build came
    from: a local build of the same version is never described as from the package index."""

    @unittest.skipUnless(os.name == "posix", "the script runs in the WSL2 distro, under sh")
    def test_the_install_script_reports_a_local_build_as_local(self):
        with tempfile.TemporaryDirectory(prefix="mk-wi-", dir="/tmp") as tmp:
            venv = Path(tmp) / ".local" / "share" / "memoryking" / "venv" / "bin"
            venv.mkdir(parents=True)
            python = venv / "python"
            # This checkout's MemoryKing is installed in development mode: a local build.
            python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            python.chmod(0o755)
            done = subprocess.run(
                ["/bin/sh", "-c", setup_windows.WSL_INSTALL, "sh", __version__, "index", "0"]
                + ["core.lock", "tokenizers.lock"],
                env={**os.environ, "HOME": tmp},
                capture_output=True,
                timeout=120,
            )
        try:
            import numpy  # noqa: F401
            import onnxruntime  # noqa: F401
            import tokenizers  # noqa: F401
        except ImportError:
            self.skipTest("the install's own check needs the semantic-search libraries here")
        self.assertEqual(
            {"installed": "already", "from": "local"}, json.loads(done.stdout), done.stderr
        )

    def say(self, reply: dict[str, str], wheel: Path | None = None) -> str:
        args = SimpleNamespace(wheel=wheel, dry_run=False, profile=None)
        say: dict[str, str] = {}
        line = json.dumps(reply).encode()
        with mock.patch.object(
            setup_windows, "quiet", return_value=subprocess.CompletedProcess([], 0, line, b"")
        ):
            setup_windows.install("wsl", "Ubuntu", args, say)
        return say["install"]

    def test_the_summary_says_local_build_or_package_index_as_it_is(self):
        local = self.say({"installed": "already", "from": "local"})
        self.assertIn("a local build (not from the package index)", local)
        self.assertNotIn("from the package index,", local)
        self.assertIn(
            ", from the package index", self.say({"installed": "already", "from": "index"})
        )
        wheel = Path(f"memoryking-{__version__}-py3-none-any.whl")
        with mock.patch.object(Path, "read_bytes", return_value=b"wheel"):
            self.assertIn(
                f"the same build as {wheel.name}", self.say({"installed": "already"}, wheel)
            )


class BackupArgumentTests(unittest.TestCase):
    """`--backup-dir` and `--no-backups` on Windows name and decide things on the store side."""

    def args(self, **values: Any) -> SimpleNamespace:
        base: dict[str, Any] = {"backup_dir": None, "no_backups": False, "data_dir": None}
        return SimpleNamespace(profile=None, **{**base, **values})

    def test_a_backup_directory_is_a_store_side_path(self):
        wsl = self.args(backup_dir=PurePosixPath("/home/ann/memoryking-backups"))
        self.assertEqual("/home/ann/memoryking-backups", setup_windows.store_backup_dir("wsl", wsl))
        # As Windows parses the same text: a rooted path with no drive.
        typed = self.args(backup_dir=PureWindowsPath("/home/ann/memoryking-backups"))
        self.assertEqual(
            "/home/ann/memoryking-backups", setup_windows.store_backup_dir("wsl", typed)
        )
        for kind, path in (
            ("wsl", PureWindowsPath(r"D:\Backups")),
            ("wsl", PureWindowsPath(r"\\nas\backups")),
            ("docker", PurePosixPath("/backups")),  # in the container's own layer: lost on rm
            ("docker", PurePosixPath("/control/backups")),
        ):
            with self.assertRaises(LocalError, msg=str(path)) as caught:
                setup_windows.store_backup_dir(kind, self.args(backup_dir=path))
            self.assertEqual("backup_dir_unsupported", caught.exception.code)
        inside = self.args(backup_dir=PurePosixPath("/home/memoryking/backups"))
        self.assertEqual(
            "/home/memoryking/backups", setup_windows.store_backup_dir("docker", inside)
        )
        self.assertIsNone(setup_windows.store_backup_dir("wsl", self.args(no_backups=True)))

    def test_docker_says_what_its_volumes_do_and_do_not_protect(self):
        line = setup_windows.backups_line("docker", "memoryking", self.args(), None)
        self.assertIn("/data/memoryking/backups", line)
        self.assertIn("removing the volumes", line)
        self.assertIn("docker cp memoryking:/data/memoryking/backups", line)
        wsl = setup_windows.backups_line("wsl", "Ubuntu", self.args(), None)
        self.assertIn("~/.memoryking/default/backups", wsl)
        self.assertIn("unregistering the distro", wsl)
        off = setup_windows.backups_line("wsl", "Ubuntu", self.args(no_backups=True), None)
        self.assertIn("off", off)
        self.assertNotIn("unregistering", off)

    def test_the_docker_copy_hint_names_the_directory_used_and_the_containers_name(self):
        default = setup_windows.backups_line("docker", "mk-check", self.args(), None)
        self.assertIn("`docker cp mk-check:/data/memoryking/backups .`", default)
        named = self.args(backup_dir=PurePosixPath("/home/memoryking/backups"))
        line = setup_windows.backups_line("docker", "mk-check", named, None)
        self.assertIn("`docker cp mk-check:/home/memoryking/backups .`", line)
        self.assertNotIn("/data/memoryking/backups", line)

    def test_the_store_side_is_asked_for_exactly_the_backups_named_on_windows(self):
        seen: list[list[str]] = []

        def quiet(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess[bytes]:
            seen.append(argv)
            reply = {"agent_profile": "default-agent", "say": {"backups": "on: there"}}
            return subprocess.CompletedProcess(argv, 0, json.dumps(reply).encode(), b"")

        base = dict(
            profile=None,
            project="p",
            principal="agent",
            data_dir=None,
            expires=None,
            no_semantic=True,
            dry_run=False,
        )
        cases = (
            (
                "docker",
                {"backup_dir": PurePosixPath("/home/memoryking/backups")},
                ["--backup-dir", "/home/memoryking/backups"],
            ),
            ("wsl", {"no_backups": True}, ["--no-backups"]),
            ("wsl", {}, []),
        )
        for kind, extra, wanted in cases:
            seen.clear()
            args = SimpleNamespace(**{**base, "backup_dir": None, "no_backups": False, **extra})
            say: dict[str, str] = {}
            with mock.patch.object(setup_windows, "quiet", side_effect=quiet):
                setup_windows.store(kind, "x", args, say)
            (argv,) = seen
            self.assertEqual(
                wanted,
                [
                    w
                    for w in argv
                    if w in {"--no-backups", "--backup-dir"} or w.startswith("/home/memoryking/b")
                ],
            )
            self.assertTrue(say["backups"].startswith("on: there (on the store side"))

    @POSIX_STORE
    def test_a_store_side_backup_directory_on_a_windows_drive_is_refused_first(self):
        with tempfile.TemporaryDirectory(prefix="mk-wbk-", dir="/tmp") as tmp:
            args = SimpleNamespace(
                config=None,
                profile=None,
                cwd=None,
                binding=[],
                dry_run=False,
                remove=False,
                host="claude-code",
                store_only=True,
                data_dir=None,
                backup_dir=Path("/mnt/d/b"),
                no_backups=False,
                project="p",
            )
            real = platform_support.filesystem_type

            def kind(path: Any) -> str | None:
                return "9p" if str(path).startswith("/mnt/d") else real(path)

            with (
                mock.patch.dict(os.environ, {"HOME": tmp}),
                mock.patch.object(Path, "home", return_value=Path(tmp)),
                mock.patch.object(platform_support, "filesystem_type", side_effect=kind),
            ):
                with self.assertRaises(LocalError) as caught:
                    setup_host.run(args)
            self.assertEqual("backup_dir_unsupported", caught.exception.code)
            self.assertEqual([], list(Path(tmp).iterdir()))  # nothing was made


class StoreSide:
    """The far side of the relay, real: MemoryKing on this machine in a scratch home."""

    def __init__(self, root: Path):
        self.home = root / "s"
        self.home.mkdir()
        self.spawned: list[list[str]] = []

    def argv(self, spec: str, python: str | None, *args: str) -> list[str]:
        kind, _, name = spec.partition(":")
        if kind not in {"wsl", "docker"} or not relay_client.NAME.fullmatch(name):
            raise LocalError("relay_invalid")
        self.spawned.append(list(args))
        return [
            "env",
            "-i",
            f"HOME={self.home}",
            f"PATH={os.environ.get('PATH', '/usr/bin:/bin')}",
            f"PYTHONPATH={SRC}",
            "MEMORYKING_SEMANTIC=off",
            "PYTHONDONTWRITEBYTECODE=1",
            "TMPDIR=/tmp",
            "LANG=C.UTF-8",
            sys.executable,
            *args,
        ]

    def mk(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(
            self.argv(SPEC, None, "-m", "memoryking", *args),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if check and done.returncode != 0:
            raise AssertionError(done.stdout + done.stderr)
        return done

    def control(self) -> Path:
        return self.home / ".memoryking" / "default" / "control"

    def record(self) -> dict[str, Any]:
        return json.loads((self.control() / "folders.json").read_text())

    def projects(self) -> dict[str, str]:
        return {key: entry["project"] for key, entry in self.record()["folders"].items()}

    def request(self, operation: str, args: dict[str, Any], token: str | None = None) -> Any:
        from memoryking.adapters.local_client import request

        socket = self.home / ".memoryking" / "default" / "store" / "service.sock"
        owner = (self.control() / "owner.credential").read_text().strip()
        return request(socket, token or owner, operation, args)

    def agent_grants(self) -> dict[str, list[str]]:
        return {
            g["project"]: sorted(g["capabilities"])
            for g in self.request("grants", {})["items"]
            if g["principal"] == "agent"
            and g["valid_now"]
            and not g["project"].startswith("_user_")
        }

    def stop(self) -> None:
        self.mk("--profile", "default", "stop", check=False)


class WindowsSide:
    """The Windows machine's own answers, for the duration of a `with`."""

    def __init__(self, root: Path, store: StoreSide):
        self.root = root / "w"  # C:\Users\Ann
        self.local = self.root / "AppData" / "Local"  # there on every Windows profile
        self.local.mkdir(parents=True)
        self.store = store
        self.stack = contextlib.ExitStack()

    def spelled(self, path: Path) -> str:
        relative = Path(path).relative_to(self.root)
        return "C:\\Users\\Ann" + "".join("\\" + part for part in relative.parts)

    def key(self, path: Path) -> str:
        return folders.windows_key(self.spelled(path))

    def __enter__(self) -> WindowsSide:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")}
        env.pop("CLAUDE_PROJECT_DIR", None)
        env["LOCALAPPDATA"] = str(self.local)
        for patch in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(Path, "home", return_value=self.root),
            mock.patch.object(folders, "WINDOWS", True),
            mock.patch.object(folders, "spelled", self.spelled),
            mock.patch.object(relay_client, "store_argv", self.store.argv),
            mock.patch.object(setup_windows, "choose", return_value=("wsl", "Ubuntu", ["WSL2"])),
            mock.patch.object(setup_windows, "claude_version", return_value=(2, 1, 330)),
        ):
            self.stack.enter_context(patch)
        return self

    def __exit__(self, *exc: object) -> None:
        self.stack.close()

    # --- the entry points --------------------------------------------------------------

    def setup(self, cwd: Path, **values: Any) -> tuple[int, str]:
        args = SimpleNamespace(
            host="claude-code",
            project=None,
            profile=None,
            principal="agent",
            data_dir=None,
            expires=None,
            task=None,
            binding=[],
            scope="user",
            cwd=cwd,
            backend=None,
            wheel=None,
            image=None,
            dashboard_port=None,
            backup_dir=None,
            no_backups=False,
            no_semantic=True,
            no_hooks=False,
            no_prompt_hook=False,
            no_user_preferences=False,
            user_environment=False,
            register=False,
            remove=False,
            dry_run=False,
        )
        for name, value in values.items():
            setattr(args, name, value)

        def install(kind: str, name: str, args: object, say: dict[str, str]) -> None:
            say["install"] = "the same version is on the store side"  # its pip, replaced

        out = io.StringIO()
        with (
            mock.patch.object(setup_windows, "install", side_effect=install),
            contextlib.redirect_stdout(out),
        ):
            code = setup_windows.run(args)
        return code, out.getvalue()

    def hook_words(self, kind: str) -> list[str]:
        """The arguments Claude Code passes for one of the hooks setup wrote, as written."""
        settings = json.loads((self.root / ".claude" / "settings.json").read_text())
        for groups in settings["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    words = hook.get("args", [])
                    if "hook" in words and words[words.index("hook") + 1] == kind:
                        self.assert_shell_free(hook)
                        return list(words[2:])  # after `-m memoryking.hook_cli`
        raise AssertionError(f"no {kind} hook")

    @staticmethod
    def assert_shell_free(hook: dict[str, Any]) -> None:
        assert hook["command"] == sys.executable and hook["args"][:2] == [
            "-m",
            "memoryking.hook_cli",
        ]

    def hook(self, kind: str, folder: Path, **event: Any) -> tuple[int, str, str]:
        body = {
            "hook_event_name": {
                "prompt": "UserPromptSubmit",
                "session-end": "SessionEnd",
                "pre-compact": "PreCompact",
            }.get(kind, "SessionStart"),
            "session_id": "sess-" + folder.name,
            # Claude Code on Windows sends C:\...; here the same folder as this machine names
            # it, and `folders.spelled` gives it its Windows spelling once it is resolved.
            "cwd": str(folder),
            **event,
        }
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(body).encode()), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        closers: list[Any] = []
        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(hook_cli.atexit, "register", side_effect=closers.append),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = hook_cli.main(self.hook_words(kind))
        for close in closers:
            close()
        return code, out.getvalue(), err.getvalue()

    def bridge(self, folder: Path, calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        """The bridge as setup registered it, started in `folder` (CLAUDE_PROJECT_DIR)."""
        from memoryking.adapters import stdio

        lines: list[dict[str, Any]] = [
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
        for number, (name, arguments) in enumerate(calls, 1):
            lines.append(
                {
                    "jsonrpc": "2.0",
                    "id": number,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
            )
        raw = "".join(json.dumps(line) + "\n" for line in lines).encode()
        stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        opened: list[relay_client.RelayEndpoint] = []

        def connect(*args: Any, **kwargs: Any) -> Any:
            endpoint, credential = relay_client.connect(*args, **kwargs)
            opened.append(endpoint)
            return endpoint, credential

        words = self.bridge_words()
        with (
            mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(folder)}),
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(stdio, "connect", side_effect=connect),
        ):
            code = stdio.main(words)
        for endpoint in opened:
            endpoint.close()
        assert code == 0, code
        stdout.flush()
        replies = stdout.buffer.getvalue().decode().splitlines()  # type: ignore[attr-defined]
        return [json.loads(line)["result"] for line in replies][1:]

    def bridge_words(self) -> list[str]:
        return self.printed_bridge[self.printed_bridge.index("mcp") + 1 :]

    printed_bridge: list[str] = []

    def folders_command(self, *words: str) -> tuple[int, str, str]:
        from memoryking import __main__

        out, err = io.StringIO(), io.StringIO()
        argv = ["memoryking", "--relay", SPEC, "--relay-profile", "default", "folders", *words]
        with (
            mock.patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = __main__.main()
        return code, out.getvalue(), err.getvalue()


def transcript(path: Path, *texts: str) -> Path:
    with path.open("w", encoding="utf-8") as handle:
        for number, text in enumerate(texts):
            role = "user" if number % 2 == 0 else "assistant"
            content: Any = text if role == "user" else [{"type": "text", "text": text}]
            handle.write(
                json.dumps({"type": role, "message": {"role": role, "content": content}}) + "\n"
            )
    return path


class WindowsCase(unittest.TestCase):
    """One per-folder Windows setup, shared by the tests of a class (a store side costs time)."""

    windows: WindowsSide
    store: StoreSide

    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="mk-w-", dir="/tmp")
        root = Path(cls.temp.name)
        cls.store = StoreSide(root)
        cls.windows = WindowsSide(root, cls.store)
        cls.app = make_repo(cls.windows.root / "src" / "App")
        (cls.app / "lib").mkdir()
        cls.windows.__enter__()
        try:
            cls.code, cls.printed = cls.windows.setup(cls.app)
        except BaseException:
            cls.tearDownClass()
            raise
        captured = [line for line in cls.printed.splitlines() if line.startswith("claude mcp")]
        entry = json.loads(subprocess_list(captured[0])[-1]) if captured else None
        WindowsSide.printed_bridge = [entry["command"], *entry["args"]] if entry else []

    @classmethod
    def tearDownClass(cls) -> None:
        cls.windows.__exit__(None, None, None)
        cls.store.stop()
        cls.temp.cleanup()


def subprocess_list(line: str) -> list[str]:
    """Split a command printed for Command Prompt (`subprocess.list2cmdline`) back into words."""
    words, word, quoted, slashes, started = [], "", False, 0, False
    for char in line:
        if char == "\\":
            slashes += 1
            continue
        if char == '"':
            word += "\\" * (slashes // 2)
            if slashes % 2:
                word += '"'
            else:
                quoted = not quoted
            slashes, started = 0, True
            continue
        word += "\\" * slashes
        slashes = 0
        if char in " \t" and not quoted:
            if word or started:
                words.append(word)
            word, started = "", False
        else:
            word += char
    word += "\\" * slashes
    if word or started:
        words.append(word)
    return words


@POSIX_STORE
class PerFolderSetupTests(WindowsCase):
    def test_setup_without_a_project_reaches_its_summary_and_connects_this_folder(self):
        self.assertEqual(0, self.code, self.printed)
        for line in (
            "store and daemon: the same version is on the store side; created at ",
            "scheduled backups: on: a backup every 1d into ",
            "(on the store side, wsl:Ubuntu)",
            "agent credential: issued agent.credential",
            r"c:\users\ann\src\app is project app",
            "session hooks: created ",
            "undo: memoryking setup claude-code --remove",
            "MemoryKing works: wsl:Ubuntu, project app",
        ):
            self.assertIn(line, self.printed)
        self.assertEqual("app", self.store.projects()[r"c:\users\ann\src\app"])
        self.assertTrue(self.store.record()["folders"][r"c:\users\ann\src\app"]["granted"])
        self.assertIn("--per-folder", WindowsSide.printed_bridge)
        self.assertNotIn("--project", WindowsSide.printed_bridge)
        for kind in ("session-start", "prompt", "pre-compact", "session-end"):
            words = self.windows.hook_words(kind)
            self.assertIn("--per-folder", words)
            self.assertNotIn("--project", words)
        # nothing of the store side is written on this side: no path, credential or record
        written = "\n".join(
            p.read_text(errors="replace") for p in self.windows.root.rglob("*") if p.is_file()
        )
        self.assertNotIn(str(self.store.home), written)
        self.assertNotIn((self.store.control() / "agent.credential").read_text().strip(), written)

    def test_backups_are_scheduled_by_the_store_sides_own_setup(self):
        config = (self.store.home / ".memoryking" / "config.toml").read_text()
        backups = self.store.home / ".memoryking" / "default" / "backups"
        self.assertIn(f'backup_dir = "{backups}"', config)
        self.assertIn("backup_keep = 14", config)
        self.assertTrue(any(backups.iterdir()), "the first backup is made")
        self.assertIn(f"into {backups}, the newest 14 kept", self.printed)

    def test_the_agent_holds_the_four_capabilities_and_cannot_grant(self):
        for project, capabilities in self.store.agent_grants().items():
            self.assertEqual(NEEDED, capabilities, project)
        endpoint, credential = relay_client.connect(SPEC, None, None, None, "default-agent")
        with endpoint:
            with self.assertRaises(LocalError) as caught:
                endpoint.request(
                    credential.token,
                    "grant",
                    {"principal": "agent", "project": "app", "capabilities": ["admin"]},
                )
            self.assertNotIn("credential", json.dumps(caught.exception.detail))
        self.assertEqual(NEEDED, self.store.agent_grants()["app"])

    def test_each_hook_kind_through_the_relay_files_by_folder(self):
        beta = make_repo(self.windows.root / "src" / "Beta")
        (beta / "deep").mkdir()
        code, out, err = self.windows.hook("session-start", beta / "deep")
        self.assertEqual(0, code, err)
        self.assertEqual("beta", self.store.projects()[r"c:\users\ann\src\beta"])
        log = transcript(
            self.windows.root / "t.jsonl",
            "Which export format for beta?",
            "We settled on the papaya ledger format for the beta export.",
        )
        for kind in ("pre-compact", "session-end"):
            code, _, err = self.windows.hook(
                kind,
                beta,
                transcript_path=str(log),
                last_assistant_message="We settled on the papaya ledger format for beta.",
            )
            self.assertEqual(0, code, err)
            self.assertNotIn("error", err.lower().replace('"errors": 0', ""), err)
        asked = {"prompt": "Which papaya ledger format did we settle on for the beta export?"}
        code, out, err = self.windows.hook("prompt", beta, **asked)
        self.assertEqual(0, code, err)
        self.assertIn("papaya", out, err)
        code, out, err = self.windows.hook("prompt", self.app / "lib", **asked)
        self.assertNotIn("papaya", out, err)
        # the save hooks' cursor is kept on this side, beside nothing of the store's
        cursors = self.windows.local / "MemoryKing" / "hook-cursors"
        self.assertTrue(any(p.suffix == ".json" for p in cursors.iterdir()))
        self.assertEqual(NEEDED, self.store.agent_grants()["beta"])

    def test_a_service_older_than_the_upgraded_store_side_is_restarted_there(self):
        # The store side's package is upgraded (by hand, or by setup when the old service could
        # not be stopped) and its service still runs the old code: the relay a hook starts,
        # which is the new package, restarts it.
        from memoryking import daemon

        store = self.store.home / ".memoryking" / "default" / "store"
        self.windows.hook("session-start", self.app)
        record = json.loads((store / daemon.RECORD).read_text())
        (store / daemon.RECORD).write_text(json.dumps({**record, "version": "0.1.0"}))
        code, _, err = self.windows.hook("session-start", self.app)
        self.assertEqual((0, ""), (code, err))
        daemon.await_restart(store, 60)
        found = daemon.service(store)
        self.assertEqual(
            ("current", __version__, True), (found["state"], found["version"], found["on_demand"])
        )
        self.assertNotEqual(record["pid"], found["pid"])
        self.assertIn("service", self.store.mk("--profile", "default", "doctor").stdout)

    def test_the_bridge_through_the_relay_files_by_folder(self):
        gamma = make_repo(self.windows.root / "src" / "Gamma")
        (saved,) = self.windows.bridge(
            gamma, [("remember", {"text": "Gamma uses a quince retry."})]
        )
        self.assertFalse(saved["isError"], saved)
        (found,) = self.windows.bridge(gamma, [("recall", {"query": "quince retry"})])
        self.assertIn("quince", found["content"][0]["text"])
        (elsewhere,) = self.windows.bridge(self.app, [("recall", {"query": "quince retry"})])
        self.assertNotIn("Gamma uses", elsewhere["content"][0]["text"])
        self.assertIn("no_relevant_memory", elsewhere["content"][0]["text"])
        self.assertEqual("gamma", self.store.projects()[r"c:\users\ann\src\gamma"])

    def test_a_folder_never_joins_an_existing_project_by_name(self):
        self.store.request(
            "grant", {"principal": "someone", "project": "delta", "capabilities": ["read"]}
        )
        delta = make_repo(self.windows.root / "src" / "Delta")
        code, _, err = self.windows.hook("session-start", delta)
        self.assertEqual(0, code, err)
        made = self.store.projects()[r"c:\users\ann\src\delta"]
        self.assertRegex(made, r"^delta-[0-9a-f]{6}$")
        self.assertNotIn("delta", self.store.agent_grants())

    def test_the_relay_makes_projects_only_for_the_agent_and_only_for_windows_folders(self):
        before = self.store.projects()
        grants = self.store.request("grants", {})["items"]
        windows = folders.encode_key(self.windows.key(self.windows.root / "src" / "Eta"))
        cases = (
            ("default", windows, "folder_project_unavailable"),  # the owner's own relay
            ("default-agent", folders.encode_key("/home/ann/app"), "folder_path_unsupported"),
            ("default-agent", folders.encode_key(str(self.store.home)), "folder_path_unsupported"),
        )
        for profile, encoded, code in cases:
            endpoint, _ = relay_client.connect(SPEC, None, None, None, profile, folder=encoded)
            with endpoint:
                with self.assertRaises(LocalError) as caught:
                    endpoint.folder_project()
            self.assertEqual(code, caught.exception.code, profile)
        self.assertEqual(before, self.store.projects())
        self.assertEqual(grants, self.store.request("grants", {})["items"])  # none was made

    def test_hooks_that_meet_a_new_folder_together_make_one_project(self):
        encoded = folders.encode_key(self.windows.key(self.windows.root / "src" / "Epsilon"))
        found: list[str] = []

        def go() -> None:
            endpoint, _ = relay_client.connect(
                SPEC, None, None, None, "default-agent", folder=encoded
            )
            with endpoint:
                found.append(endpoint.folder_project())

        threads = [threading.Thread(target=go) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(["epsilon"] * 3, found)
        self.assertEqual(1, list(self.store.projects().values()).count("epsilon"))

    def test_folders_list_point_and_remove_from_windows(self):
        zeta = make_repo(self.windows.root / "src" / "Zeta")
        code, out, err = self.windows.folders_command("point", str(zeta / "sub"), "app")
        self.assertEqual(0, code, err)
        self.assertIn(r"folder: c:\users\ann\src\zeta", out)
        self.assertEqual("app", self.store.projects()[r"c:\users\ann\src\zeta"])
        code, out, err = self.windows.folders_command("list")
        self.assertEqual(0, code, err)
        self.assertIn(r"c:\users\ann\src\app  ->  app  [created]", out)
        self.assertIn(r"c:\users\ann\src\zeta  ->  app  [pointed]", out)
        code, out, err = self.windows.folders_command("list", "--json")
        listed = {i["folder"]: i for i in json.loads(out)["items"]}
        self.assertIsNotNone(listed[r"c:\users\ann\src\app"]["exists"])  # seen on this side
        code, out, err = self.windows.folders_command("remove", str(zeta))
        self.assertEqual(0, code, err)
        self.assertNotIn(r"c:\users\ann\src\zeta", self.store.projects())
        code, out, err = self.windows.folders_command("remove", str(zeta))
        self.assertNotEqual(0, code)
        self.assertIn("folder_unknown", err)


@POSIX_STORE
class LimitTests(WindowsCase):
    def test_full_record_makes_no_new_project(self):
        path = self.store.control() / "folders.json"
        before = path.read_text()
        data = json.loads(before)
        for number in range(folders.MAX_FOLDERS):
            data["folders"][f"c:\\filler\\f{number}"] = {
                "project": f"f{number}",
                "origin": "pointed",
                "granted": True,
                "since": 1,
            }
        path.write_text(json.dumps(data))
        try:
            code, out, err = self.windows.hook(
                "session-start", make_repo(self.windows.root / "Full")
            )
            self.assertEqual((0, ""), (code, out))
            self.assertIn("folder_project_unavailable", err)
        finally:
            path.write_text(before)

    def test_revoked_agent_is_not_revived_by_a_new_folder(self):
        for project in self.store.agent_grants():
            self.store.mk(
                "--profile", "default", "credential", "revoke", "agent", "--project", project
            )
        code, out, err = self.windows.hook("session-start", make_repo(self.windows.root / "Late"))
        self.assertEqual((0, ""), (code, out))
        self.assertIn("folder_project_unavailable", err)
        self.assertNotIn(r"c:\users\ann\late", self.store.projects())
        self.assertEqual({}, self.store.agent_grants())


@POSIX_STORE
class DryRunAndRemovalTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="mk-wr-", dir="/tmp")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.store = StoreSide(root)
        self.addCleanup(self.store.stop)
        self.windows = WindowsSide(root, self.store)
        self.app = make_repo(self.windows.root / "src" / "App")

    def snapshot(self) -> list[str]:
        return sorted(str(p.relative_to(self.windows.root)) for p in self.windows.root.rglob("*"))

    def test_a_dry_run_without_a_project_says_everything_and_touches_neither_side(self):
        before = self.snapshot()
        with self.windows:
            code, printed = self.windows.setup(self.app, dry_run=True)
        self.assertEqual(0, code, printed)
        for line in (
            "[dry run] scheduled backups: would be on ",
            "into ~/.memoryking/default/backups, the newest 14 kept (on the store side, wsl:Ubuntu)",
            r"(c:\users\ann\src\app first), by the owner credential on the store side",
            "[dry run] session hooks: ",
        ):
            self.assertIn(line, printed)
        self.assertNotIn("MemoryKing works", printed)
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], list(self.store.home.iterdir()))

    def test_a_refused_setup_leaves_no_folder_behind(self):
        before = self.snapshot()
        with self.windows:
            with self.assertRaises(LocalError) as caught:
                self.windows.setup(self.app, backup_dir=PureWindowsPath(r"D:\backups"))
        self.assertEqual("backup_dir_unsupported", caught.exception.code)
        self.assertEqual(before, self.snapshot())

    def test_remove_takes_memorykings_empty_folders_even_when_no_hook_ever_ran(self):
        before = self.snapshot()
        mine = self.windows.local / "MemoryKing"
        with self.windows:
            code, printed = self.windows.setup(self.app, user_environment=False)
            self.assertEqual(0, code, printed)
            self.assertTrue((mine / "setup" / "claude-code.json").is_file())
            self.assertFalse((mine / "hook-cursors").exists())  # no hook has run
            code, removed = self.windows.setup(self.app, remove=True)
            self.assertEqual(0, code, removed)
        self.assertFalse(mine.exists(), removed)
        self.assertEqual(before, self.snapshot())

    def test_remove_keeps_a_folder_that_holds_a_file_of_the_users(self):
        mine = self.windows.local / "MemoryKing"
        with self.windows:
            self.assertEqual(0, self.windows.setup(self.app, user_environment=False)[0])
            (mine / "setup" / "notes.txt").write_text("not ours")
            self.assertEqual(0, self.windows.setup(self.app, remove=True)[0])
        self.assertEqual(["notes.txt"], [p.name for p in (mine / "setup").iterdir()])

    def test_remove_leaves_nothing_of_memorykings_on_the_windows_side_but_says_what_it_keeps(self):
        before = self.snapshot()
        settings = self.windows.root / ".claude" / "settings.json"
        with self.windows:
            code, printed = self.windows.setup(self.app, user_environment=False)
            self.assertEqual(0, code, printed)
            log = transcript(self.windows.root / "t.jsonl", "Hello.", "The kiln runs at noon.")
            code, _, err = self.windows.hook("session-end", self.app, transcript_path=str(log))
            self.assertEqual(0, code, err)
            log.unlink()
            cursors = self.windows.local / "MemoryKing" / "hook-cursors"
            self.assertTrue(any(cursors.iterdir()))
            (cursors / "notes.txt").write_text("a file of the user's, not a cursor")
            self.assertTrue(settings.is_file())
            code, removed = self.windows.setup(self.app, remove=True)
            self.assertEqual(0, code, removed)
            self.assertIn("hook cursors removed: ", removed)
            self.assertIn("1 other file(s) there kept", removed)
            self.assertIn("The store side is kept as well, with its folder record", removed)
            self.assertEqual(["notes.txt"], [p.name for p in cursors.iterdir()])
            (cursors / "notes.txt").unlink()
            code, again = self.windows.setup(self.app, remove=True)
            self.assertEqual(0, code, again)
        self.assertEqual(before, self.snapshot())
        self.assertFalse(settings.exists())
        # the store side keeps the store, its record and its backups
        self.assertIn(r"c:\users\ann\src\app", self.store.projects())


@POSIX_STORE
class ExistingEntryTests(unittest.TestCase):
    """Claude Code on Windows already has a MemoryKing entry: setup reads it there and the store
    side goes on with the store it uses. The entries are written as Claude Code writes them."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="mk-we-", dir="/tmp")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.store = StoreSide(root)
        self.addCleanup(self.stop)
        self.windows = WindowsSide(root, self.store)
        self.app = make_repo(self.windows.root / "src" / "App")
        self.data = self.store.home / "mk"
        self.windows.__enter__()
        self.addCleanup(self.windows.__exit__, None, None, None)
        self.file = self.windows.root / ".claude.json"
        self.settings = self.windows.root / ".claude" / "settings.json"

    def stop(self) -> None:
        for name in ("default", "work"):
            self.store.mk("--profile", name, "stop", check=False)

    def old_store(self) -> None:
        """A store made by hand on the store side: no profile, hooks or backups."""
        store, control = self.data / "store", self.data / "control"
        self.store.mk("init", "--store", str(store), "--control", str(control))
        words = ["-m", "memoryking", "serve", "--store", str(store), "--control", str(control)]
        serving = subprocess.Popen(
            self.store.argv(SPEC, None, *words),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 30
            while not (store / "service.sock").exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.store.mk(
                *("credential", "issue", "agent", "--socket", str(store / "service.sock")),
                *("--credential", str(control / "owner.credential"), "--project", "demo"),
                *("--capabilities", "capture,read", "--output", str(control / "agent.credential")),
            )
        finally:
            serving.terminate()
            serving.wait(30)

    def direct(self) -> dict[str, Any]:
        """Registered by hand to run in WSL2, from an older guide's command."""
        words = ["-d", "Ubuntu", "--exec", "/home/ann/venv/bin/python", "-m"]
        words += ["memoryking.adapters.stdio", "--socket", str(self.data / "store/service.sock")]
        words += ["--credential", str(self.data / "control/agent.credential")]
        return {"type": "stdio", "command": "wsl.exe", "args": [*words, "--project", "demo"]}

    @staticmethod
    def relayed(profile: str, *more: str, spec: str = SPEC) -> dict[str, Any]:
        words = ["-m", "memoryking", "mcp", "--relay", spec, "--relay-profile", profile]
        return {"type": "stdio", "command": "C:\\py\\python.exe", "args": [*words, *more]}

    def record(
        self, user: dict[str, Any] | None = None, projects: dict[str, Any] | None = None
    ) -> bytes:
        data: dict[str, Any] = {
            "projects": {k: {"mcpServers": {"memoryking": v}} for k, v in (projects or {}).items()}
        }
        if user is not None:
            data["mcpServers"] = {"memoryking": user}
        self.file.write_text(json.dumps(data))
        return self.file.read_bytes()

    def stores(self) -> list[Path]:
        found = self.store.home.rglob("store.sqlite")
        return [p.parent for p in found if "backups" not in p.parts]

    def words(self) -> list[str]:
        return self.windows.hook_words("session-start")

    def test_a_folders_entry_that_runs_in_wsl_is_adopted_with_one_store(self):
        self.old_store()
        original = self.record(None, {"C:/Users/Ann/src/App": self.direct()})
        _, dry = self.windows.setup(self.app, dry_run=True)
        self.assertIn("existing installation: found a MemoryKing MCP entry", dry)
        self.assertIn(str(self.data / "store/service.sock"), dry)
        self.assertFalse(self.settings.exists())
        self.assertFalse((self.store.home / ".memoryking").exists())

        code, done = self.windows.setup(self.app)
        self.assertEqual(0, code)
        self.assertIn(f"its store {self.data / 'store'}", done)
        self.assertIn("project demo", done.splitlines()[-1])
        self.assertIn("--scope user", done)  # the tools in every other folder
        self.assertEqual([self.data / "store"], self.stores())
        self.assertEqual(original, self.file.read_bytes())
        self.assertEqual("default-agent", self.words()[self.words().index("--relay-profile") + 1])
        self.assertNotIn("--project", self.words())
        record = json.loads((self.data / "control/folders.json").read_text())["folders"]
        self.assertEqual("demo", record[self.windows.key(self.app)]["project"])
        self.assertEqual(0, self.windows.hook("session-start", self.app)[0])

        before = self.settings.read_bytes()
        _, again = self.windows.setup(self.app)
        self.assertIn("unchanged", again)
        self.assertEqual(before, self.settings.read_bytes())
        self.assertEqual([self.data / "store"], self.stores())
        with mock.patch.object(Path, "cwd", return_value=self.app):
            compared = "".join(hook_check.relay_store(SPEC, "default-agent"))
        self.assertIn("the hooks use one store", compared)
        _, gone = self.windows.setup(self.app, remove=True)
        self.assertIn("was not written by this setup", gone)
        self.assertEqual(original, self.file.read_bytes())
        self.assertFalse(self.settings.exists())

    def test_a_users_entry_keeps_its_profile_and_project(self):
        self.store.mk("--profile", "work", "setup", "generic", "--project", "demo")
        original = self.record(self.relayed("work-agent", "--project", "demo"))
        code, done = self.windows.setup(self.app)
        self.assertEqual(0, code)
        self.assertIn("(profile work)", done)
        self.assertIn("left as it is; it differs", done)  # its Python is not this one
        self.assertNotIn("--register to have it done", done)
        self.assertEqual("work-agent", self.words()[self.words().index("--relay-profile") + 1])
        self.assertEqual("demo", self.words()[self.words().index("--project") + 1])
        self.assertEqual([self.store.home / ".memoryking/work/store"], self.stores())
        self.assertEqual(original, self.file.read_bytes())

    def test_another_folders_entry_says_which_store_is_in_use(self):
        self.old_store()
        self.record(None, {"C:/Users/Ann/src/Old": self.direct()})
        with mock.patch.object(folders, "exists_here", return_value=True):
            self.windows.setup(self.app)
        self.assertEqual([self.data / "store"], self.stores())
        record = json.loads((self.data / "control/folders.json").read_text())["folders"]
        self.assertEqual(
            {"c:\\users\\ann\\src\\old": "demo", self.windows.key(self.app): "app"},
            {k: v["project"] for k, v in record.items()},
        )

    def refused(self, code: str, **values: Any) -> LocalError:
        with self.assertRaises(LocalError) as caught:
            self.windows.setup(self.app, **values)
        self.assertEqual(code, caught.exception.code)
        self.assertFalse(self.settings.exists())
        return caught.exception

    def test_each_refusal_comes_from_the_store_side_with_what_it_found(self):
        self.record(self.relayed("nobody-agent", "--per-folder"))
        gone = self.refused("existing_store_missing")
        self.assertEqual("nobody-agent", gone.detail["profile"])
        self.assertIn(".claude.json", gone.detail["entry"])
        self.assertEqual([], self.stores())
        self.record(self.relayed("x-agent", "--project", "demo", spec="wsl:Debian"))
        other = self.refused("existing_entry_differs")
        self.assertEqual("wsl:Debian", other.detail["backend"])
        self.record(self.relayed("x-agent", "--project", "demo"))
        self.refused("existing_entry_differs", project="elsewhere")
        self.old_store()
        broken = self.direct()
        broken["args"][-3] = "relative.credential"
        self.record(broken)
        self.refused("existing_entry_unresolved")

    def test_the_entry_chooses_the_back_end_when_none_is_named(self):
        self.record(self.relayed("nobody-agent", "--per-folder"))
        with mock.patch.object(setup_windows, "choose", return_value=("wsl", "Ubuntu", [])) as seen:
            self.refused("existing_store_missing")
        seen.assert_called_once_with(SPEC)

    def test_what_cannot_be_read_is_said_with_the_store_first(self):
        self.file.write_text("{broken")
        _, printed = self.windows.setup(self.app, dry_run=True)
        note = next(line for line in printed.splitlines() if line.startswith("note: "))
        self.assertIn("could not be read as JSON", note)
        self.assertIn("~/.memoryking/default/store on wsl:Ubuntu", note)

    def test_doctor_tells_two_stores_apart(self):
        self.store.mk("--profile", "work", "setup", "generic", "--project", "demo")
        self.store.mk("setup", "generic", "--project", "demo")
        self.record(self.relayed("work-agent", "--project", "demo"))
        with mock.patch.object(Path, "cwd", return_value=self.app):
            split = "".join(hook_check.relay_store(SPEC, "default-agent"))
            self.assertIn("FAIL store", split)
            self.assertIn("memory is split in two", split)
            self.record(self.relayed("work-agent", "--project", "demo", spec="docker:mk"))
            self.assertIn("FAIL store", "".join(hook_check.relay_store(SPEC, "default-agent")))
            self.file.unlink()
            self.assertIn("no memoryking entry", hook_check.relay_store(SPEC, "default-agent")[0])


if __name__ == "__main__":
    unittest.main()
