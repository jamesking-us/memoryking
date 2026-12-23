"""`memoryking report` holds numbers and MemoryKing's own words, and nothing anybody chose.

One marker is planted in every place a user's word can be: record text, names, sources, projects,
folders, tasks, claims, profiles, principals, the home and store paths, the logs, the hosts'
files. The report must not hold it, however broken the store is."""

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from memoryking import __version__, field_report, hook_cli, hook_log, hooks, lean, profiles
from memoryking.adapters.local_embeddings import MODEL, model_manifest
from memoryking.adapters.local_ipc import Server, request
from memoryking.adapters.local_store import LocalStore
from memoryking.domain import field_report as shape
from memoryking.domain.embeddings import fingerprint
from memoryking.sdk import LocalClient

ROOT = Path(__file__).resolve().parents[1]
MARK = "zqxj"
PROJECT = f"{MARK}-project"
NOTE = f"The {MARK} gateway of {MARK} Corp times out after thirty seconds at /srv/{MARK}/app."


def strings(value):
    """Every string of a JSON value, keys included."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def fixed_words(spec=shape.REPORT):
    """Every word the closed schema knows: field names and the fixed sets."""
    if isinstance(spec, dict):
        found = set(spec)
        for part in spec.values():
            found |= fixed_words(part)
        return found
    if isinstance(spec, shape.Code):
        return set(spec.words)
    if isinstance(spec, shape.By):
        return set(spec.words) | fixed_words(spec.of)
    return fixed_words(spec.of) if isinstance(spec, shape.Maybe | shape.Listed) else set()


class ReportCase(unittest.TestCase):
    """A store under marked paths, filled through the real code and served."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=f"mk-{MARK}-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / f"{MARK}home"
        self.cwd = self.base / f"{MARK}folder"
        self.root, self.control = self.base / f"{MARK}s", self.base / f"{MARK}c"
        for path in (self.home, self.cwd):
            path.mkdir()
        self.owner = LocalStore.initialize(self.root, self.control, "main", f"{MARK}-owner")
        self.config = self.home / ".memoryking" / "config.toml"
        self.backups = self.base / f"{MARK}backups"
        where = {"store": str(self.root), "control": str(self.control)}
        with patch.dict(os.environ, {"HOME": str(self.home)}):
            profiles.save(
                f"{MARK}-profile",
                {**where, "backup_dir": str(self.backups), "backup_every": "1d"},
                self.config,
            )
        self.serve()

    def serve(self):
        self.store = LocalStore(self.root, self.control)
        self.server = Server(self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.running = True
        self.addCleanup(self.stop)

    def stop(self):
        if self.running:
            self.running = False
            self.server.shutdown()
            self.thread.join(timeout=5)
            self.server.server_close()
            self.store.close()

    def capture(self, text, source, project=PROJECT, credential=None, **more):
        return hooks.capture(
            text,
            source=source,
            socket=self.server.path,
            credential=credential or self.owner,
            project=project,
            **more,
        )

    def agent(self, name, project, capabilities=("capture", "read")):
        token = request(
            self.server.path,
            self.owner.read_text(),
            "grant",
            {"principal": name, "project": project, "capabilities": sorted(capabilities)},
        )["credential"]
        path = self.control / f"{name}.credential"
        path.write_text(token)
        path.chmod(0o600)
        return path

    def fill(self):
        """Marked words everywhere the product lets a user put one."""
        first = self.capture(NOTE, "claude-session")["observation"]
        self.capture(f"{MARK} " * 500, f"{MARK}-source", event=f"{MARK}-event")
        self.capture(f"I prefer {MARK}.", "user-claude", readers=[f"{MARK}-owner"])
        self.capture(f"An old {MARK} note.", "codex-session", f"{MARK}-second", observed_ms=1)
        gone = self.capture(f"A {MARK} secret.", "cli")["observation"]
        request(self.server.path, self.owner.read_text(), "purge", {"observation": gone})
        client = LocalClient(self.server.path, self.owner, PROJECT)
        lean.call(client, "propose", {"text": f"The {MARK} claim.", "evidence": [first]})
        lean.call(client, "recall", {"query": f"{MARK} gateway timeout"})
        where = {"socket": self.server.path, "credential": self.owner, "project": PROJECT}
        hooks.recall(f"{MARK} gateway", text=True, **where)
        hooks.start(**where)
        hooks.grep([MARK], **where)
        self.cli(
            *("save-progress", "--project", PROJECT, "--task", f"{MARK}-task"),
            *("--objective", f"Fix {MARK}", "--state", f"{MARK} drafted", "--next", f"Ask {MARK}"),
        )
        self.cli("resume", "--project", PROJECT, "--task", f"{MARK}-task")
        trust = ["trust", "set", "--project", PROJECT, "--source", f"{MARK}-web"]
        self.cli(*trust, "--level", "untrusted")
        self.capture(f"A held {MARK} page.", f"{MARK}-web")
        self.agent(f"{MARK}-agent", PROJECT)
        ask = (self.server.path, self.owner.read_text())
        context = request(*ask, "context", {"project": PROJECT})
        command = {
            "version": 1,
            "incarnation": context["incarnation"],
            "action": "configure",
            "key": f"{MARK}-key",
            "args": {
                "project": PROJECT,
                "model": MODEL,
                "state": "experimental",
                "expected_generation": 0,
            },
        }
        request(*ask, "embedding", {"command": command})
        self.plant_files()

    def plant_files(self):
        """The logs, the waiting captures and the hosts' files, with marked values in them."""
        (self.root / "daemon.log").write_text(
            f"2026-01-01 ERROR memoryking component=embeddings event=internal_error "
            f"request_id=1 error=ValueError frames={MARK}.py:1:{MARK} project={MARK}\n"
            f"2026-01-01 INFO memoryking component=embeddings event=paused "
            f"error={MARK}Error project={PROJECT}\n"
            f"2026-01-01 INFO memoryking component={MARK} event={MARK} error=denied\n"
            f"/srv/{MARK}/app: Traceback {MARK}\n"
        )
        now = int(time.time() * 1000)
        lines = [
            {
                "at": now,
                "kind": "prompt",
                "host": "claude",
                "ms": 1500,
                "code": "deadline_exceeded",
            },
            {"at": now, "kind": "prompt", "host": MARK, "ms": MARK, "code": f"/srv/{MARK}"},
            {"at": MARK, "kind": "prompt", "ms": 100, "chars": 900, "code": None, MARK: MARK},
            {"at": now, "kind": MARK, "ms": 1},
            {"at": now, "kind": "turn", "ms": 9, "code": MARK, "background": True},
            [MARK],
        ]
        text = "".join(json.dumps(line) + "\n" for line in lines) + f"{MARK} not json\n"
        (self.control / "hook-log").write_text(text)
        spool = self.control / "hook-spool"
        spool.mkdir(mode=0o700)
        record = spool / (hashlib.sha1(MARK.encode()).hexdigest() + ".json")
        record.write_text(json.dumps({"argv": [MARK], "event": MARK, "at": now, "tries": 2}))
        record.chmod(0o600)
        hook = f"memoryking --profile {MARK}-profile hook"
        for name in (".claude/settings.json", ".codex/hooks.json"):
            path = self.home / name
            path.parent.mkdir(exist_ok=True)
            entry = [{"hooks": [{"type": "command", "command": f"/opt/{MARK}/{hook} prompt"}]}]
            path.write_text(json.dumps({"hooks": {"UserPromptSubmit": entry}, MARK: MARK}))
        (self.home / ".codex/config.toml").write_text(
            "[mcp_servers.memoryking]\ncommand = 'memoryking'\n"
            f"args = ['mcp', '--store-profile', '{MARK}-profile', '--project', '{PROJECT}']\n"
        )
        (self.home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "memoryking": {
                            "command": "memoryking",
                            "args": ["mcp", "--socket", f"/srv/{MARK}/service.sock"]
                            + ["--credential", f"/srv/{MARK}/c", "--project", MARK],
                        }
                    }
                }
            )
        )

    def environ(self):
        kept = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("MEMORYKING_", "CLAUDE", "CODEX", "GROK"))
        }
        return {
            **kept,
            "HOME": str(self.home),
            "PYTHONPATH": str(ROOT / "src"),
            "MEMORYKING_MODELS": str(self.base / f"{MARK}models"),
        }

    def cli(self, *words, expect=0, profile=f"{MARK}-profile"):
        chosen = ["--profile", profile] if profile else []
        run = subprocess.run(
            [sys.executable, "-m", "memoryking", *chosen, *words],
            capture_output=True,
            text=True,
            cwd=self.cwd,
            env=self.environ(),
        )
        self.assertEqual(run.returncode, expect, run.stdout + run.stderr)
        return run.stdout if expect == 0 else run.stderr

    def report(self, *words, **options):
        """Run the command, and hold what it wrote and printed to the rule."""
        told = self.cli("report", *words, **options)
        path = self.cwd / "memoryking-report.json"
        text = path.read_text(encoding="utf-8")
        self.assertIn(f"Wrote {path}", told)
        self.assertIn("Nothing was sent", told)
        for said in (text, "\n".join(x for x in told.splitlines() if not x.startswith("Wrote "))):
            self.assertNotIn(MARK, said.lower())
            for part in {*self.root.parts, *self.home.parts, *self.cwd.parts, socket.gethostname()}:
                if len(part) > 4:
                    self.assertNotIn(part, said)
        report = json.loads(text)
        words_known = fixed_words()
        for word in strings(report):
            self.assertTrue(word in words_known or shape.VERSION.fullmatch(word), word)
        self.assertEqual(shape.checked(report, shape.REPORT), report)
        self.assertNotIn(self.store.store_id, text)
        return report


