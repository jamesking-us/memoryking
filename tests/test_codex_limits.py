"""What Codex asks of its hooks beyond the event format: a review by the user before it runs them,
and a start or prompt text of at most 10,000 bytes, of a longer one its model sees only the two
ends. No Codex runs here: the forms come from its documentation and published source."""

import io
import json
import os
import random
import tempfile
import threading
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from memoryking import codex_trust, hook_check, hook_cli, hooks, host_hooks, setup_host
from memoryking.adapters.local_ipc import Server
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED
from memoryking.domain.local import LocalError

CODEX_LIMIT = 10_000  # bytes: 2,500 tokens of four bytes
KINDS = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "user_prompt_submit",
    "PreCompact": "pre_compact",
    "SessionEnd": "session_end",
    "Stop": "stop",
}


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "a local store")
class LimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-cxl-")
        root = Path(cls.temp.name)
        cls.credential = LocalStore.initialize(root / "db", root / "ctl")
        cls.store = LocalStore(root / "db", root / "ctl")
        cls.server = Server(cls.store)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.fill("plain", "The export of orders for region {n} writes column {w} with {v} decimals")
        cls.fill(
            "greek", "Η εξαγωγή orders export για την περιοχή {n} γράφει στήλη {w} με {v} ψηφία"
        )
        cls.fill(
            "emoji", "🚢📦🧾🗺️ orders export region {n} 🔢🔢🔢 column {w} 🧮🧮 {v} ✅✅✅✅✅✅"
        )
        for n in range(12):  # long records, so that a start briefing fills any budget
            said = " ".join(f"Rule {n}-{k}: keep column c{n * k} as it was." for k in range(90))
            cls.capture("plain", f"d{n}", f"Decided. {said}", "decision")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=5)
        cls.server.server_close()
        cls.store.close()
        cls.temp.cleanup()

    @classmethod
    def capture(cls, project, key, text, source="codex-session"):
        hooks.capture(
            text,
            source=source,
            event=key,
            socket=cls.server.path,
            credential=cls.credential,
            project=project,
        )

    @classmethod
    def fill(cls, project, line):
        rng = random.Random(7)
        words = [f"col{rng.randrange(10**6):06d}" for _ in range(400)]
        for n in range(60):
            said = " ".join(
                line.format(n=f"{n}-{k}", w=rng.choice(words), v=rng.randrange(90)) + "."
                for k in range(14)
            )
            cls.capture(project, f"{project}-s{n}", f"User: {said}\nAssistant: noted {n}.")
            cls.capture(project, f"{project}-u{n}", f"User: {said}", "user-codex")

    def hook(self, kind, host, project, *more, event=None):
        words = ["hook", kind, "--host", host, "--project", project, "--tools", "mcp"]
        words += ["--socket", str(self.server.path), "--credential", str(self.credential), *more]
        body = {"session_id": "s", "cwd": self.temp.name, "transcript_path": None, **(event or {})}
        out, err = io.StringIO(), io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(body).encode()), encoding="utf-8")
        with patch("sys.stdin", stdin), redirect_stdout(out), redirect_stderr(err):
            code = hook_cli.main([*words, "--strict"])
        self.assertEqual((0, ""), (code, err.getvalue()))
        return out.getvalue()

    def start(self, host, project, *more):
        return self.hook("session-start", host, project, *more, event={"source": "startup"})

    def prompt(self, host, project, *more):
        ask = "Change the orders export so that each region column has the right decimals"
        more = ("--deadline", "20", *more)
        return self.hook("prompt", host, project, *more, event={"prompt": ask, "turn_id": "t"})

    def test_a_start_briefing_fits_what_codex_passes_on_and_uses_most_of_it(self):
        for project in ("plain", "greek", "emoji"):
            with self.subTest(project):
                text = self.start("codex", project)
                size = len(text.encode())
                self.assertLessEqual(size, host_hooks.HOST_BYTES["codex"])
                self.assertGreater(size, 5_000)
                self.assertIn("ask `recall` with its own words", text)
                self.assertIn("## Sources", text)

    def test_a_prompt_briefing_fits_too_and_says_how_to_read_on(self):
        for project in ("plain", "greek", "emoji"):
            with self.subTest(project):
                text = self.prompt("codex", project)
                size = len(text.encode())
                self.assertLessEqual(size, host_hooks.HOST_BYTES["codex"])
                self.assertGreater(size, 3_000)
                self.assertIn("This is a partial list", text)
                self.assertIn("call `recall`", text)

    def test_the_lines_below_the_page_take_what_the_page_leaves(self):
        for n in range(80):
            tail = f"Στο orders export η κεφαλίδα header {n} " + "παραμένει όπως ήταν πριν " * 8
            about = f"Στο orders export η περιοχή {n} γράφει στήλη {n * 31} όπως συμφωνήθηκε. "
            more = tail if n % 6 == 0 else f"Στο orders export τίποτα άλλο {n * 17}. " * 6
            self.capture("lines", f"l{n}", f"User: {about}\n{more}")
        event = {"prompt": "Write the orders export with its header row", "turn_id": "t"}
        shown = {
            host: self.hook(
                "prompt", host, "lines", "--deadline", "20", "--floor", "1", event=event
            )
            for host in ("claude", "codex")
        }
        for host, text in shown.items():
            self.assertIn("## Lines that hold the prompt's words", text, host)
        limit = host_hooks.HOST_BYTES["codex"]
        self.assertGreater(len(shown["claude"].encode()), limit)
        self.assertLessEqual(len(shown["codex"].encode()), limit)
        where = {"socket": self.server.path, "credential": self.credential, "project": "lines"}
        small = host_hooks.prompt(event, deadline=20, floor=1, max_bytes=3_000, **where)
        self.assertIn("This is a partial list", small)
        self.assertLessEqual(len(small.encode()), 3_000)

    def test_the_other_host_gets_its_whole_budget_and_so_does_a_named_one(self):
        whole = self.start("claude", "plain")
        self.assertGreater(len(whole.encode()), CODEX_LIMIT)
        self.assertGreater(
            len(self.start("codex", "plain", "--budget", "6000").encode()), CODEX_LIMIT
        )

    def test_a_task_and_a_query_share_the_same_room(self):
        path = Path(self.temp.name) / "rollout.jsonl"
        said = "Finish the orders export of every region, " + "with care for the decimals. " * 200
        path.write_text(
            json.dumps(
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": said}],
                    },
                }
            )
            + "\n"
        )
        event = {"session": "one", "transcript": str(path), "host": "codex"}
        where = {"socket": self.server.path, "credential": self.credential, "project": "plain"}
        host_hooks.save(event, "session-end", host="codex", task="export", **where)
        text = self.start("codex", "plain", "--task", "export", "--query", "orders export region")
        self.assertIn("# Resume: Session one on plain", text)
        self.assertIn("# Briefing: orders export region", text)
        self.assertLessEqual(len(text.encode()), host_hooks.HOST_BYTES["codex"])

    def test_one_long_record_is_cut_to_its_sentence(self):
        long = "User: " + " ".join(
            f"Turbine {n} feathering uses pitch table {n * 7}." for n in range(1_000)
        )
        self.capture("single", "one", long)
        event = {"prompt": "Which pitch table does the turbine feathering use", "turn_id": "t"}
        text = self.hook("prompt", "codex", "single", "--deadline", "20", event=event)
        self.assertIn("pitch table", text)
        self.assertLessEqual(len(text.encode()), host_hooks.HOST_BYTES["codex"])

    def test_what_may_not_be_left_out_is_given_whole_when_it_does_not_fit(self):
        asked = []

        def ask(budget):
            asked.append(budget)
            if budget < 5_000:
                return {"status": "budget_insufficient", "text": "needs more"}
            return {"status": "partial", "text": "x" * 14_000}

        self.assertEqual(14_000, len(host_hooks._fitted(ask, 6_000, 8_000)["text"]))
        self.assertEqual([2_666, 6_000], asked)


class TrustTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mk-cxt-")
        self.addCleanup(temp.cleanup)
        # The backslash is a folder of its own on Windows and part of a name elsewhere: either
        # way the key of a review holds one, which TOML reads as an escape unless it is written so.
        self.home = Path(temp.name) / "of\\user"
        self.home.mkdir(parents=True)
        self.hooks, self.config = self.home / "hooks.json", self.home / "config.toml"
        commands = {
            k: f"/py -m memoryking.hook_cli hook {k} --host codex" for k in host_hooks.KINDS
        }
        self.section = host_hooks._entries("codex", commands)
        other = {"hooks": [{"type": "command", "command": "/usr/bin/other"}]}
        self.section["Stop"].insert(0, other)
        self.hooks.write_text(json.dumps({"hooks": self.section}))

    def review(self, skip=(), **more):
        lines = []
        for event, label in KINDS.items():
            if event in skip:
                continue
            at = len(self.section[event]) - 1
            group = self.section[event][at]
            mark = codex_trust.definition_hash(event, group.get("matcher"), group["hooks"][0])
            key = json.dumps(f"{self.hooks}:{label}:{at}:0")  # a TOML string, with its escapes
            lines += [f"[hooks.state.{key}]", f'trusted_hash = "{mark}"']
            lines += [f"{k} = {v}" for k, v in more.items()]
        self.config.write_text("\n".join(lines) + "\n")

    def test_the_hash_is_the_one_codex_computes(self):
        # The declaration and its hash are a constant of Codex's own tests (0.180.0,
        # `core/tests/suite/hooks.rs`, the plugin hook that blocks a command).
        hook = {
            "type": "command",
            "command": "python3 -I -S ${PLUGIN_ROOT}/hooks/pre_tool_use_hook.py",
        }
        with patch.dict(codex_trust.EVENTS, {"PreToolUse": "pre_tool_use"}):
            self.assertEqual(
                "sha256:c9ee1aca1b5d8c72b99df6571c87d61350b09f7f4594ae30e7250a2027e9d76b",
                codex_trust.definition_hash("PreToolUse", "^Bash$", hook),
            )

    def test_each_state_of_the_review(self):
        new = codex_trust.states(self.hooks, self.config)  # no config.toml at all
        self.assertEqual({e: "new" for e in KINDS}, new)
        self.review()
        self.assertEqual((True, f"reviewed in Codex ({self.config})"), self.finding())
        self.review(skip=("SessionStart",))
        ok, said = self.finding()
        self.assertFalse(ok)
        self.assertIn("not reviewed in Codex yet: SessionStart.", said)
        self.assertIn("/hooks", said)
        self.review(enabled="false")
        self.assertIn("turned off in Codex: PreCompact", self.finding()[1])
        self.review()
        self.section["SessionStart"][0]["hooks"][0]["command"] += " --task t"
        self.hooks.write_text(json.dumps({"hooks": self.section}))
        self.assertIn("changed since you reviewed them in Codex: SessionStart.", self.finding()[1])

    def finding(self):
        return codex_trust.finding(self.hooks, self.config)

    def test_an_unreadable_file_is_said_and_not_guessed_and_nothing_is_written(self):
        self.config.write_text("not = [toml")
        self.assertIsNone(codex_trust.states(self.hooks, self.config))
        ok, said = self.finding()
        self.assertFalse(ok)
        self.assertIn("could not be read", said)
        self.assertEqual("not = [toml", self.config.read_text())

    def test_the_store_doctor_warns(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.home)}):
            with patch.object(hook_check, "claude_entries", return_value=([], [])):
                level, _, detail = hook_check.host_findings(self.home, self.home)[0]
                self.assertEqual("warn", level)
                self.assertIn("not reviewed in Codex yet", detail)
                self.review()
                self.assertEqual("ok", hook_check.host_findings(self.home, self.home)[0][0])


