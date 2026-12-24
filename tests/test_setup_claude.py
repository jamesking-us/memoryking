"""`memoryking setup claude-code` where Claude Code already has a MemoryKing entry.

The entries are written as Claude Code itself writes them (`~/.claude.json`, for the user and per
project, and `.mcp.json`); no `claude` program is needed, and a stand-in plays it where setup runs
it. The store is one made by hand (`test_setup_existing.OldInstallation`), reached through real
processes. The Windows side is in `test_windows_paths`."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_setup_existing

from memoryking import folders, setup_claude
from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED
from memoryking.domain.local import LocalError


def server(*args, command="memoryking", **more):
    return {"type": "stdio", "command": command, "args": list(args), **more}


@unittest.skipUnless(os.name == "posix", "POSIX paths")
class ReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-cr-")
        self.addCleanup(temp.cleanup)
        self.home = Path(os.path.realpath(temp.name))
        self.repo = self.home / "src" / "app"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "lib").mkdir()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def write(self, user=None, projects=None, shared=None, where=None):
        data = {"numStartups": 3, "projects": {}}
        if user is not None:
            data["mcpServers"] = {"memoryking": user}
        for folder, table in (projects or {}).items():
            data["projects"][str(folder)] = {"mcpServers": {"memoryking": table}}
        (where or self.home / ".claude.json").write_text(json.dumps(data))
        if shared is not None:
            (self.repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"memoryking": shared}}))

    def test_each_scope_is_found_and_the_folders_own_come_first(self):
        elsewhere = self.home / "other"
        elsewhere.mkdir()
        self.write(
            server("mcp", "--store-profile", "a", "--per-folder"),
            {
                self.repo: server("mcp", "--store-profile", "b", "--project", "p"),
                elsewhere: server("mcp", "--store-profile", "c", "--project", "q"),
                self.home / "gone": server("mcp", "--store-profile", "d", "--project", "r"),
            },
            server("mcp", "--store-profile", "e", "--project", "s"),
        )
        found = setup_claude.read(self.home, self.repo / "lib")
        self.assertEqual(["local", "project"], [e.scope for e in found.here])
        self.assertEqual("b", found.here[0].options.store_profile)
        self.assertEqual("a", found.user.options.store_profile)
        self.assertEqual([str(elsewhere)], [e.folder for e in found.others])
        self.assertEqual([], found.unread)
        self.assertEqual("user", setup_claude.choose(found, "user", None).entry.scope)
        chosen = setup_claude.choose(found, "project", None)
        self.assertEqual(("local", "p"), (chosen.entry.scope, chosen.project))

    def test_the_configuration_directory_moves_the_file(self):
        moved = self.home / "conf"
        moved.mkdir()
        self.write(server("mcp", "--store-profile", "x", "--per-folder"), where=moved / ".claude.json")  # fmt: skip
        self.assertIsNone(setup_claude.read(self.home, self.repo).user)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(moved)}):
            self.assertIsNotNone(setup_claude.read(self.home, self.repo).user)

    def test_variables_are_expanded_and_an_unset_one_is_not_guessed(self):
        entry = server("mcp", "--store-profile", "${MKP:-work-agent}", "--project", "${MKQ}")
        self.write(entry)
        with mock.patch.dict(os.environ, {"MKQ": "demo"}):
            options = setup_claude.read(self.home, self.repo).user.options
        self.assertEqual(("work-agent", "demo"), (options.store_profile, options.project))
        with self.assertRaises(LocalError) as caught:
            setup_claude.read(self.home, self.repo)
        self.assertEqual("existing_entry_unresolved", caught.exception.code)

    def test_what_cannot_be_followed_is_said_never_raised(self):
        path = self.home / ".claude.json"
        for text in ("{not json", "[]", '{"mcpServers": []}', '{"mcpServers": {"memoryking": 3}}',
                     '{"projects": 7}', '{"mcpServers": {"memoryking": {"type": "http", "url": "u"}}}',
                     '{"mcpServers": {"memoryking": {"command": "npx", "args": ["x"]}}}',
                     '{"mcpServers": {"memoryking": {"command": "memoryking", "args": '
                     '["mcp", "--relay", "wsl:U", "--per-folder"]}}}'):  # fmt: skip
            path.write_text(text)
            found = setup_claude.read(self.home, self.repo)
            self.assertIsNone(found.user, text)
            self.assertEqual(1, len(found.unread), text)
        path.write_text('{"mcpServers": {"other": {"command": "npx"}}}')
        self.assertEqual([], setup_claude.read(self.home, self.repo).unread)

    def test_a_command_given_to_a_shell_as_one_string_is_read(self):
        self.write(
            server("-lc", "exec memoryking mcp --store-profile w --project p", command="/bin/bash")
        )
        self.assertEqual("w", setup_claude.read(self.home, self.repo).user.options.store_profile)


class WindowsCommandTests(unittest.TestCase):
    """How a server that runs in WSL2 or a container is written in Claude Code on Windows."""

    def test_the_store_side_and_its_command_are_told_apart(self):
        far = setup_claude.far_side
        self.assertEqual(
            ("wsl:Ubuntu", ["/v/python", "-m", "memoryking"]),
            far("C:\\Windows\\System32\\wsl.exe", ["-d", "Ubuntu", "--exec", "/v/python", "-m", "memoryking"]),
        )  # fmt: skip
        self.assertEqual(("wsl", ["memoryking", "mcp"]), far("wsl", ["--", "memoryking", "mcp"]))
        self.assertEqual(
            ("docker:mk", ["python", "-m", "x"]),
            far("docker", ["exec", "-i", "mk", "python", "-m", "x"]),
        )
        self.assertIsNone(far("wsl.exe", ["-u", "root", "--exec", "memoryking", "mcp"]))
        self.assertIsNone(far("docker", ["run", "-i", "mk"]))
        self.assertIsNone(far("C:\\py\\python.exe", ["-m", "memoryking", "mcp"]))

    def test_a_back_end_without_a_name_is_the_default_one(self):
        self.assertTrue(setup_claude.same_backend("wsl", "wsl:Ubuntu"))
        self.assertTrue(setup_claude.same_backend("WSL:ubuntu", "wsl:Ubuntu"))
        self.assertFalse(setup_claude.same_backend("wsl:Debian", "wsl:Ubuntu"))
        self.assertFalse(setup_claude.same_backend("docker:memoryking", "wsl:Ubuntu"))

    def test_entries_cross_as_one_plain_word_and_nothing_else_is_accepted(self):
        entry = setup_claude.Entry("local", "C:\\Users\\Ann\\.claude.json", "c:\\src\\café",
                                   ["--store-profile", "x"], command=["secret"])  # fmt: skip
        found = setup_claude.Found([entry], None, [], folder="c:\\src\\café")
        word = setup_claude.encode(found, "user")
        self.assertRegex(word, r"^k[A-Za-z0-9_-]+$")
        back, scope = setup_claude.decode(word)
        self.assertEqual(("user", entry.args), (scope, back.here[0].args))
        self.assertEqual([], back.here[0].command)
        posix = setup_claude.Found([], None, [entry], folder="/home/ann/app")
        for bad in (
            "",
            "k",
            "k!!",
            folders.encode_key("c:\\x"),
            setup_claude.encode(posix, "user"),
        ):
            with self.assertRaises(LocalError, msg=bad):
                setup_claude.decode(bad)


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX setup with its store and daemon")
class ClaudeInstallationTests(test_setup_existing.OldInstallation):
    def setUp(self):
        super().setUp()
        self.file = self.home / ".claude.json"
        self.settings = self.home / ".claude" / "settings.json"
        self.profiles = self.home / ".memoryking" / "config.toml"

    def by_hand(self, project="demo", **more):
        """The entry an older guide gave, as `claude mcp add` stores it."""
        return server("-m", "memoryking.adapters.stdio", "--socket", str(self.socket),
                      "--credential", str(self.agent), "--project", project, "--profile", "lean",
                      command=sys.executable, env={}, **more)  # fmt: skip

    def record(self, user=None, projects=None):
        data = {"numStartups": 12, "oauthAccount": {"kept": True}, "projects": {}}
        if user is not None:
            data["mcpServers"] = {"other": {"type": "http", "url": "https://example.com"}, "memoryking": user}  # fmt: skip
        for folder, table in (projects or {}).items():
            data["projects"][os.path.realpath(folder)] = {
                "allowedTools": [],
                "mcpServers": {"memoryking": table},
            }
        self.file.write_text(json.dumps(data, indent=2))
        return self.file.read_bytes()

    def folder(self, name):
        path = self.home / name
        (path / ".git").mkdir(parents=True)
        return path

    def setup_in(self, folder, *args, check=True):
        return self.mk("setup", "claude-code", "--cwd", str(folder), *args, check=check)

    def hook(self, kind="SessionStart", settings=None):
        hooks = json.loads((settings or self.settings).read_text())["hooks"]
        return hooks[kind][0]["hooks"][0]["command"]

    def projects(self):
        record = json.loads((self.control / "folders.json").read_text())
        return {k: v["project"] for k, v in record["folders"].items()}

    def one_store(self):
        stores = [p for p in self.home.rglob("store.sqlite") if "backups" not in p.parts]
        self.assertEqual([self.store / "store.sqlite"], stores)

    def refused(self, code, *args, folder=None):
        before = sorted(str(p) for p in self.home.rglob("*"))
        for extra in ((), ("--dry-run",)):
            done = self.setup_in(folder or self.home, *args, *extra, check=False)
            self.assertNotEqual(0, done.returncode, done.stdout)
            self.assertIn(f'"error": "{code}"', done.stderr)
        self.assertEqual(before, sorted(str(p) for p in self.home.rglob("*")))

    def test_one_setup_adopts_a_user_entry_with_one_store_afterwards(self):
        self.old_store()
        original = self.record(self.by_hand())
        dry = self.mk("setup", "claude-code", "--dry-run").stdout
        self.assertIn(f"existing installation: found a MemoryKing MCP entry in {self.file} (user", dry)  # fmt: skip
        self.assertIn(f"existing store at {self.store} kept", dry)
        self.assertNotIn("created at", dry)
        self.assertFalse((self.home / ".memoryking").exists(), "a dry run writes nothing")
        self.assertFalse(self.settings.exists())

        done = self.mk("setup", "claude-code").stdout
        self.assertIn("profile default created for it", done)
        self.assertIn("existing entry kept, not written", done)
        self.assertIn("now also holds checkpoint, handoff", done)
        self.assertNotIn("claude mcp add-json", done)
        self.assertEqual(original, self.file.read_bytes())
        self.one_store()
        self.assertIn(f'credential = "{self.agent}"', self.profiles.read_text())
        self.assertIn("--profile default-agent", self.hook())
        self.assertIn("--project demo", self.hook())

        doctor = self.mk("doctor", "--host", "claude-code").stdout
        self.assertIn("the memory tools and the hooks use the same store", doctor)
        self.assertIn("hooks replay: pass", self.mk("doctor", "--host", "claude-code", "--replay-hooks").stdout)  # fmt: skip

        files = (self.settings, self.profiles, self.file, self.agent)
        before = [p.read_bytes() for p in files]
        again = self.mk("setup", "claude-code").stdout
        self.assertIn("session hooks: unchanged", again)
        self.assertIn("kept (the existing entry's; valid for project demo)", again)
        self.assertEqual(before, [p.read_bytes() for p in files])

        gone = self.mk("setup", "claude-code", "--remove").stdout
        self.assertIn("hooks deleted", gone)
        self.assertIn("was not written by this setup", gone)
        self.assertNotIn("claude mcp remove", gone)
        self.assertEqual(original, self.file.read_bytes())
        self.assertFalse(self.settings.exists())
        self.assertTrue((self.store / "store.sqlite").exists())

    def test_an_entry_for_one_folder_keeps_its_project_there_and_other_folders_get_their_own(self):
        """What `claude mcp add` with no scope makes: the tools in one folder only."""
        self.old_store()
        app, second, other = self.folder("app"), self.folder("second"), self.folder("other")
        original = self.record(None, {app: self.by_hand(), second: self.by_hand("two")})
        dry = self.setup_in(app, "--dry-run").stdout
        self.assertIn(f"{app} would keep project demo", dry)
        self.assertFalse((self.home / ".memoryking").exists())
        done = self.setup_in(app).stdout
        self.assertIn(f"(local scope, for {app})", done)
        self.assertIn("claude mcp add-json --scope user", done)  # the tools everywhere else
        self.assertIn("--store-profile default-agent --per-folder", done.replace('", "', " "))
        self.one_store()
        self.assertEqual(original, self.file.read_bytes())
        self.assertNotIn("--project", self.hook())
        self.assertEqual({str(app): "demo", str(second): "two"}, self.projects())
        # The hooks and the tools of the folder meet in one project, with its earlier records.
        found = self.mk("--profile", "default-agent", "grep", "--project", "demo", "payment_retry", "--json")  # fmt: skip
        self.assertEqual(2, json.loads(found.stdout)["matched"]["records"])
        self.setup_in(other)
        self.assertEqual("other", self.projects()[str(other)])
        self.one_store()
        self.assertIn("unchanged", self.setup_in(app).stdout)
        self.assertEqual("demo", self.projects()[str(app)])

    def test_another_folders_entry_says_which_store_is_in_use(self):
        self.old_store()
        app, other = self.folder("app"), self.folder("other")
        self.record(None, {app: self.by_hand()})
        done = self.setup_in(other).stdout
        self.assertIn(f"found a MemoryKing MCP entry in {self.file} (local scope, for {app})", done)
        self.one_store()
        self.assertEqual({str(app): "demo", str(other): "other"}, self.projects())

    def test_a_project_for_every_folder_can_still_be_asked_for(self):
        self.old_store()
        app = self.folder("app")
        self.record(None, {app: self.by_hand()})
        self.setup_in(app, "--project", "demo")
        self.assertIn("--project demo", self.hook())
        self.one_store()

    def test_scope_project_follows_the_folders_entry_and_its_project(self):
        self.old_store()
        app = self.folder("app")
        original = self.record(None, {app: self.by_hand()})
        done = self.setup_in(app, "--scope", "project").stdout
        self.assertIn("existing entry kept, not written", done)
        self.assertIn("--project demo", self.hook(settings=app / ".claude" / "settings.json"))
        self.assertFalse(self.settings.exists())
        self.assertEqual(original, self.file.read_bytes())
        self.one_store()

    def test_scope_project_beside_a_user_entry_may_use_another_project_of_its_store(self):
        self.old_store()
        app = self.folder("app")
        self.record(self.by_hand())
        done = self.setup_in(app, "--scope", "project", "--project", "side").stdout
        self.assertIn("claude mcp add-json --scope local", done)
        self.assertIn("--project side", self.hook(settings=app / ".claude" / "settings.json"))
        self.one_store()
        self.mk("--profile", "default-agent", "grep", "--project", "side", "anything")

    def test_a_shared_file_is_read_and_a_store_inside_its_repository_is_not_trusted(self):
        self.old_store()
        app = self.folder("app")
        shared = app / ".mcp.json"
        shared.write_text(json.dumps({"mcpServers": {"memoryking": self.by_hand()}}))
        (self.home / "mk").rename(app / "mk")
        inside = shared.read_text().replace(str(self.data), str(app / "mk"))
        shared.write_text(inside)
        self.refused("existing_entry_unresolved", folder=app)
        (app / "mk").rename(self.home / "mk")
        shared.write_text(inside.replace(str(app / "mk"), str(self.data)))
        self.assertIn(f"{shared} (project scope)", self.setup_in(app).stdout)
        self.assertEqual({str(app): "demo"}, self.projects())
        self.one_store()

    def test_an_entry_that_runs_as_the_owner_gets_an_agent_for_the_other_folders(self):
        self.old_store()
        app = self.folder("app")
        table = self.by_hand()
        table["args"][table["args"].index(str(self.agent))] = str(self.control / "owner.credential")
        self.record(None, {app: table})
        self.setup_in(app)
        self.assertIn(f'credential = "{self.agent}"', self.profiles.read_text())
        self.assertEqual({str(app): "demo"}, self.projects())
        self.assertIn("unchanged", self.setup_in(app).stdout)

    def test_a_credential_file_named_otherwise_still_serves_every_folder(self):
        self.old_store()
        app = self.folder("app")
        laptop = self.control / "laptop.credential"
        self.agent.rename(laptop)
        table = self.by_hand()
        table["args"][table["args"].index(str(self.agent))] = str(laptop)
        self.record(None, {app: table})
        self.setup_in(app)
        self.assertEqual(laptop.read_text().strip(), self.agent.read_text().strip())
        self.assertIn("unchanged", self.setup_in(app).stdout)
        self.assertEqual({str(app): "demo"}, self.projects())

    def test_registered_by_setup_then_run_again(self):
        """A stand-in `claude` that stores what it is given, as the real one does."""
        tools = self.home / "bin"
        tools.mkdir()
        script = tools / "claude"
        script.write_text(
            f"#!{sys.executable}\nimport json,os,sys\n"
            "p=os.path.expanduser('~/.claude.json')\n"
            "d=json.load(open(p)) if os.path.exists(p) else {}\n"
            "s=d.setdefault('mcpServers',{})\n"
            "if 'memoryking' in s: sys.exit('MCP server memoryking already exists in user config')\n"
            "s['memoryking']=json.loads(sys.argv[-1])\njson.dump(d,open(p,'w'))\n"
        )
        script.chmod(0o755)
        self.env["PATH"] = f"{tools}{os.pathsep}{self.env['PATH']}"
        app = self.folder("app")
        self.assertIn("registered with", self.setup_in(app, "--register").stdout)
        before = (self.file.read_bytes(), self.settings.read_bytes(), self.profiles.read_bytes())
        again = self.setup_in(app, "--register").stdout
        self.assertIn("already registered in", again)
        self.assertIn(", unchanged", again)
        self.assertNotIn("existing installation", again)
        self.assertEqual(before, (self.file.read_bytes(), self.settings.read_bytes(), self.profiles.read_bytes()))  # fmt: skip
        self.assertIn("claude mcp remove memoryking -s user", self.setup_in(app, "--remove").stdout)

    def test_a_store_that_is_gone_is_refused(self):
        self.record(server("mcp", "--socket", "/nowhere/store/service.sock", "--credential",
                           "/nowhere/control/agent.credential", "--project", "demo"))  # fmt: skip
        self.refused("existing_store_missing")
        self.record(server("mcp", "--store-profile", "nobody", "--per-folder"))
        self.refused("existing_store_missing")

    def test_an_entry_whose_store_cannot_be_told_is_refused(self):
        self.record(server("mcp", "--project", "demo"))
        self.refused("existing_entry_unresolved")
        self.record(server("mcp", "--socket", "store/service.sock", "--credential", "c/a.credential",
                           "--project", "demo"))  # fmt: skip
        self.refused("existing_entry_unresolved")

    def test_another_project_or_profile_is_refused(self):
        self.old_store()
        self.record(self.by_hand())
        self.refused("existing_entry_differs", "--project", "elsewhere")
        self.mk("setup", "claude-code", "--no-hooks")
        for extra in ((), ("--dry-run",)):
            done = self.mk("--profile", "work", "setup", "claude-code", *extra, check=False)
            self.assertIn('"error": "existing_entry_other_profile"', done.stderr)
        self.assertFalse((self.home / ".memoryking" / "work").exists())

    def test_one_folders_entry_does_not_move_every_folder_to_another_profile(self):
        self.old_store()
        self.mk("profile", "add", "work", "--store", str(self.store), "--control", str(self.control))  # fmt: skip
        app = self.folder("app")
        self.mk("setup", "claude-code", "--no-hooks")  # a default profile with its own store
        self.record(None, {app: self.by_hand()})
        done = self.setup_in(app, check=False)
        self.assertIn('"error": "existing_entry_other_profile"', done.stderr)
        self.assertFalse(self.settings.exists())

    def test_two_entries_on_two_stores_are_not_guessed_between(self):
        self.old_store()
        app = self.folder("app")
        self.mk("--profile", "work", "setup", "generic", "--project", "x")
        self.record(server("mcp", "--store-profile", "work-agent", "--per-folder"),
                    {app: self.by_hand()})  # fmt: skip
        done = self.setup_in(app, check=False)
        self.assertIn('"error": "existing_entry_unresolved"', done.stderr)
        self.assertIn("other_store", done.stderr)
        self.assertFalse(self.settings.exists())

    def test_a_credential_that_no_longer_works_is_refused(self):
        self.old_store()
        self.agent.write_text("not-a-credential")
        self.record(self.by_hand())
        done = self.mk("setup", "claude-code", check=False)
        self.assertIn('"error": "existing_credential_unusable"', done.stderr)
        self.assertFalse(self.settings.exists())

    def test_a_file_that_cannot_be_read_is_said_with_the_store_before_it_is_made(self):
        self.file.write_text("{broken")
        dry = self.mk("setup", "claude-code", "--dry-run").stdout
        store = self.home / ".memoryking" / "default" / "store"
        self.assertTrue(dry.startswith("note: not all of Claude Code's MCP entries"), dry)
        self.assertIn(str(store), dry.splitlines()[0])
        self.assertFalse(store.exists())
        done = self.mk("setup", "claude-code").stdout
        self.assertIn(f"{self.file} could not be read as JSON", done.splitlines()[0])
        self.assertEqual("{broken", self.file.read_text())

    def test_doctor_reports_two_stores_and_tools_without_hooks(self):
        self.old_store()
        self.mk("setup", "claude-code", "--project", "demo")  # its own new store
        self.record(self.by_hand())
        done = self.mk("doctor", "--host", "claude-code", check=False)
        self.assertEqual(1, done.returncode)
        self.assertIn(
            f"FAIL store: the memory tools use {self.store} but the hooks use", done.stdout
        )
        told = self.mk("doctor", "--host", "claude-code", "--json", check=False)
        self.assertEqual(1, told.returncode)
        report = json.loads(told.stdout)
        self.assertFalse(report["passed"])
        self.assertIn("memoryking setup claude-code", report["next_step"])
        levels = {check["name"]: check["level"] for check in report["checks"]}
        self.assertEqual({"hooks": "ok", "MCP bridge": "ok", "store": "fail"}, levels)
        plain = self.mk("--profile", "default", "doctor", check=False).stdout
        self.assertIn("WARN  claude store", plain)
        told = self.mk("--profile", "default", "doctor", "--json", check=False)
        shown = [line for line in plain.splitlines() if line[:4] in ("OK  ", "WARN", "FAIL")]
        self.assertEqual(len(shown), len(json.loads(told.stdout)["checks"]), plain)
        self.assertIn(
            ("warn", "claude store"),
            [(check["level"], check["name"]) for check in json.loads(told.stdout)["checks"]],
        )
        self.settings.unlink()
        plain = self.mk("--profile", "default", "doctor", check=False).stdout
        self.assertIn("WARN  claude hooks", plain)


if __name__ == "__main__":
    unittest.main()