class NothingChosenByAUserTests(ReportCase):
    def test_a_filled_store_is_counted_and_no_planted_word_is_in_the_report(self):
        self.fill()
        report = self.report()
        self.assertEqual(report["not_reported"], {})
        self.assertEqual(report["authority"], "administrator")
        records = report["records"]
        # Five kept (one held); one purged.
        self.assertEqual((records["total"], records["held"], records["purged"]), (5, 1, 1))
        self.assertEqual((records["private"], records["claims"]), (1, 1))
        self.assertEqual(records["distinct_sources"], 5)
        self.assertEqual(
            records["by_source"],
            {"claude-session": 1, "codex-session": 1, "user-claude": 1, "other": 2},
        )
        self.assertEqual(records["by_length"], {"under_200": 4, "under_4000": 1})
        self.assertEqual(records["by_age"], {"1_year_or_more": 1, "under_1_day": 4})
        self.assertEqual(report["projects"], {"total": 2, "user_scopes": 0, "largest_records": 4})
        self.assertEqual(report["credentials"], {"principals": 2, "grants": 2, "expired": 0})
        self.assertEqual(report["word_index"]["state"], "current")
        self.assertTrue(report["service"]["running"])
        self.assertEqual(report["store"]["format"], report["store"]["current_format"])
        self.assertGreater(report["store"]["text_bytes"], len(NOTE))
        [index] = report["semantic"]["indexes"]
        self.assertEqual((index["model"], index["enabled"]), (MODEL, True))
        self.assertEqual((index["records"], index["indexed"], index["left"]), (4, 0, 4))
        self.assertFalse(report["semantic"]["loaded"])
        kinds = report["deliveries"]
        self.assertLessEqual({"brief", "session_start", "grep", "checkpoint_resume"}, set(kinds))
        self.assertGreater(kinds["brief"]["median_budget"], kinds["brief"]["median_tokens"])
        self.assertGreater(kinds["brief"]["median_tokens"], 0)
        prompt = report["hook_runs"]["by_hook"]["prompt"]
        self.assertEqual((prompt["total"], prompt["failed"], prompt["largest_ms"]), (3, 2, 1500))
        self.assertEqual(prompt["failures"], {"deadline_exceeded": 1, "other": 1})
        self.assertEqual(report["hook_runs"]["background_failures"], {"other": 1})
        self.assertEqual(report["hook_runs"]["unreadable_lines"], 3)
        self.assertEqual(report["hook_runs"]["captures_waiting"], 1)
        self.assertEqual(report["hook_runs"]["captures_retried"], 1)
        self.assertEqual(report["service_log"]["events"], {"internal_error": 1, "paused": 1})
        self.assertEqual(report["service_log"]["errors"], {"ValueError": 1, "other": 1})
        self.assertEqual(report["backups"]["complete"], 0)
        self.assertEqual(
            report["hosts"]["codex"],
            {"hooks": ["prompt"], "memory_tools": True, "one_store": True},
        )
        self.assertFalse(report["hosts"]["claude-code"]["one_store"])
        found = {(item["check"], item["level"]) for item in report["doctor"]}
        self.assertIn(("schema", "ok"), found)
        self.assertIn(("claude_store", "warn"), found)
        self.assertNotIn("other", {check for check, _ in found})

    def test_the_service_down_and_a_format_without_the_newest_tables(self):
        self.fill()
        self.stop()
        report = self.report()
        self.assertFalse(report["service"]["running"])
        self.assertEqual(report["records"]["total"], 5)
        self.assertIsNone(report["semantic"]["loaded"])
        self.assertIn(
            {"check": "socket", "level": "warn", "error": None},
            report["doctor"],
        )
        import sqlite3

        with sqlite3.connect(self.root / "store.sqlite") as db:
            for table in ("lexical_state", "credential_generations", "embedding_vectors"):
                db.execute(f"DROP TABLE {table}")
            db.execute("PRAGMA user_version=14")
        report = self.report()
        self.assertEqual(report["authority"], "administrator")
        self.assertEqual(report["store"]["format"], 14)
        self.assertEqual(report["records"]["total"], 5)
        self.assertEqual(report["word_index"]["state"], "legacy")
        self.assertEqual(report["word_index"]["records_left"], 5)
        self.assertEqual(
            report["not_reported"], {"authority": "older_format", "semantic": "older_format"}
        )

    def test_a_damaged_store_or_control_directory_is_reported_as_codes(self):
        self.fill()
        self.stop()
        anchor = self.control / "identity.json"
        kept = anchor.read_bytes()
        anchor.write_text(f'{{"{MARK}": 1}}')
        report = self.report()
        self.assertEqual(report["authority"], "administrator")
        self.assertEqual(report["records"]["total"], 5)
        self.assertIn("authority", report["not_reported"])
        anchor.write_bytes(kept)
        (self.root / "store.sqlite").write_bytes(f"{MARK} is not a database".encode() * 400)
        report = self.report()
        self.assertEqual(report["records"], None)
        self.assertEqual(report["not_reported"]["records"], "store_unreadable")
        self.assertGreater(report["store"]["database_bytes"], 0)
        self.assertIsNone(report["store"]["format"])
        self.assertIsNotNone(report["hook_runs"])
        self.assertIn("schema", {d["check"] for d in report["doctor"] if d["level"] == "fail"})

    def test_an_unknown_profile_and_no_store_at_all_still_write_a_report(self):
        report = self.report(profile=f"{MARK}-other")
        self.assertEqual(report["authority"], "none")
        self.assertEqual(report["not_reported"]["authority"], "profile_unknown")
        self.config.unlink()
        report = self.report(profile=None)
        self.assertEqual(report["not_reported"]["records"], "no_store")
        self.assertEqual(report["profiles"], 0)

    def test_without_a_profile_it_takes_the_one_there_is(self):
        self.capture(NOTE, "cli")
        self.assertEqual(self.report(profile=None)["records"]["total"], 1)

    def test_only_an_earlier_report_is_replaced(self):
        mine = self.cwd / "memoryking-report.json"
        mine.write_text("my own file")
        self.assertIn("report_output_exists", self.cli("report", expect=2))
        self.assertEqual(mine.read_text(), "my own file")
        other = self.cwd / "link.json"
        other.symlink_to(mine)
        self.assertIn("report_output_exists", self.cli("report", "--output", str(other), expect=2))
        mine.unlink()
        self.report()
        self.report()
        self.assertEqual(mine.stat().st_mode & 0o777, 0o600)

    def test_the_version_the_service_wrote_is_compared(self):
        record = self.root / "daemon.json"
        (self.root / "daemon.pid").write_text("4242\n")
        for written, version, matches in (
            ({"pid": 4242, "version": "0.0.1"}, "0.0.1", False),
            ({"pid": 4242, "version": __version__}, __version__, True),
            ({"pid": 4242, "version": f"1.0-{MARK}"}, None, None),
            ({"pid": 1, "version": "0.0.1"}, None, None),
        ):
            record.write_text(json.dumps(written))
            service = self.report()["service"]
            self.assertEqual((service["version"], service["version_matches"]), (version, matches))


