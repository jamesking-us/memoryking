"""`memoryking setup` on an installation that already exists, through real processes.

The installation is made the way a field installation was: a store made by hand (`init`,
`serve`, `credential issue`) with records in it and its word index in an older version's format,
an `[mcp_servers.memoryking]` entry in Codex's config.toml in the shape an older guide gave
(`python -m memoryking.adapters.stdio --socket ... --credential ... --project ...`), no hooks, no
backups and no profile. One `memoryking setup codex` must upgrade it without a second store, its
`grep` must work with no manual reindex, and `doctor` must report its hooks."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED
from memoryking.setup_existing import bridge_options

NOTES = [
    "The payment_retry worker uses backoff_ms 250 on staging.",
    "Deploys go out on Tuesdays after the standup.",
    "The payment_retry worker gives up after five attempts.",
]


class BridgeOptionsTests(unittest.TestCase):
    def test_the_bridge_is_recognised_in_every_form_it_was_written_in(self):
        old = bridge_options(
            "/x/bin/python",
            ["-m", "memoryking.adapters.stdio", "--socket", "/s/service.sock", "--credential",
             "/c/agent.credential", "--project", "demo", "--profile", "lean"],
        )  # fmt: skip
        self.assertEqual(("/s/service.sock", "/c/agent.credential", "demo"),
                         (old.socket, old.credential, old.project))  # fmt: skip
        now = bridge_options("memoryking", ["mcp", "--store-profile", "w-agent", "--per-folder"])
        self.assertEqual(("w-agent", True), (now.store_profile, now.per_folder))
        module = bridge_options("/x/python", ["-m", "memoryking", "mcp", "--project", "p"])
        self.assertEqual("p", module.project)
        path = bridge_options("/home/u/.local/bin/memoryking", ["mcp", "--project", "p"])
        self.assertEqual("p", path.project)
        relay = bridge_options("memoryking", ["mcp", "--relay", "wsl:Ubuntu", "--per-folder"])
        self.assertEqual("wsl:Ubuntu", relay.relay)
        self.assertIsNone(bridge_options("other", []))
        self.assertIsNone(bridge_options("npx", ["some-memory-server", "mcp"]))


class OldInstallation(unittest.TestCase):
    """A home of its own with a store made by hand (also for `test_setup_claude`); no tests."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-old-")
        self.home = Path(self.temp.name)
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")},
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("PYTHONPATH", None)
        self.env.pop("CODEX_HOME", None)
        self.env.pop("GROK_HOME", None)
        self.env.pop("CLAUDE_CONFIG_DIR", None)
        self.data = self.home / "mk"
        self.store, self.control = self.data / "store", self.data / "control"
        self.socket = self.store / "service.sock"
        self.agent = self.control / "agent.credential"
        self.codex = self.home / ".codex" / "config.toml"
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.stop)

    def stop(self):
        for name in ("default", "work"):
            self.mk("--profile", name, "stop", check=False)

    def mk(self, *args, check=True, stdin=""):
        done = subprocess.run(
            [sys.executable, "-m", "memoryking", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=self.env,
            cwd=self.home,
            timeout=90,
        )
        if check:
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done

    def old_store(self):
        """A store made by hand with records, its index in the older format, and an agent
        credential with fewer capabilities than the memory tools use now. Nothing else: no
        profile, hooks or backups."""
        self.mk("init", "--store", str(self.store), "--control", str(self.control))
        serving = subprocess.Popen(
            [sys.executable, "-m", "memoryking", "serve", "--store", str(self.store),
             "--control", str(self.control)],
            env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            deadline = time.monotonic() + 30
            while not self.socket.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            owner = ["--socket", str(self.socket), "--credential", str(self.control / "owner.credential")]  # fmt: skip
            self.mk("credential", "issue", "agent", *owner, "--project", "demo",
                    "--capabilities", "capture,read", "--output", str(self.agent))  # fmt: skip
            for number, text in enumerate(NOTES):
                self.mk("capture", "--socket", str(self.socket), "--credential", str(self.agent),
                        "--project", "demo", "--source", "codex", "--event", f"e{number}",
                        "--text", text)  # fmt: skip
        finally:
            serving.terminate()
            serving.wait(30)
        # The word index as an older version left it: raw text, no statistics, no state row.
        with sqlite3.connect(self.store / "store.sqlite") as db:
            ids = [r[0] for r in db.execute("SELECT id FROM observations ORDER BY position")]
            for ident, text in zip(ids, NOTES, strict=True):
                db.execute("UPDATE lexical SET text=? WHERE id=?", (text, ident))
            for table in ("lexical_terms", "lexical_projects", "lexical_state"):
                db.execute(f"DELETE FROM {table}")

    def old_installation(self, entry=None, config=None):
        """`old_store`, and the Codex entry an older guide gave."""
        self.old_store()
        config = config or self.codex
        config.parent.mkdir(parents=True)
        args = entry or [
            "-m", "memoryking.adapters.stdio", "--socket", str(self.socket),
            "--credential", str(self.agent), "--project", "demo", "--profile", "lean",
        ]  # fmt: skip
        text = (
            'model = "x"\n\n[mcp_servers.memoryking]\n'
            f"command = {json.dumps(sys.executable)}\n"
            f"args = [{', '.join(json.dumps(a) for a in args)}]\n"
        )
        config.write_text(text)
        return text.encode()

    def lexical_state(self):
        with sqlite3.connect(f"file:{self.store / 'store.sqlite'}?mode=ro", uri=True) as db:
            row = db.execute("SELECT state FROM lexical_state").fetchone()
        return row[0] if row else "legacy"


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX setup with its store and daemon")
class ExistingInstallationTests(OldInstallation):
    def test_one_setup_upgrades_it_with_one_store_and_grep_works_without_a_reindex(self):
        original = self.old_installation()
        self.assertEqual("legacy", self.lexical_state())
        dry = self.mk("setup", "codex", "--dry-run").stdout
        self.assertIn(f"existing installation: found a MemoryKing MCP entry in {self.codex}", dry)
        self.assertIn(f"existing store at {self.store} kept", dry)
        self.assertIn(f"would keep {self.agent}", dry)
        self.assertNotIn("created at", dry)
        self.assertFalse((self.home / ".memoryking").exists(), "a dry run writes nothing")

        done = self.mk("setup", "codex").stdout
        self.assertIn("existing installation: found a MemoryKing MCP entry", done)
        self.assertIn("profile default created for it", done)
        self.assertIn("existing entry kept, not written", done)
        self.assertIn("now also holds checkpoint, handoff", done)
        self.assertIn("turned on for this existing store", done)
        self.assertIn("exact tokenizer:", done)
        # One store: the entry's, under the profiles setup made for it, and none other.
        self.assertEqual(original, self.codex.read_bytes())
        self.assertFalse((self.home / ".memoryking" / "default").exists())
        config = (self.home / ".memoryking" / "config.toml").read_text()
        self.assertIn(f'store = "{self.store}"', config)
        self.assertIn(f'credential = "{self.agent}"', config)
        self.assertEqual(2, config.count(f'store = "{self.store}"'))
        hooks = json.loads((self.home / ".codex" / "hooks.json").read_text())["hooks"]
        command = hooks["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("--profile default-agent", command)
        self.assertIn("--project demo", command)
        self.assertTrue(list((self.data / "backups").glob("backup-*")))

        # grep answers at once, while the daemon rebuilds the old index by itself, and after.
        found = json.loads(
            self.mk("--profile", "default-agent", "grep", "--project", "demo", "payment_retry",
                    "--json").stdout
        )  # fmt: skip
        self.assertEqual(2, found["matched"]["records"])
        deadline = time.monotonic() + 30
        while self.lexical_state() != "current" and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertEqual("current", self.lexical_state())
        after = json.loads(
            self.mk("--profile", "default-agent", "grep", "--project", "demo", "payment_retry",
                    "--json").stdout
        )  # fmt: skip
        self.assertEqual(2, after["matched"]["records"])
        self.assertNotIn("lexical_index", after)

        # The hooks and the memory tools use one store, and doctor says so.
        doctor = self.mk("doctor", "--host", "codex").stdout
        self.assertIn("pre-compact, prompt, session-end, session-start, turn", doctor)
        self.assertIn("the memory tools and the hooks use the same store", doctor)
        store_doctor = self.mk("--profile", "default", "doctor").stdout
        self.assertIn("codex hooks", store_doctor)
        self.assertIn("main: current (lexical-v2)", store_doctor)

        again = self.mk("setup", "codex").stdout
        self.assertIn("unchanged", again)
        self.assertIn("kept (the existing entry's; valid for project demo)", again)
        self.assertFalse((self.home / ".memoryking" / "default").exists())

        gone = self.mk("setup", "codex", "--project", "demo", "--remove").stdout
        self.assertIn("hooks deleted", gone)
        self.assertEqual(original, self.codex.read_bytes())
        self.assertFalse((self.home / ".codex" / "hooks.json").exists())
        self.assertTrue((self.store / "store.sqlite").exists())

    def test_an_entry_whose_store_is_gone_is_refused_and_nothing_is_written(self):
        self.codex.parent.mkdir()
        original = (
            '[mcp_servers.memoryking]\ncommand = "memoryking"\n'
            'args = ["mcp", "--socket", "/nowhere/store/service.sock", "--credential", '
            '"/nowhere/control/agent.credential", "--project", "demo"]\n'
        ).encode()
        self.codex.write_bytes(original)
        for extra in ((), ("--dry-run",)):
            done = self.mk("setup", "codex", *extra, check=False)
            self.assertNotEqual(0, done.returncode)
            self.assertIn("existing_store_missing", done.stderr)
        self.assertEqual(original, self.codex.read_bytes())
        self.assertFalse((self.home / ".memoryking").exists())
        self.assertFalse((self.home / ".codex" / "hooks.json").exists())

    def test_a_store_of_another_profile_or_another_project_is_refused_not_guessed(self):
        original = self.old_installation()
        project = self.mk("setup", "codex", "--project", "elsewhere", check=False)
        self.assertNotEqual(0, project.returncode)
        self.assertIn("existing_entry_differs", project.stderr)
        # Its store has a profile now: asking for another one is refused.
        self.mk("setup", "codex", "--no-hooks")
        named = self.mk("--profile", "work", "setup", "codex", check=False)
        self.assertNotEqual(0, named.returncode)
        self.assertIn("existing_entry_other_profile", named.stderr)
        self.assertEqual(original, self.codex.read_bytes())
        self.assertFalse((self.home / ".memoryking" / "work").exists())

    def test_without_a_profile_the_entry_names_a_new_one_with_profile(self):
        self.old_installation()
        done = self.mk("--profile", "work", "setup", "codex").stdout
        self.assertIn("profile work created for it", done)
        hooks = (self.home / ".codex" / "hooks.json").read_text()
        self.assertIn("--profile work-agent", hooks)
        self.assertFalse((self.home / ".memoryking" / "work").exists())

    def test_an_entry_naming_a_profile_is_adopted_with_that_profile(self):
        self.old_installation()
        self.mk("--profile", "work", "setup", "codex", "--no-hooks")
        self.codex.write_text(
            '[mcp_servers.memoryking]\ncommand = "memoryking"\n'
            'args = ["mcp", "--store-profile", "work-agent", "--project", "demo"]\n'
        )
        done = self.mk("setup", "codex").stdout
        self.assertIn("(profile work)", done)
        self.assertIn("--profile work-agent", (self.home / ".codex" / "hooks.json").read_text())
        self.assertFalse((self.home / ".memoryking" / "default").exists())
        refused = self.mk("--profile", "default", "setup", "codex", check=False)
        self.assertIn("existing_entry_other_profile", refused.stderr)

    def test_grok_build_setup_adopts_the_same_way(self):
        grok = self.home / ".grok" / "config.toml"
        original = self.old_installation(config=grok)
        done = self.mk("setup", "grok-build").stdout
        self.assertIn(f"found a MemoryKing MCP entry in {grok}", done)
        self.assertIn("existing entry kept, not written", done)
        self.assertEqual(original, grok.read_bytes())
        self.assertFalse((self.home / ".memoryking" / "default").exists())
        hooks = (self.home / ".grok" / "hooks" / "memoryking.json").read_text()
        self.assertIn("--profile default-agent", hooks)


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX setup with its store and daemon")
class CodexDoctorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-cxd-")
        self.home = Path(self.temp.name)
        self.cwd = self.home / "proj"
        self.cwd.mkdir()
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")},
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("PYTHONPATH", None)
        self.env.pop("CODEX_HOME", None)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.mk("--profile", "default", "stop", check=False))

    def mk(self, *args, check=True):
        done = subprocess.run(
            [sys.executable, "-m", "memoryking", *args],
            capture_output=True,
            text=True,
            env=self.env,
            cwd=self.cwd,
            timeout=180,
        )
        if check:
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done

    def test_doctor_replays_two_codex_sessions_through_its_hooks(self):
        self.mk("setup", "codex", "--project", "demo")
        done = self.mk("doctor", "--host", "codex", "--replay-hooks")
        self.assertIn("pass second SessionStart", done.stdout)
        self.assertIn("carried the first session's fact", done.stdout)
        self.assertIn("hooks replay: pass", done.stdout)
        # With only Codex's hooks here, --replay-hooks alone replays them.
        self.assertIn("hooks replay: pass", self.mk("doctor", "--replay-hooks").stdout)

    def test_doctor_names_a_connector_without_hooks(self):
        self.mk("setup", "codex", "--project", "demo", "--no-hooks")
        done = self.mk("doctor", "--host", "codex", check=False)
        self.assertEqual(1, done.returncode)
        self.assertIn("hooks: none found", done.stdout)
        store = self.mk("--profile", "default", "doctor", check=False).stdout
        self.assertIn("WARN  codex hooks", store)
        self.assertIn("no MemoryKing hooks", store)


if __name__ == "__main__":
    unittest.main()
