"""One setup, one project per folder: the record, the hooks, the bridge and the commands,
through real processes and a real daemon (no model, no network)."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from memoryking import folders
from memoryking.adapters.local_client import request
from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED
from memoryking.domain.local import LocalError

NEEDED = ["capture", "checkpoint", "handoff", "read"]


def make_repo(path: Path) -> Path:
    """A directory that git would call a repository (no `git` binary is used anywhere)."""
    (path / ".git").mkdir(parents=True)
    return path


class RepositoryRootTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-root-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))

    def test_a_subdirectory_is_its_repository_and_a_plain_directory_is_itself(self):
        repo = make_repo(self.root / "app")
        deep = repo / "src" / "pkg"
        deep.mkdir(parents=True)
        self.assertEqual(repo, folders.repository_root(deep, self.root / "nohome"))
        plain = self.root / "notes"
        plain.mkdir()
        self.assertEqual(plain, folders.repository_root(plain, self.root / "nohome"))
        self.assertEqual(plain, folders.repository_root(plain / "missing", self.root / "x").parent)

    def worktree(self, repo: Path, name: str, forged: bool = False) -> Path:
        private = repo / ".git" / "worktrees" / name
        private.mkdir(parents=True)
        tree = self.root / name
        tree.mkdir()
        (tree / ".git").write_text(f"gitdir: {private}\n")
        (private / "commondir").write_text("../..\n")
        target = tree / ".git" if not forged else self.root / "elsewhere" / ".git"
        (private / "gitdir").write_text(f"{target}\n")
        return tree

    def test_a_linked_worktree_is_its_main_repository(self):
        repo = make_repo(self.root / "app")
        tree = self.worktree(repo, "feature")
        (tree / "sub").mkdir()
        self.assertEqual(repo, folders.repository_root(tree, self.root / "nohome"))
        self.assertEqual(repo, folders.repository_root(tree / "sub", self.root / "nohome"))

    def test_a_git_file_that_the_repository_does_not_confirm_is_its_own_folder(self):
        repo = make_repo(self.root / "app")
        tree = self.worktree(repo, "stranger", forged=True)
        self.assertEqual(tree, folders.repository_root(tree, self.root / "nohome"))
        loose = self.root / "loose"
        loose.mkdir()
        (loose / ".git").write_text(f"gitdir: {repo / '.git'}\n")  # no commondir: not a worktree
        self.assertEqual(loose, folders.repository_root(loose, self.root / "nohome"))

    def test_a_repository_at_the_home_directory_does_not_swallow_the_folders_under_it(self):
        home = make_repo(self.root / "home")
        (home / "notes").mkdir()
        self.assertEqual(home / "notes", folders.repository_root(home / "notes", home))
        self.assertEqual(home, folders.repository_root(home, home))

    def test_names_satisfy_the_project_rules_and_avoid_what_is_taken(self):
        names = folders.project_name(Path("/x/My App (v2)"), set())
        self.assertEqual("My-App-v2", names[0])
        self.assertTrue(names[1].startswith("My-App-v2-"))
        self.assertEqual("folder", folders.project_name(Path("/"), set())[0])
        self.assertFalse(folders.project_name(Path("/x/_user_bob"), set())[0].startswith("_user_"))
        self.assertNotIn("app", folders.project_name(Path("/x/app"), {"app"}))


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX store and its daemon")
class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-fld-")
        self.home = Path(os.path.realpath(self.temp.name))
        self.env = {
            **{
                k: v
                for k, v in os.environ.items()
                if not k.startswith("MEMORYKING_") and k != "CLAUDE_PROJECT_DIR"
            },
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("PYTHONPATH", None)
        self.env.pop("CODEX_HOME", None)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.stop)
        self.work = self.home / "work"
        self.work.mkdir()

    def stop(self):
        self.mk("--profile", "default", "stop", check=False)

    def repo(self, *parts: str) -> Path:
        return make_repo(self.work.joinpath(*parts))

    def mk(self, *args, stdin="", check=True, env=None, cwd=None):
        done = subprocess.run(
            [sys.executable, "-m", "memoryking", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env or self.env,
            cwd=cwd or self.home,
            timeout=60,
        )
        if check:
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done

    def setup_in(self, directory: Path, *extra: str, host: str = "claude-code"):
        return self.mk("setup", host, *extra, cwd=directory)

    def control(self) -> Path:
        return self.home / ".memoryking" / "default" / "control"

    def record(self) -> dict:
        return json.loads((self.control() / "folders.json").read_text())

    def projects(self) -> dict[str, str]:
        return {path: e["project"] for path, e in self.record()["folders"].items()}

    def owner(self):
        socket = self.home / ".memoryking" / "default" / "store" / "service.sock"
        return socket, (self.control() / "owner.credential").read_text().strip()

    def grants(self):
        socket, owner = self.owner()
        return request(socket, owner, "grants", {})["items"]

    def settings_commands(self, base: Path | None = None) -> dict[str, str]:
        path = (base or self.home) / ".claude" / "settings.json"
        out = {}
        for groups in json.loads(path.read_text())["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    kind = hook["command"].split(" hook ")[1].split()[0]
                    out[kind] = hook["command"]
        return out

    def run_hook(
        self, kind: str, directory: Path, extra: dict | None = None, commands=None, env=None
    ):
        command = (commands or self.settings_commands())[kind]
        event = {
            "hook_event_name": {"prompt": "UserPromptSubmit", "session-end": "SessionEnd"}.get(
                kind, "SessionStart"
            ),
            "session_id": "sess-" + directory.name,
            "cwd": str(directory),
            **(extra or {}),
        }
        return subprocess.run(
            command,
            shell=True,
            input=json.dumps(event),
            capture_output=True,
            text=True,
            env=env or self.env,
            cwd=self.home,
            timeout=60,
        )

    def bridge(self, directory: Path, calls, env=None, *extra):
        lines = [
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
        done = self.mk(
            "mcp",
            "--store-profile",
            "default-agent",
            "--per-folder",
            "--profile",
            "lean",
            *extra,
            stdin="".join(json.dumps(line) + "\n" for line in lines),
            cwd=directory,
            env=env,
        )
        return [json.loads(line)["result"] for line in done.stdout.splitlines()][1:]

    def say(self, directory: Path, text: str, env=None):
        (result,) = self.bridge(directory, [("remember", {"text": text})], env)
        self.assertFalse(result["isError"], result)

    def recall(self, directory: Path, query: str) -> str:
        (result,) = self.bridge(directory, [("recall", {"query": query})])
        return result["content"][0]["text"]

    # --- the person's setup ----------------------------------------------------------

    def test_two_repositories_after_one_setup_keep_their_records_apart_by_bridge_and_hooks(self):
        alpha, beta = self.repo("alpha"), self.repo("beta")
        done = self.setup_in(alpha)
        self.assertIn(f"{alpha} is project alpha", done.stdout)
        commands = self.settings_commands()
        self.assertTrue(all("--per-folder" in c and "--user-level" in c for c in commands.values()))
        self.assertTrue(all("--project" not in c for c in commands.values()))
        self.say(alpha, "The alpha service retries with a kiwi backoff.")
        self.say(beta, "The beta service retries with a mango backoff.")
        self.assertIn("kiwi", self.recall(alpha, "retries backoff"))
        self.assertNotIn("mango", self.recall(alpha, "retries backoff"))
        self.assertIn("mango", self.recall(beta, "retries backoff"))
        self.assertNotIn("kiwi", self.recall(beta, "retries backoff"))
        # the hooks save into the folder's project too, and brief from it
        ended = self.run_hook(
            "session-end",
            beta,
            {"last_assistant_message": "We settled on the papaya export format for beta."},
        )
        self.assertEqual(0, ended.returncode, ended.stderr)
        asked = "Which papaya export format did we settle on for the export?"
        found = self.run_hook("prompt", beta, {"prompt": asked})
        self.assertIn("papaya", found.stdout, found.stderr)
        elsewhere = self.run_hook("prompt", alpha, {"prompt": asked})
        self.assertNotIn("papaya", elsewhere.stdout)
        self.assertNotIn("papaya", self.recall(alpha, "settled export format"))
        self.assertEqual(
            {str(alpha): "alpha", str(beta): "beta"},
            self.projects(),
        )

    def test_a_worktree_and_a_subdirectory_use_their_repositorys_project(self):
        repo = self.repo("app")
        self.setup_in(repo)
        sub = repo / "src" / "deep"
        sub.mkdir(parents=True)
        private = repo / ".git" / "worktrees" / "wt"
        private.mkdir(parents=True)
        tree = self.work / "app-wt"
        tree.mkdir()
        (tree / ".git").write_text(f"gitdir: {private}\n")
        (private / "commondir").write_text("../..\n")
        (private / "gitdir").write_text(f"{tree / '.git'}\n")
        self.say(repo, "The app deploys on Thursdays with the kiwi pipeline.")
        self.assertIn("kiwi", self.recall(sub, "deploys pipeline"))
        self.assertIn("kiwi", self.recall(tree, "deploys pipeline"))
        self.run_hook("session-start", sub)
        self.run_hook("session-start", tree)
        self.assertEqual({str(repo): "app"}, self.projects())

    def test_two_folders_with_one_name_get_two_projects(self):
        first, second = self.repo("one", "app"), self.repo("two", "app")
        self.setup_in(first)
        self.say(first, "First app keeps the kiwi secret.")
        self.say(second, "Second app keeps the mango secret.")
        names = self.projects()
        self.assertEqual("app", names[str(first)])
        self.assertRegex(names[str(second)], r"^app-[0-9a-f]{6}$")
        self.assertNotIn("mango", self.recall(first, "secret"))
        self.assertNotIn("kiwi", self.recall(second, "secret"))

    def test_a_folder_never_joins_a_project_made_with_project_by_its_name(self):
        shared = self.repo("elsewhere")
        self.setup_in(shared, "--project", "demo")
        (said,) = self.bridge_named(
            "demo", [("remember", {"text": "The demo vault code is kiwi."})]
        )
        self.assertFalse(said["isError"], said)
        folder = self.repo("demo")
        self.setup_in(folder)  # per-folder, in a folder whose name is that of the project
        self.assertRegex(self.projects()[str(folder)], r"^demo-[0-9a-f]{6}$")
        self.assertNotIn("kiwi", self.recall(folder, "vault code"))
        # and a stranger's project that holds records but no grant is not adopted either
        socket, owner = self.owner()
        request(
            socket,
            owner,
            "grant",
            {"principal": "other", "project": "stray", "capabilities": ["capture", "read"]},
        )
        # nor one that holds records but that no agent can reach (an owner's own project)
        self.mk(
            "--profile",
            "default",
            "capture",
            "--project",
            "ghost",
            "--text",
            "Ghost holds the kiwi vault code.",
        )
        ghost = self.repo("ghost")
        self.say(ghost, "Hello from a folder named ghost.")
        self.assertRegex(self.projects()[str(ghost)], r"^ghost-[0-9a-f]{6}$")
        self.assertNotIn("kiwi", self.recall(ghost, "vault code"))
        again = self.repo("stray")
        self.say(again, "Hello from a folder named stray.")
        self.assertRegex(self.projects()[str(again)], r"^stray-[0-9a-f]{6}$")

    def bridge_named(self, project: str, calls):
        lines = [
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
        done = self.mk(
            "mcp",
            "--store-profile",
            "default-agent",
            "--project",
            project,
            stdin="".join(json.dumps(line) + "\n" for line in lines),
        )
        return [json.loads(line)["result"] for line in done.stdout.splitlines()][1:]

    def test_list_point_and_remove(self):
        one, two = self.repo("one"), self.repo("two")
        self.setup_in(one)
        self.say(one, "Project one holds the kiwi note.")
        self.say(two, "Project two holds the mango note.")
        listing = self.mk("--profile", "default", "folders", "--json")
        items = {i["folder"]: i for i in json.loads(listing.stdout)["items"]}
        self.assertEqual(["one", "two"], [items[str(p)]["project"] for p in (one, two)])
        self.assertEqual({"created"}, {i["origin"] for i in items.values()})
        plain = self.mk("--profile", "default", "folders").stdout
        self.assertIn(f"{one}  ->  one", plain)
        # point two at one's project: it is briefed from there, and the agent is granted on it
        self.mk("--profile", "default", "folders", "point", str(two), "one")
        self.assertEqual(
            "pointed",
            json.loads(self.mk("--profile", "default", "folders", "--json").stdout)["items"][1][
                "origin"
            ],
        )
        self.assertIn("kiwi", self.recall(two, "note"))
        # point a folder at a name that is new: it is made and granted
        three = self.repo("three")
        self.mk("--profile", "default", "folders", "point", str(three), "fresh-name")
        self.assertEqual("fresh-name", self.projects()[str(three)])
        self.say(three, "Fresh holds the papaya note.")
        # remove: the entry goes, the project and its memory stay
        self.mk("--profile", "default", "folders", "remove", str(three))
        self.assertNotIn(str(three), self.projects())
        self.assertIn("fresh-name", {g["project"] for g in self.grants()})
        gone = self.mk("--profile", "default", "folders", "remove", str(three), check=False)
        self.assertEqual("folder_unknown", json.loads(gone.stderr)["error"])
        bad = self.mk(
            "--profile", "default", "folders", "point", str(three), "_user_x", check=False
        )
        self.assertNotEqual(0, bad.returncode)

    def test_the_agent_holds_what_it_held_before_and_cannot_grant(self):
        alpha, beta = self.repo("alpha"), self.repo("beta")
        self.setup_in(alpha)
        self.say(beta, "Opening beta makes its project.")
        rows = [
            g
            for g in self.grants()
            if g["principal"] == "agent" and not g["project"].startswith("_user_")
        ]
        self.assertEqual({"alpha", "beta"}, {r["project"] for r in rows})
        for row in rows:
            self.assertEqual(NEEDED, row["capabilities"])
            self.assertIsNone(row["expires"])
        socket, _ = self.owner()
        agent = (self.control() / "agent.credential").read_text().strip()
        for attempt in (
            {"principal": "agent", "project": "gamma", "capabilities": NEEDED},
            {"principal": "agent", "project": "alpha", "capabilities": ["admin", "review"]},
            {"principal": "mallory", "project": "alpha", "capabilities": ["read"]},
        ):
            with self.assertRaises(LocalError):
                request(socket, agent, "grant", attempt)
        with self.assertRaises(LocalError):
            request(socket, agent, "grants", {})

    def test_the_agents_expiry_is_kept_for_the_projects_it_is_granted_later(self):
        alpha, beta = self.repo("alpha"), self.repo("beta")
        self.setup_in(alpha, "--expires", "30d")
        self.say(beta, "Opening beta later.")
        expiries = {g["project"]: g["expires"] for g in self.grants() if g["principal"] == "agent"}
        self.assertIsNotNone(expiries["alpha"])
        self.assertEqual(expiries["alpha"], expiries["beta"])

    def test_a_revoked_agent_is_not_brought_back_by_opening_a_folder(self):
        alpha, beta = self.repo("alpha"), self.repo("beta")
        self.setup_in(alpha)
        for g in self.grants():
            if g["principal"] == "agent":
                self.mk(
                    "--profile",
                    "default",
                    "credential",
                    "revoke",
                    "agent",
                    "--project",
                    g["project"],
                )
        started = self.run_hook("session-start", beta)
        self.assertEqual((0, ""), (started.returncode, started.stdout))
        self.assertIn("folder_project_unavailable", started.stderr)
        self.assertNotIn("beta", self.projects().values())
        self.assertFalse([g for g in self.grants() if g["principal"] == "agent"])

    def test_project_setup_makes_the_commands_it_always_made(self):
        self.setup_in(self.home, "--project", "demo", "--task", "t1")
        commands = self.settings_commands()
        launcher = f'"{sys.executable}" -m memoryking.hook_cli'
        base = f"{launcher} --profile default-agent hook"
        if commands["session-start"].startswith("memoryking-hook"):
            base = "memoryking-hook --profile default-agent hook"
        self.assertEqual(
            f"{base} session-start --host claude --project demo --task t1 --tools mcp",
            commands["session-start"],
        )
        self.assertEqual(
            f"{base} prompt --host claude --project demo --tools mcp", commands["prompt"]
        )
        self.assertEqual(
            f"{base} session-end --host claude --project demo --task t1", commands["session-end"]
        )
        self.assertEqual(
            f"{base} pre-compact --host claude --project demo --task t1", commands["pre-compact"]
        )
        done = self.setup_in(self.home, "--project", "demo", host="generic")
        self.assertIn("--project demo --profile lean", done.stdout)
        self.assertNotIn("per-folder", done.stdout)
        self.assertFalse((self.control() / "folders.json").exists())

    def test_generic_and_codex_per_folder(self):
        repo = self.repo("g")
        done = self.setup_in(repo, host="generic")
        self.assertIn("--per-folder --profile lean", done.stdout)
        codex = self.setup_in(repo, host="codex")
        self.assertIn("--per-folder", (self.home / ".codex" / "config.toml").read_text())
        hooks = json.loads((self.home / ".codex" / "hooks.json").read_text())
        text = json.dumps(hooks)
        self.assertIn("--per-folder --user-level", text)
        self.assertIn("is project g", codex.stdout)

    def test_dry_run_and_remove_in_per_folder_mode(self):
        repo = self.repo("d")
        dry = self.mk("setup", "claude-code", "--dry-run", cwd=repo)
        self.assertIn("granted on a project of its own for each folder", dry.stdout)
        self.assertIn("--per-folder", dry.stdout)
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".memoryking").exists())
        original = b'{"theme": "dark"}\n'
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "settings.json").write_bytes(original)
        self.setup_in(repo)
        removed = self.mk("setup", "claude-code", "--remove", cwd=repo)
        self.assertIn("restored", removed.stdout)
        self.assertIn("undo", self.setup_in(repo).stdout)
        self.mk("setup", "claude-code", "--remove", cwd=repo)
        self.assertEqual(original, (self.home / ".claude" / "settings.json").read_bytes())

    # --- the hooks of a directory ----------------------------------------------------

    def test_a_user_level_hook_is_silent_where_the_directory_has_its_own(self):
        own, other = self.repo("own"), self.repo("other")
        self.setup_in(other)
        self.say(own, "Own repo remembers the papaya export format.")
        asked = {"prompt": "Which papaya export format does the repo remember for export?"}
        user = self.settings_commands()
        self.assertIn("papaya", self.run_hook("prompt", own, asked).stdout)
        self.setup_in(own, "--scope", "project")  # the directory's own hooks, same project
        mine = self.settings_commands(own)
        self.assertNotIn("--user-level", mine["prompt"])
        self.assertEqual("", self.run_hook("prompt", own, asked, user).stdout)
        self.assertEqual("", self.run_hook("session-start", own, None, user).stdout)
        self.assertIn("papaya", self.run_hook("prompt", own, asked, mine).stdout)
        sub = own / "src"
        sub.mkdir()
        self.assertEqual("", self.run_hook("prompt", sub, asked, user).stdout)
        # where the directory has none, the user-level hook still briefs
        self.say(other, "Other repo remembers the papaya export format too.")
        self.assertIn("papaya", self.run_hook("prompt", other, asked, user).stdout)
        # a hook that saves says nothing and stores nothing when silent
        quiet = self.run_hook(
            "session-end", own, {"last_assistant_message": "Zebra zebra last words."}, user
        )
        self.assertEqual((0, "", ""), (quiet.returncode, quiet.stdout, quiet.stderr))
        self.assertNotIn("Zebra", self.recall(own, "last words"))

    def test_an_older_user_level_project_hook_is_silent_where_the_directory_has_its_own(self):
        home_repo = self.repo("old")
        self.setup_in(home_repo, "--project", "demo")
        self.mk(
            "mcp", "--store-profile", "default-agent", "--project", "demo", stdin="", check=False
        )
        user = self.settings_commands()
        asked = {"prompt": "Which papaya export format does the old repo remember for export?"}
        self.assertNotIn("--user-level", user["prompt"])
        self.say_demo("The old repo remembers the papaya export format.")
        self.assertIn("papaya", self.run_hook("prompt", home_repo, asked, user).stdout)
        self.setup_in(home_repo, "--scope", "project")  # the directory's own, per folder
        self.assertEqual("", self.run_hook("prompt", home_repo, asked, user).stdout)
        # the same command written in both places is not told apart: it speaks as it always did
        self.setup_in(home_repo, "--project", "demo", "--scope", "project")
        self.assertIn("papaya", self.run_hook("prompt", home_repo, asked, user).stdout)

    def say_demo(self, text):
        (said,) = self.bridge_named("demo", [("remember", {"text": text})])
        self.assertFalse(said["isError"], said)

    # --- the folder of a session -----------------------------------------------------

    def test_the_bridge_prefers_the_hosts_project_directory_and_then_its_own(self):
        alpha, beta = self.repo("alpha"), self.repo("beta")
        self.setup_in(alpha)
        self.say(
            beta, "Beta holds the kiwi note.", env={**self.env, "CLAUDE_PROJECT_DIR": str(beta)}
        )
        in_alpha = self.recall(alpha, "note")
        self.assertNotIn("kiwi", in_alpha)
        (found,) = self.bridge(
            alpha, [("recall", {"query": "note"})], {**self.env, "CLAUDE_PROJECT_DIR": str(beta)}
        )
        self.assertIn("kiwi", found["content"][0]["text"])
        self.assertEqual({"alpha", "beta"}, set(self.projects().values()))

    def test_a_hook_stays_with_the_folder_the_host_started_the_session_in(self):
        alpha, beta = self.repo("alpha"), self.repo("beta")
        self.setup_in(alpha)
        self.say(alpha, "We settled on the quince ledger format for the harbour export.")
        asked = {"prompt": "Which quince ledger format did we settle on for the harbour export?"}
        # the session started in alpha and a command moved to beta: the hook stays with alpha,
        # where the memory tools of that session are
        started = {**self.env, "CLAUDE_PROJECT_DIR": str(alpha)}
        moved = self.run_hook("prompt", beta, asked, env=started)
        self.assertIn("quince", moved.stdout, moved.stderr)
        self.assertEqual({"alpha"}, set(self.projects().values()))
        # a session that starts in beta is beta's
        own = self.run_hook("prompt", beta, asked)
        self.assertNotIn("quince", own.stdout)
        self.assertEqual({"alpha", "beta"}, set(self.projects().values()))

    # --- a new folder seen twice at once ---------------------------------------------

    def test_hooks_that_meet_a_new_folder_together_make_one_project(self):
        self.setup_in(self.repo("first"))
        fresh = self.repo("fresh")
        results = []

        def go(kind):
            results.append(self.run_hook(kind, fresh))

        threads = [threading.Thread(target=go, args=("session-start",)) for _ in range(4)]
        threads.append(threading.Thread(target=lambda: self.bridge(fresh, [("recent", {})])))
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual([0] * 4, [r.returncode for r in results], [r.stderr for r in results])
        self.assertEqual({"first", "fresh"}, set(self.projects().values()))
        agent = [
            g["project"]
            for g in self.grants()
            if g["principal"] == "agent" and not g["project"].startswith("_user_")
        ]
        self.assertEqual(["first", "fresh"], sorted(agent, key=["first", "fresh"].index))

    def test_a_prompt_hook_that_cannot_finish_the_grant_in_time_adds_nothing(self):
        import fcntl  # POSIX only, like this class: at the top it broke the import on Windows

        self.setup_in(self.repo("first"))
        fresh = self.repo("fresh")
        lock = os.open(self.control() / "folders.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)  # another process is in the middle of a grant
        started = time.monotonic()
        done = self.run_hook(
            "prompt",
            fresh,
            {"prompt": "Which papaya export format did we settle on for the export?"},
            {
                "prompt": self.settings_commands()["prompt"] + " --deadline 0.5",
            },
        )
        self.assertEqual((0, ""), (done.returncode, done.stdout))
        self.assertIn("deadline_exceeded", done.stderr)
        self.assertLess(time.monotonic() - started, 8)
        self.assertNotIn(str(fresh), self.projects())

    def test_a_stopped_grant_is_finished_by_the_next_hook_without_a_second_project(self):
        self.setup_in(self.repo("first"))
        fresh = self.repo("fresh")
        data = self.record()
        data["folders"][str(fresh)] = {
            "project": "fresh",
            "origin": "created",
            "granted": False,
            "since": 1,
        }
        (self.control() / "folders.json").write_text(json.dumps(data))
        self.assertEqual(0, self.run_hook("session-start", fresh).returncode)
        self.assertEqual("fresh", self.projects()[str(fresh)])
        self.assertTrue(self.record()["folders"][str(fresh)]["granted"])
        self.assertEqual(2, len(self.projects()))

    def test_a_damaged_record_makes_the_hook_say_nothing_and_name_the_problem(self):
        repo = self.repo("a")
        self.setup_in(repo)
        (self.control() / "folders.json").write_text("{not json")
        done = self.run_hook("session-start", repo)
        self.assertEqual((0, ""), (done.returncode, done.stdout))
        self.assertIn("folder_record_invalid", done.stderr)


class RefusalTests(unittest.TestCase):
    def test_the_hint_names_where_a_project_per_folder_works(self):
        from memoryking.domain.hints import hint

        # Windows works through its store side (tests/test_windows_paths.py); the shared
        # PostgreSQL profile still needs --project.
        self.assertIn("Windows", hint("per_folder_unsupported"))
        self.assertIn("PostgreSQL profile pass --project", hint("per_folder_unsupported"))

    def test_a_relayed_hook_from_posix_is_refused(self):
        """Per-folder through a relay is for a Windows client, whose folder has a Windows key;
        a POSIX client through a relay has none and is refused rather than filed by its path.
        On Windows the folder is accepted, and this relay, which names neither a profile nor
        a socket, is what is refused."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")}
        hook = subprocess.run(
            [
                sys.executable,
                "-m",
                "memoryking.hook_cli",
                "--relay",
                "wsl:x",
                "hook",
                "session-start",
                "--per-folder",
            ],
            input="{}",
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        # Refused on stderr; the exit code is 0, since a host reads 2 from a hook as "block this".
        self.assertEqual(0, hook.returncode)
        refused = "socket_required" if os.name == "nt" else "per_folder_unsupported"
        self.assertEqual(refused, json.loads(hook.stderr)["error"])

    def test_a_bridge_with_a_project_and_per_folder_is_refused(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")}
        both = subprocess.run(
            [
                sys.executable,
                "-m",
                "memoryking",
                "mcp",
                "--per-folder",
                "--project",
                "x",
                "--socket",
                "/nope",
                "--credential",
                "/nope",
            ],
            input="",
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(2, both.returncode)
        self.assertIn("invalid_request", both.stderr)


if __name__ == "__main__":
    unittest.main()