class AuthorityTests(ReportCase):
    def test_an_agents_report_counts_only_what_the_agent_may_read(self):
        self.fill()
        # PROJECT holds four live records: one private to the owner, one held for review.
        # The other project, where this agent has no grant, holds one.
        agent = self.control / f"{MARK}-agent.credential"
        self.capture(f"{MARK} by the agent", "agent", credential=agent)
        with_agent = {
            "socket": self.server.path,
            "credential": agent,
            "project": PROJECT,
        }
        hooks.recall(f"{MARK} gateway", text=True, **with_agent)
        report = self.report("--credential", str(agent))
        self.assertEqual(report["authority"], "credential")
        records = report["records"]
        self.assertEqual(records["total"], 3)
        self.assertEqual(records["private"], 0)
        self.assertEqual(records["by_source"], {"agent": 1, "claude-session": 1, "other": 1})
        for name in ("held", "purged", "claims"):
            self.assertIsNone(records[name], name)
        self.assertEqual(report["projects"], {"total": 1, "user_scopes": 0, "largest_records": 3})
        self.assertEqual({k: v["total"] for k, v in report["deliveries"].items()}, {"brief": 1})
        self.assertEqual(
            report["not_reported"], dict.fromkeys(field_report.WHOLE_STORE, "not_permitted")
        )
        for name in field_report.WHOLE_STORE:
            self.assertIsNone(report[name], name)
        self.assertNotIn("daemon", {d["check"] for d in report["doctor"]})

    def test_a_refused_credential_counts_nothing(self):
        self.fill()
        agent = self.control / f"{MARK}-agent.credential"
        body = {"principal": f"{MARK}-agent", "project": PROJECT}
        request(self.server.path, self.owner.read_text(), "revoke", body)
        report = self.report("--credential", str(agent))
        self.assertIsNone(report["records"])
        self.assertEqual(report["not_reported"]["records"], "credential_replaced")
        agent.write_text(f"{MARK}.{MARK}")
        report = self.report("--credential", str(agent))
        self.assertEqual(report["authority"], "none")
        self.assertEqual(report["not_reported"]["records"], "invalid_token")
        self.assertIsNone(report["store"])