class BlockTests(unittest.TestCase):
    """Codex saves its reviews and trusted folders in `config.toml`; they land before the comment
    that closes setup's block (the text below is what the `toml_edit` crate wrote)."""

    THEIRS = (
        '[hooks.state."/h/.codex/hooks.json:session_start:0:0"]\ntrusted_hash = "sha256:abc"\n\n'
        '[projects."/w/x"]\ntrust_level = "trusted"\n'
    )

    def written(self):
        text = setup_host.codex_with('model = "x"\n', setup_host.codex_block(["/py", "a"]))
        head, end = text.split(setup_host.CODEX_END)
        return head + "\n" + self.THEIRS + setup_host.CODEX_END + end

    def test_a_rerun_and_a_removal_keep_what_codex_wrote(self):
        block = setup_host.codex_block(["/py", "b"])
        again = setup_host.codex_with(self.written(), block)
        value = tomllib.loads(again)
        self.assertEqual(["b"], value["mcp_servers"]["memoryking"]["args"])
        self.assertEqual("trusted", value["projects"]["/w/x"]["trust_level"])
        self.assertIn("/h/.codex/hooks.json:session_start:0:0", value["hooks"]["state"])
        self.assertEqual(again, setup_host.codex_with(again, block))
        gone = setup_host.codex_without(self.written())
        self.assertEqual('model = "x"\n\n' + self.THEIRS, gone)

    def test_a_removal_after_a_rerun_does_not_restore_over_what_codex_wrote(self):
        with tempfile.TemporaryDirectory() as temp:
            path, state = Path(temp) / "config.toml", Path(temp) / "state" / "codex.json"
            path.write_text('model = "x"\n')
            files = setup_host.Files(state, False)
            files.write(
                path, setup_host.codex_with('model = "x"\n', setup_host.codex_block(["/py", "a"]))
            )
            files.save()
            path.write_text(self.written())
            files = setup_host.Files(state, False)
            files.write(
                path, setup_host.codex_with(path.read_text(), setup_host.codex_block(["/py", "b"]))
            )
            files.save()
            files = setup_host.Files(state, False)
            self.assertEqual("edited", files.restore(path, setup_host.codex_without))
            self.assertEqual('model = "x"\n\n' + self.THEIRS, path.read_text())

    def test_a_block_without_its_end_is_refused(self):
        with self.assertRaises(LocalError):
            setup_host.codex_without(setup_host.CODEX_BEGIN + "\n[x]\n")


if __name__ == "__main__":
    unittest.main()
