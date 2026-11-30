"""Scheduled local backups that `memoryking setup` turns on, through real processes."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from memoryking import backups
from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX setup; Windows setup is its own test")
class SetupBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-bak-")
        self.home = Path(self.temp.name)
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")},
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("PYTHONPATH", None)
        self.addCleanup(self.temp.cleanup)  # runs last: the daemon is stopped first
        self.addCleanup(lambda: self.mk("--profile", "default", "stop", check=False))
        self.data = self.home / ".memoryking" / "default"
        self.config = self.home / ".memoryking" / "config.toml"

    def mk(self, *args, stdin="", check=True):
        done = subprocess.run(
            [sys.executable, "-m", "memoryking", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=self.env,
            timeout=90,
            cwd=self.home,
        )
        if check:
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done

    def setup(self, *extra):
        return self.mk("setup", "claude-code", "--project", "demo", *extra)

    def bridge(self, calls):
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
            "demo",
            "--profile",
            "lean",
            stdin="".join(json.dumps(line) + "\n" for line in lines),
        )
        return [json.loads(line)["result"] for line in done.stdout.splitlines()][1:]

    def doctor_backups(self) -> str:
        done = self.mk("--profile", "default", "doctor")
        return next(row for row in done.stdout.splitlines() if " backups " in row)

    def test_a_fresh_setup_schedules_daily_backups_and_says_where_and_how_far_they_protect(self):
        done = self.setup()
        folder = self.data / "backups"
        line = next(r for r in done.stdout.splitlines() if r.startswith("scheduled backups:"))
        self.assertIn(f"on: a backup every 1d into {folder}, the newest 14 kept", line)
        self.assertIn("does not protect against losing the disk", line)
        self.assertIn("--backup-dir", line)
        self.assertIn("The first backup is made.", line)
        # Both profiles carry the schedule: the hooks and the bridge start the daemon from the
        # agent profile, and the doctor reads it from either.
        text = self.config.read_text()
        self.assertEqual(2, text.count(f'backup_dir = "{folder}"'))
        self.assertEqual(2, text.count('backup_every = "1d"'))
        self.assertEqual(2, text.count("backup_keep = 14"))
        self.assertTrue(self.doctor_backups().startswith("OK"), self.doctor_backups())
        self.assertNotIn("WARN  backups", self.mk("--profile", "default", "doctor").stdout)
        agent = self.mk("--profile", "default-agent", "doctor", check=False).stdout
        self.assertIn("OK    backups", agent)  # the profile the hooks start the daemon from

    def test_a_backup_holds_the_content_and_no_credential_and_keeps_private_modes(self):
        self.setup()
        (made,) = (self.data / "backups").iterdir()
        self.assertEqual(
            {"blob-index", "blobs", "manifest", "store.sqlite"}, {p.name for p in made.iterdir()}
        )
        for path in [self.data / "backups", made, *made.iterdir()]:
            mode = path.stat().st_mode & 0o777
            self.assertEqual(0, mode & 0o077, f"{path} is {oct(mode)}")
        secret = (self.data / "control" / "owner.credential").read_text().strip()
        for path in made.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes())
        self.assertFalse(any(".credential" in p.name for p in made.rglob("*")))

    def test_a_dry_run_shows_the_schedule_and_changes_nothing(self):
        done = self.setup("--dry-run")
        self.assertIn(
            f"[dry run] scheduled backups: on: a backup every 1d into {self.data / 'backups'}",
            done.stdout,
        )
        self.assertFalse((self.home / ".memoryking").exists())

    def test_no_backups_leaves_them_off_and_the_doctor_still_warns(self):
        done = self.setup("--no-backups")
        self.assertIn("scheduled backups: off (--no-backups)", done.stdout)
        self.assertNotIn("backup", self.config.read_text())
        self.assertFalse((self.data / "backups").exists())
        self.assertTrue(self.doctor_backups().startswith("WARN"), self.doctor_backups())

    def test_backup_dir_moves_them_and_may_not_lie_in_the_store_or_control(self):
        elsewhere = self.home / "other-disk"
        done = self.setup("--backup-dir", str(elsewhere))
        self.assertIn(f"into {elsewhere}", done.stdout)
        self.assertEqual(1, len(backups.existing(elsewhere)))
        self.assertFalse((self.data / "backups").exists())
        refused = self.mk(
            "setup",
            "claude-code",
            "--project",
            "demo",
            "--backup-dir",
            str(self.data / "store" / "b"),
            check=False,
        )
        self.assertNotEqual(0, refused.returncode)
        self.assertIn("backup_requires_new_external_directory", refused.stdout + refused.stderr)

    def test_running_setup_again_changes_nothing_and_makes_no_extra_backup(self):
        self.setup()
        first = self.config.read_bytes()
        pid = (self.data / "store" / "daemon.pid").read_text()
        again = self.setup()
        self.assertIn("scheduled backups: already on:", again.stdout)
        self.assertEqual(first, self.config.read_bytes())
        self.assertEqual(pid, (self.data / "store" / "daemon.pid").read_text())
        self.assertEqual(1, len(backups.existing(self.data / "backups")))

    def test_an_existing_profile_without_backups_gets_them_and_is_told(self):
        self.setup("--no-backups")
        self.assertFalse((self.data / "backups").exists())
        again = self.setup()
        self.assertIn(
            "turned on for this existing profile, which had none: a backup every 1d",
            again.stdout,
        )
        self.assertEqual(1, len(backups.existing(self.data / "backups")))
        self.assertTrue(self.doctor_backups().startswith("OK"), self.doctor_backups())
        off = self.setup("--no-backups")
        self.assertIn("turned off (--no-backups)", off.stdout)
        self.assertIn("stay", off.stdout)
        self.assertNotIn("backup", self.config.read_text())
        self.assertEqual(1, len(backups.existing(self.data / "backups")))

    def test_settings_a_person_chose_are_kept(self):
        self.setup("--no-backups")
        self.mk("--profile", "default", "stop")
        text = self.config.read_text().replace(
            "autostart = true",
            f'backup_dir = "{self.home / "mine"}"\nbackup_every = "12h"\nbackup_keep = 3\nautostart = true',
            1,
        )
        self.config.write_text(text)
        again = self.setup()
        self.assertIn(
            f"already on: a backup every 12h into {self.home / 'mine'}, the newest 3 kept",
            again.stdout,
        )
        self.assertIn("backup_keep = 3", self.config.read_text())

    def test_remove_keeps_the_backups_and_their_setting_and_says_so(self):
        self.setup()
        before = self.config.read_text()
        removed = self.mk("setup", "claude-code", "--project", "demo", "--remove")
        self.assertIn("Scheduled backups are kept too", removed.stdout)
        self.assertIn(str(self.data / "backups"), removed.stdout)
        self.assertEqual(before, self.config.read_text())
        self.assertEqual(1, len(backups.existing(self.data / "backups")))

    def test_a_scheduled_backup_restores_into_a_new_history_with_its_records(self):
        self.setup()
        note = "the retry deadline is per request, not per attempt"
        saved = self.bridge([("remember", {"text": note})])
        self.assertFalse(saved[0]["isError"], saved[0])
        folder = self.data / "backups"
        # The first backup was made on an empty store. A daemon with no backup yet makes the
        # next one as it starts, which is how the schedule is exercised without waiting a day.
        self.mk("--profile", "default", "stop")
        old = backups.existing(folder)[0][1]
        old_manifest = (old / "manifest").read_text()
        for path in sorted(old.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        old.rmdir()
        self.mk("--profile", "default", "status")  # starts the daemon on demand
        deadline = time.monotonic() + 30
        while not backups.existing(folder) and time.monotonic() < deadline:
            time.sleep(0.2)
        (found,) = backups.existing(folder)
        self.mk("--profile", "default", "stop")
        self.assertNotEqual(old_manifest, (found[1] / "manifest").read_text())

        def history() -> str:
            with sqlite3.connect(self.data / "store" / "store.sqlite") as db:
                return db.execute("SELECT value FROM meta WHERE key='incarnation'").fetchone()[0]

        before, was = (self.data / "control" / "identity.json").read_text(), history()
        done = self.mk("--profile", "default", "restore", "--backup", str(found[1]))
        self.assertTrue(json.loads(done.stdout)["reconciliation_required"])
        self.assertEqual(before, (self.data / "control" / "identity.json").read_text())
        self.assertNotEqual(was, history())  # a new history, not the old one resumed
        # Restore retires every credential, the agent's included; setup issues it again.
        self.setup()
        read = self.bridge([("recall", {"query": "retry deadline"})])
        self.assertFalse(read[0]["isError"], read[0])
        self.assertIn(note, json.dumps(read[0]))
        self.assertTrue(self.doctor_backups().startswith("OK"))


if __name__ == "__main__":
    unittest.main()