class SchemaTests(unittest.TestCase):
    def refused(self, value, spec):
        with self.assertRaises(shape.ReportValue) as caught:
            shape.checked(value, spec)
        self.assertNotIn(MARK, str(caught.exception))

    def test_a_value_the_schema_does_not_know_does_not_get_through(self):
        self.refused(MARK, shape.COUNT)
        self.refused("7", shape.COUNT)
        self.refused(True, shape.COUNT)
        self.refused(-1, shape.COUNT)
        self.refused(1.5, shape.COUNT)
        self.refused(None, shape.COUNT)
        self.refused(1, shape.FLAG)
        self.refused(MARK, shape.ERROR)
        self.refused([MARK], shape.ERROR)
        for text in (f"1.0+{MARK}", f"1.0.{MARK}", "1.0 ", "1.0\n", "/1.0", "1", "v1.0"):
            self.refused(text, shape.Version())
        self.refused({MARK: 1}, shape.By(shape.HOOKS, shape.COUNT))
        self.refused({"total": 1, MARK: 1}, {"total": shape.COUNT})
        self.refused({}, {"total": shape.COUNT})
        self.refused([1, MARK], shape.Listed(shape.COUNT))

        class Word(str):
            """Equal to a fixed word, and more than one."""

        self.refused(Word("prompt"), shape.Code(shape.HOOKS))
        self.assertEqual(shape.version(f"1.2.3+{MARK}"), "1.2.3")
        self.assertIsNone(shape.version(MARK))

    def test_a_section_with_an_unknown_value_is_left_out_with_a_code(self):
        class Args:
            store = control = socket = credential = None

        report = field_report.Report(Args(), lambda *a, **k: [])
        report.section("backups", lambda: {"scheduled": True, "complete": MARK})
        self.assertIsNone(report.body["backups"])
        self.assertEqual(report.missing, {"backups": "value_refused"})
        report.section("doctor", lambda: (_ for _ in ()).throw(RuntimeError(MARK)))
        self.assertEqual(report.missing["doctor"], "unexpected")

    def test_every_field_is_in_the_reference_and_no_other(self):
        text = (ROOT / "docs/reference.md").read_text(encoding="utf-8")
        part = text.split("## The field report", 1)[1].split("\n## ", 1)[0]
        listed = set(re.findall(r"^\| `([^`]+)` \|", part, re.MULTILINE))
        self.assertEqual(listed, set(shape.fields()))

    def test_the_known_model_is_named_by_its_fingerprint(self):
        self.assertIn(MODEL, shape.MODELS)
        self.assertEqual(len(fingerprint(model_manifest())), 64)


class HookLogTests(ReportCase):
    def hook(self, kind, event, *words, profile=f"{MARK}-profile"):
        return subprocess.run(
            [sys.executable, "-m", "memoryking.hook_cli", "--profile", profile, "hook", kind]
            + ["--project", PROJECT, "--host", "claude", *words],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            cwd=self.cwd,
            env=self.environ(),
        )

    def test_a_hook_leaves_its_time_and_code_and_nothing_of_the_session(self):
        self.capture(NOTE, "claude-session")
        event = {
            "session_id": MARK,
            "cwd": str(self.cwd),
            "prompt": f"when does the {MARK} gateway time out",
        }
        done = self.hook("session-start", {**event, "source": "startup"})
        self.assertIn(MARK, done.stdout)
        self.hook("prompt", event, "--deadline", "0.000001")
        log = self.control / hook_log.FILE
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(MARK, log.read_text())
        self.stop()
        self.hook("prompt", event)
        started, late, down = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual((started["kind"], started["code"]), ("session-start", None))
        self.assertEqual(started["chars"], len(done.stdout))
        self.assertGreater(started["ms"], 0)
        self.assertEqual((late["kind"], late["code"]), ("prompt", "deadline_exceeded"))
        self.assertIsNotNone(down["code"])
        runs = self.report()["hook_runs"]["by_hook"]
        self.assertEqual((runs["prompt"]["total"], runs["prompt"]["failed"]), (2, 2))

    def test_the_log_is_bounded_and_a_link_is_not_followed(self):
        with patch.object(hook_log, "LIMIT", 100):
            for _ in range(20):
                hook_log.append(self.control, '{"kind": "prompt"}\n')
        self.assertLess((self.control / hook_log.OLD).stat().st_size, 200)
        self.assertGreater(len(list(hook_log.lines(self.control))), 5)
        target = self.base / "elsewhere"
        (self.control / hook_log.FILE).unlink(missing_ok=True)
        (self.control / hook_log.FILE).symlink_to(target)
        with self.assertRaises(OSError):
            hook_log.append(self.control, "x\n")
        self.assertFalse(target.exists())

    def test_a_log_that_cannot_be_written_does_not_fail_the_hook(self):
        (self.control / hook_log.FILE).mkdir()
        done = self.hook("prompt", {"prompt": "anything at all here", "cwd": str(self.cwd)})
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertTrue(callable(hook_cli.never_two))


if __name__ == "__main__":
    unittest.main()
