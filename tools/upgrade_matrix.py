#!/usr/bin/env python3
"""Upgrade an installation made by every tagged release to the code in this checkout.

For each release tag the old code is taken from the repository itself (`git archive TAG`) and
makes an installation in a scratch home the way that release's guides said to: a store with
records in two projects, records only some principals may read, a purged record, a checkpoint, an
agent's and a reader's credential, a backup made before the purge, and the host files its `setup`
(or, before 0.2.0, its `hooks install` or its agent guide) wrote. Then the code in this checkout
runs on that installation, one named step at a time (see STEPS), and each step passes, fails, does
not apply to the release, or meets a known limit: the repair that docs/deployment.md gives for it
is then run, and must work.

Releases are the versions CHANGELOG.md has a heading for, so a new release joins by being tagged;
a version without its tag is an error, not a skip. The old code runs in this Python environment
when the release's `requirements-core.lock` pins what is installed here, and otherwise in one of
its own, built once per distinct lock from the package index and kept under `--environments`.
Nothing else uses the network, no model is loaded (the tests' stand-in model indexes) and nothing
outside the scratch directory is written.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import functools
import hashlib
import importlib.metadata
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from memoryking import daemon, hook_check, profiles, setup_existing  # noqa: E402
from memoryking.adapters.local_store import SCHEMA_VERSION  # noqa: E402
from memoryking.domain.local import LocalError  # noqa: E402

STEPS = {
    "build": "the old release makes the installation",
    "start": "the service starts on it and brings the store to the current schema",
    "search": "the memory tools, by the MCP entry the installation has, find each record",
    "grep": "grep finds each record, at once and when the word index is current",
    "recall": "recall answers a question from the records",
    "resume": "resume returns the old checkpoint",
    "readers": "restricted, other-project and purged records stay unreadable",
    "status": "status answers, and names nothing failed",
    "doctor": "doctor has no failed check",
    "hooks": "the hook commands the old release wrote run, save and brief",
    "semantic": "semantic indexing finishes, with a stand-in model",
    "setup claude-code": "one run of setup keeps the one store",
    "setup codex": "one run of setup keeps the one store",
    "setup grok-build": "one run of setup keeps the one store",
    "replay": "doctor replays two sessions through each host's hooks after setup",
    "backup": "a backup and its restore bring every record back",
    "after restore": "setup gives the agent a credential that works again",
    "old backup": "the backup the old release made restores, and the purge made after it holds",
}
HOSTS = ("claude-code", "codex", "grok-build")
HOOK_FILES = {
    "claude-code": ".claude/settings.json",
    "codex": ".codex/hooks.json",
    "grok-build": ".grok/hooks/memoryking.json",
}
# Known limits, each in docs/deployment.md too (Upgrading from an earlier release). A step that
# meets one runs the repair named here and fails unless the repair works.
SECOND_STORE = (
    "setup made a second store: it found no entry of this host that it reads. Repair: `setup HOST "
    "--remove`, `profile remove default` and `default-agent`, then name the store in use: "
    "`memoryking --profile NAME setup HOST` (which, run first, makes no second store)"
)
RETIRED = (
    "setup refuses an adopted entry whose credential the restore retired. Repair: delete that "
    "credential file, issue it again with `memoryking credential issue`, run setup again"
)

NOTES = {
    "retry": "The payment_retry worker uses backoff_ms 250 on staging.",
    "deploys": "Deploys go out on Tuesdays after the standup.",
    "attempts": "The payment_retry worker gives up after five attempts.",
    "restricted": "The quartzite signing key rotates every ninety days.",
}
PRIVATE = "The marzipan escalation contact is kept by the agent only."
OTHER = "The obsidian project ships its installer on Fridays."
DOOMED = "The verdigris password was pasted here by mistake."
TASK = "upgrade-task"
OBJECTIVE = "Move the turmeric importer to the new queue"

PURGE = """
import sys
from pathlib import Path
from memoryking.adapters.local_store import LocalStore
store = LocalStore(Path(sys.argv[1]), Path(sys.argv[2]))
store.purge((Path(sys.argv[2]) / "owner.credential").read_text(), sys.argv[3])
store.close()
"""
# The service as `serve` runs it, with the tests' stand-in for the installed model.
STAND_IN = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from test_indexing import FakeBatchModel
from memoryking import __main__, semantic
semantic.load_installed = lambda threads=None: FakeBatchModel()
sys.exit(__main__.main())
"""


class StepError(Exception):
    """A step did not do what STEPS says; the message says what it saw."""


class Limit(StepError):
    """A step met a known limit and the repair named for it worked."""


EXPECTED = (StepError, LocalError, subprocess.SubprocessError)
BUILDING = threading.Lock()  # one environment at a time; releases with one lock file share it


def check(condition: Any, message: str) -> None:
    if not condition:
        raise StepError(message)


# --- Releases and their code --------------------------------------------------------------


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True, timeout=120
    ).stdout


def releases() -> list[str]:
    """Every released version's tag, oldest first, from the changelog's headings."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    return ["v" + v for v in re.findall(r"^## (\d\S*) \(", text, re.MULTILINE)][::-1]


def untagged(tags: list[str]) -> list[str]:
    """Releases whose tag this repository lacks. The version of the checkout itself is allowed
    to have none: its release commit is tested before it is tagged."""
    have = set(git("tag", "--list", "v*").split())
    current = re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text(), re.MULTILINE)
    return [t for t in tags if t not in have and not (current and t == "v" + current[1])]


def source_of(tag: str, sources: Path) -> Path:
    """The release's own tree under `sources`."""
    target = sources / tag
    target.mkdir(parents=True)
    archive = sources / f"{tag}.tar"
    git("archive", "--output", str(archive), tag, "src", "requirements-core.lock")
    shutil.unpack_archive(archive, target, "tar", filter="data")
    archive.unlink()
    return target


def pins(lock: Path) -> dict[str, str]:
    """What a lock pins for this platform (lines with a marker are for Windows)."""
    return dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s;]+) \\$", lock.read_text(), re.MULTILINE))


def fits_here(lock: Path) -> bool:
    try:
        return all(importlib.metadata.version(n) == v for n, v in pins(lock).items())
    except importlib.metadata.PackageNotFoundError:
        return False


def environment_of(lock: Path, cache: Path, offline: bool, own: bool = False) -> str:
    """The Python that runs the release: this one, or one built from its lock and kept."""
    if not own and fits_here(lock):
        return sys.executable
    target = cache / hashlib.sha256(lock.read_bytes()).hexdigest()[:16]
    python = target / "bin" / "python"
    if (target / "complete").is_file():
        return str(python)
    check(
        not offline,
        f"its dependencies differ from this environment and {target} does not exist; run once "
        "without --offline to build it",
    )
    shutil.rmtree(target, ignore_errors=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    for command in (
        [sys.executable, "-I", "-m", "venv", str(target)],
        [str(python), "-I", "-m", "pip", "install", "-q", "--require-hashes", "-r", str(lock)],
    ):
        done = subprocess.run(command, capture_output=True, text=True, timeout=900)
        check(done.returncode == 0, "its own environment could not be built: " + tail(done))
    (target / "complete").touch()
    return str(python)


def tail(done: subprocess.CompletedProcess[str]) -> str:
    text = (done.stderr.strip() or done.stdout.strip()).splitlines()
    return f"exit {done.returncode}: " + " | ".join(text[-3:])[-500:]


# --- One installation ---------------------------------------------------------------------


class Installation:
    """One release's installation in its scratch home, and the two codes that run on it."""

    def __init__(self, tag: str, source: Path, python: str, home: Path):
        self.tag, self.home = tag, home
        self.work = home / "work"
        self.old_python = python
        base = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("MEMORYKING_", "PYTHON", "CODEX_", "GROK_", "CLAUDE"))
        } | {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "MEMORYKING_SEMANTIC": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.old_env = base | {"PYTHONPATH": str(source / "src")}
        self.new_env = base | {"PYTHONPATH": str(ROOT / "src")}
        has = (source / "src/memoryking").joinpath
        self.by_setup = has("setup_host.py").is_file()
        self.by_hooks = not self.by_setup and has("host_hooks.py").is_file()
        self.profile = "default" if self.by_setup else "home" if self.by_hooks else None
        data = home / ".memoryking" / "default" if self.by_setup else home / "mk"
        self.store, self.control = data / "store", data / "control"
        self.agent = self.control / "agent.credential"
        self.reader = self.control / "reader.credential"
        self.old_backup = home / "old-backup"
        self.project = "demo"
        self.hosts: list[str] = []
        self.setup_args: list[str] = []
        self.bridge: list[str] = []
        self.serving: subprocess.Popen[str] | None = None

    @property
    def socket(self) -> Path:
        return self.store / "service.sock"

    def run(
        self, command: list[str] | str, env: dict[str, str], stdin: str = "", ok: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """One command in the work folder; a string is a host's hook command, through a shell."""
        done = subprocess.run(
            ["/bin/sh", "-c", command] if isinstance(command, str) else command,
            input=stdin, capture_output=True, text=True, env=env, cwd=self.work, timeout=120,
        )  # fmt: skip
        if ok:
            shown = command if isinstance(command, str) else " ".join(command[1:9])
            check(done.returncode == 0, f"`{shown}`: {tail(done)}")
        return done

    def old(self, *args: str, ok: bool = True) -> str:
        return self.run([self.old_python, "-m", "memoryking", *args], self.old_env, ok=ok).stdout

    def new(self, *args: str, ok: bool = True) -> str:
        return self.run([sys.executable, "-m", "memoryking", *args], self.new_env, ok=ok).stdout

    def by(self, credential: Path | None = None, project: str | None = None) -> list[str]:
        """The options that name the service, a credential (the owner's) and a project."""
        found = ["--socket", str(self.socket), "--credential",
                 str(credential or self.control / "owner.credential")]  # fmt: skip
        return found + (["--project", project] if project else [])

    def tool(self, name: str, arguments: dict[str, Any], env: dict[str, str]) -> str:
        """One memory tool call through the bridge a host would start; the text it gave."""
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "upgrade-matrix", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": name, "arguments": arguments}},
        ]  # fmt: skip
        done = self.run(self.bridge, env, "".join(json.dumps(m) + "\n" for m in messages))
        for line in done.stdout.splitlines():
            reply = json.loads(line)
            if reply.get("id") == 2:
                result = reply.get("result", {})
                text = "\n".join(c.get("text", "") for c in result.get("content", []))
                check(
                    result and not result.get("isError"),
                    f"{name} {sorted(arguments)}: {text or reply}"[:500],
                )
                return text
        raise StepError(f"{name}: the bridge gave no reply; {tail(done)}")

    # The service

    def serve(self, python: str, env: dict[str, str], stand_in: bool = False) -> None:
        name = (
            ["--profile", self.profile]
            if self.profile
            else ["--store", str(self.store), "--control", str(self.control)]
        )
        args = [*name, "serve"] if self.profile else ["serve", *name]
        start = ["-c", STAND_IN, str(ROOT / "tests")] if stand_in else ["-m", "memoryking"]
        with (self.home / "service.log").open("a") as log:
            self.serving = subprocess.Popen(
                [python, *start, *args], env=env, cwd=self.work, stdout=log, stderr=log, text=True
            )
        self.wait_up(self.serving)

    def wait_up(self, process: subprocess.Popen[str]) -> None:
        deadline = time.monotonic() + 60
        while not daemon.alive(self.socket):
            log = (self.home / "service.log").read_text().strip().splitlines()
            check(process.poll() is None, "the service ended: " + " | ".join(log[-3:])[-500:])
            check(time.monotonic() < deadline, "the service did not answer within 60 s")
            time.sleep(0.05)

    def stop(self) -> None:
        """Stop the services of this home, however they were started (a client may have)."""
        if self.serving is not None:
            for attempt in range(6):  # a service up to 0.2.0 can miss the signal and go on serving
                if attempt == 0 or daemon.answers(self.socket):
                    self.serving.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.serving.wait(5)
                    break
            check(self.serving.poll() is not None, f"the service of {self.store} did not stop")
            self.serving = None
        for store in self.stores(aside=True):
            socket = store / "service.sock"
            if daemon.alive(socket):
                try:
                    daemon.stop({"store": str(store), "socket": str(socket)})
                except LocalError as exc:
                    raise StepError(f"stopping {store}: {exc.code}") from None

    def query(self, sql: str, *args: Any) -> list[tuple[Any, ...]]:
        with sqlite3.connect(f"file:{self.store / 'store.sqlite'}?mode=ro", uri=True) as db:
            return db.execute(sql, args).fetchall()

    def stores(self, aside: bool = False) -> list[Path]:
        """Every store in the home, without the copy kept aside unless asked for."""
        found = [p.parent for p in self.home.rglob("store/store.sqlite")]
        return sorted(p for p in found if aside or p.parent.name != "aside")

    # The old release's half

    def build(self) -> None:
        self.work.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.work)], check=True, env=self.new_env)
        if self.by_setup:
            self.build_by_setup()
        else:
            self.build_by_hand()
        remember = {"source": "notes", "observed_ms": int(time.time() * 1000) - 3_600_000}
        for event, text in NOTES.items():
            extra = (
                {"classification": "restricted", "readers": ["agent", "reader"]}
                if event == "restricted"
                else {}
            )
            self.tool("remember", {"text": text, "event": event, **remember, **extra}, self.old_env)
        self.tool("remember", {"text": PRIVATE, "event": "private", "readers": ["agent"], **remember}, self.old_env)  # fmt: skip
        self.tool("remember", {"text": DOOMED, "event": "doomed", **remember}, self.old_env)
        self.project = self.query("SELECT project FROM observations WHERE source_event='retry'")[0][0]  # fmt: skip
        self.old("capture", *self.by(project="other"), "--text", OTHER, "--event", "other")
        self.old("credential", "issue", "reader", *self.by(project=self.project),
                 "--capabilities", "read", "--output", str(self.reader))  # fmt: skip
        self.tool(
            "save_progress",
            {"task": TASK, "objective": OBJECTIVE, "current_state": "The consumer is written",
             "next_actions": ["Backfill the saffron table"]},
            self.old_env,
        )  # fmt: skip
        self.stop()
        self.old("backup", "--store", str(self.store), "--control", str(self.control),
                 "--backup", str(self.old_backup))  # fmt: skip
        doomed = self.query("SELECT id FROM observations WHERE source_event='doomed'")[0][0]
        self.run([self.old_python, "-c", PURGE, str(self.store), str(self.control), doomed], self.old_env)  # fmt: skip
        if self.by_setup:  # leave the old service running, as an upgrade finds it
            self.old("--profile", "default", "status")
            check(daemon.alive(self.socket), "the old service is not running")
        if self.old_python != sys.executable:
            # Upgrading happens in place: the interpreter a host file names is the same one after.
            for path in [
                self.home / ".claude.json",
                *self.home.glob(".c*/*"),
                *self.home.glob(".grok/**/*"),
            ]:
                if path.is_file():
                    path.write_text(path.read_text().replace(self.old_python, sys.executable))
            self.bridge[0] = sys.executable

    def build_by_setup(self) -> None:
        """As the release's guide says: `memoryking setup HOST`, with `--project` where the
        release needed one, and Claude Code's MCP entry as the command setup prints adds it."""
        described = self.old("setup", "--help")
        self.setup_args = [] if "[--project PROJECT]" in described else ["--project", "demo"]
        self.hosts = [h for h in HOSTS if re.search(rf"[{{,]{h}[,}}]", described)]
        for host in self.hosts:
            said = self.old("setup", host, *self.setup_args, "--no-semantic")
            self.printed_entry(said)
        self.bridge = self.codex_entry()

    def build_by_hand(self) -> None:
        """Before `setup`: `init`, `serve` and `credential issue`, the MCP entries of the agent
        guide, and `hooks install` where the release has it."""
        self.old("init", "--store", str(self.store), "--control", str(self.control))
        if self.profile:
            self.old("profile", "add", self.profile, "--store", str(self.store), "--control", str(self.control))  # fmt: skip
        self.serve(self.old_python, self.old_env)
        self.old("credential", "issue", "agent", *self.by(project="demo"), "--capabilities",
                 "capture,read,checkpoint,handoff", "--output", str(self.agent))  # fmt: skip
        args = ["-m", "memoryking.adapters.stdio", *self.by(self.agent, "demo"), "--profile", "lean"]  # fmt: skip
        self.bridge = [self.old_python, *args]
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        config.write_text(
            f"[mcp_servers.memoryking]\ncommand = {json.dumps(self.old_python)}\n"
            f"args = {json.dumps(args)}\n"
        )
        self.claude_entry({"type": "stdio", "command": self.old_python, "args": args, "env": {}})
        self.hosts = ["claude-code", "codex"]
        self.setup_args = ["--project", "demo"]
        if self.by_hooks:
            self.hosts = list(HOSTS)
            for host in ("claude", "codex", "grok"):
                self.old("hooks", "install", "--host", host, "--scope", "user", *self.by(self.agent, "demo"))  # fmt: skip

    def claude_entry(self, entry: dict[str, Any], user: bool = False) -> None:
        """Claude Code's record of the server, as `claude mcp add` writes it: for this folder
        unless the command says `--scope user`."""
        path = self.home / ".claude.json"
        config = json.loads(path.read_text()) if path.is_file() else {}
        place = config if user else config.setdefault("projects", {}).setdefault(str(self.work), {})
        place.setdefault("mcpServers", {})["memoryking"] = entry
        path.write_text(json.dumps(config, indent=2))

    def claude_entries(self) -> list[dict[str, Any]]:
        config = json.loads((self.home / ".claude.json").read_text())
        places = [config, *config.get("projects", {}).values()]
        return [p["mcpServers"]["memoryking"] for p in places if "memoryking" in p.get("mcpServers", {})]  # fmt: skip

    def codex_entry(self) -> list[str]:
        table = setup_existing.entry(self.home / ".codex" / "config.toml")
        check(table, "Codex's config.toml has no MemoryKing entry")
        assert table is not None
        return [str(table["command"]), *map(str, table["args"])]

    # The current code's half: one method per step, in the order of STEPS

    def start(self) -> str:
        if self.by_setup:
            self.new("--profile", "default", "stop")
        self.stop()
        self.serve(sys.executable, self.new_env)
        schema = self.query("PRAGMA user_version")[0][0]
        check(schema == SCHEMA_VERSION, f"the schema is {schema}, not {SCHEMA_VERSION}")
        deadline = time.monotonic() + 30
        while True:  # what the old service left queued is done between requests
            status = json.loads(self.new("status", *self.by(), "--json"))
            if status["projection"]["frontier"] == status["position"]:
                return ""
            check(time.monotonic() < deadline, f"work is left undone: {status['jobs']}")
            time.sleep(0.2)

    def search(self) -> str:
        for text in [*NOTES.values(), PRIVATE]:
            found = self.tool("recall", {"query": text}, self.new_env)
            check(text in found, f"recall by the MCP entry did not find {text!r}")
        return ""

    def lines(self, word: str, credential: Path, project: str) -> list[str]:
        reply = json.loads(self.new("grep", *self.by(credential, project), word, "--json"))
        return [line["text"] for record in reply["records"] for line in record["lines"]]

    def grep(self) -> str:
        words = {"payment_retry": 2, "Tuesdays": 1, "quartzite": 1, "marzipan": 1}
        for word, count in words.items():
            found = self.lines(word, self.agent, self.project)
            check(len(found) == count, f"grep {word}: {len(found)} lines, not {count}")
        self.current_index()
        for word, count in words.items():
            found = self.lines(word, self.agent, self.project)
            check(len(found) == count, f"grep {word}, index current: {len(found)}, not {count}")
        return ""

    def current_index(self) -> None:
        deadline = time.monotonic() + 60
        while True:
            state = json.loads(self.new("status", *self.by(), "--json"))["lexical"]["state"]
            if state == "current":
                return
            check(time.monotonic() < deadline, f"the word index is still {state} after 60 s")
            time.sleep(0.2)

    def recall(self) -> str:
        question = "How long does the payment_retry worker wait on staging?"
        said = self.new("recall", *self.by(self.agent, self.project), "--query", question)
        check(NOTES["retry"] in said, f"recall did not give the record: {said[:300]}")
        return ""

    def resume(self) -> str:
        said = self.new("resume", *self.by(self.agent, self.project), "--task", TASK)
        for want in (OBJECTIVE, "Backfill the saffron table"):
            check(want in said, f"resume left out {want!r}: {said[:300]}")
        return ""

    def readers(self) -> str:
        check(self.lines("quartzite", self.reader, self.project), "the reader's credential reads nothing")  # fmt: skip
        check(self.lines("obsidian", self.control / "owner.credential", "other"), "the other project's record is lost")  # fmt: skip
        for word, text, who in (
            ("marzipan", PRIVATE, self.reader),
            ("verdigris", DOOMED, self.agent),
            ("obsidian", OTHER, self.agent),
        ):
            check(not self.lines(word, who, self.project), f"{who.stem} greps {word}")
            asked = " ".join(text.split()[:4])  # the packet repeats the question
            said = self.new("recall", *self.by(who, self.project), "--query", asked)
            check(text not in said, f"{who.stem} recalls {word}")
        denied = self.run(
            [sys.executable, "-m", "memoryking", "grep", *self.by(self.agent, "other"), "obsidian"],
            self.new_env, ok=False,
        )  # fmt: skip
        check(denied.returncode != 0, "the agent reads a project it has no grant for")
        return ""

    def status(self) -> str:
        said = self.new("status", *self.by())
        check("current (lexical-v2)" in said, "status does not say the word index is current")
        jobs = json.loads(self.new("status", *self.by(), "--json"))["jobs"]
        check(not jobs.get("failed"), f"failed jobs: {jobs}")
        return ""

    def doctor(self) -> str:
        said = self.new("doctor", "--store", str(self.store), "--control", str(self.control), *self.by())  # fmt: skip
        bad = [line for line in said.splitlines() if line.startswith("FAIL")]
        check(not bad, " | ".join(bad))
        return ""

    def hooks(self, hosts: list[str] | None = None) -> str | None:
        """Each command as the host runs it, with events of the host's own shape. A hook reports
        its errors on stderr and never fails the host, so what counts is what it saved."""
        ran = []
        for host in self.hosts if hosts is None else hosts:
            path = self.home / HOOK_FILES[host]
            if not path.is_file():
                continue
            found = hook_check.grok_hooks(path) if host == "grok-build" else hook_check.commands(path)  # fmt: skip
            check({"session-start", "pre-compact", "session-end"} <= set(found), f"{host}: {found}")
            tag = uuid.uuid4().hex[:8]
            fact = f"The release-{tag} deploy window opens on Tuesdays at 14:00 UTC, set by ops."
            transcript = self.home / f"rollout-{tag}.jsonl"
            events = self.events(host, tag, fact, transcript)
            for kind in ("session-start", "prompt", "turn", "pre-compact", "session-end"):
                if kind not in found:
                    continue
                done = self.run(str(found[kind]), self.new_env, json.dumps(events[kind]))
                check("memoryking hook " not in done.stderr, f"{host} {kind}: {tail(done)}")
                if kind == "session-start" and host != "grok-build":
                    check(done.stdout.strip(), f"{host}: the start hook printed no briefing")
            deadline = time.monotonic() + 20  # the turn hook saves in the background
            while not self.lines(f"release-{tag}", self.agent, self.project):
                check(time.monotonic() < deadline, f"{host}: the hooks saved nothing")
                time.sleep(0.3)
            ran.append(f"{host} {len(found)}")
        return ", ".join(ran) if ran else None

    def events(self, host: str, tag: str, fact: str, path: Path) -> dict[str, dict[str, Any]]:
        ask, session = f"When does the release-{tag} deploy window open?", f"old-{tag}"
        if host == "grok-build":
            hook_check.acp_transcript(path, session, ask, fact)
            more: dict[str, dict[str, Any]] = {
                "session-start": {"source": "new"},
                "turn": {"reason": "end_turn", "lastAssistantMessage": fact},
                "pre-compact": {"source": "manual"},
                "session-end": {"reason": "shutdown"},
            }
            made = {
                kind: hook_check.grok_event(kind, session, None if kind == "session-start" else path, **extra)
                for kind, extra in more.items()
            }  # fmt: skip
            here = {"cwd": str(self.work), "workspaceRoot": str(self.work)}
            return {kind: event | here for kind, event in made.items()}
        if host == "codex":
            hook_check.codex_rollout(path, session, ask, fact)
        else:
            hook_check.transcript(path, ask, fact)
        base = {"session_id": session, "transcript_path": str(path), "cwd": str(self.work)}
        if host == "codex":
            base |= {"model": hook_check.CODEX_MODEL, "turn_id": f"{tag}-1"}
        named = hook_check.EVENTS | hook_check.OPTIONAL
        more = {
            "session-start": {"source": "startup"},
            "prompt": {"prompt": ask},
            "turn": {"stop_hook_active": False, "last_assistant_message": fact},
            "pre-compact": {"trigger": "manual"},
            "session-end": {"reason": "other"},
        }
        return {k: {**base, "hook_event_name": named[k], **v} for k, v in more.items()}

    def semantic(self) -> str:
        try:
            return self.index_by_meaning()
        finally:
            self.keep_aside()

    def index_by_meaning(self) -> str:
        self.stop()
        self.serve(sys.executable, self.new_env, stand_in=True)
        deadline = time.monotonic() + 60
        while True:
            found = json.loads(self.new("status", *self.by(), "--json"))["semantic"]
            parts = {p["project"]: p for p in found["partitions"]}
            if {self.project, "other"} <= set(parts) and not any(
                p.get("records_left") for p in parts.values()
            ):
                break
            check(time.monotonic() < deadline, f"indexing did not finish: {found}"[:500])
            time.sleep(0.3)
        mine = parts[self.project]
        # The daemon indexes as the owner, whom two of the notes leave out: found by words only.
        want = {"records_indexed": mine["records"] - 2, "records_withheld": 2}
        check(all(mine.get(k) == v for k, v in want.items()), f"the index holds {mine}")
        said = json.loads(self.new("recall", *self.by(self.agent, self.project), "--query", "Tuesdays standup", "--json"))  # fmt: skip
        check(said["coverage"]["dense"] == "ready", f"recall did not use it: {said['coverage']}")
        check(any(g["selection_reason"] == "semantic_similarity" for g in said["guidance"]), "recall found nothing by meaning")  # fmt: skip
        return ""

    def keep_aside(self) -> None:
        """Copy the stopped store: the old release's backup is restored into the copy later."""
        self.stop()
        for name in ("store", "control"):
            shutil.copytree(getattr(self, name), self.home / "aside" / name)

    def setup(self, host: str) -> str | None:
        if host not in self.hosts:
            return None
        if not daemon.alive(self.socket):
            self.serve(sys.executable, self.new_env)
        self.run_setup(host)
        after = self.stores()
        if after != [self.store] and host != "codex" and not self.by_setup:
            self.run_setup(host, "--remove")
            for store in after:  # what the mistake left: nothing was recorded in it
                if store != self.store:
                    if daemon.alive(store / "service.sock"):
                        daemon.stop({"store": str(store), "socket": str(store / "service.sock")})
                    shutil.rmtree(store.parent)
            for name in ("default", "default-agent"):
                self.new("profile", "remove", name)
            if self.profile is None:
                self.profile = "home"
                self.new("profile", "add", "home", "--store", str(self.store), "--control", str(self.control))  # fmt: skip
            self.run_setup(host, profile=self.profile)
            check(self.stores() == [self.store], "the repair made another store")
            self.uses_one_store(host)
            raise Limit(SECOND_STORE)
        check(after == [self.store], f"the stores are now {', '.join(map(str, after))}")
        self.uses_one_store(host)
        return ""

    def run_setup(self, host: str, *more: str, profile: str | None = None) -> None:
        """Setup as the user runs it, then the command it prints for Claude Code."""
        name = ["--profile", profile] if profile else []
        said = self.new(*name, "setup", host, *self.setup_args, *(more or ("--no-semantic",)))
        if host == "claude-code" and not more:
            self.printed_entry(said)

    def printed_entry(self, said: str) -> None:
        for line in said.splitlines():
            if line.startswith("claude mcp add-json"):
                entry = json.loads(line[line.index("'") + 1 : line.rindex("'")])
                self.claude_entry(entry, "--scope user" in line)

    def uses_one_store(self, host: str) -> None:
        """The host's memory tools and its hooks all name the store of the installation."""
        config = self.home / f".{host.split('-')[0]}" / "config.toml"
        entries = self.claude_entries() if host == "claude-code" else [setup_existing.entry(config)]
        check(all(entries), f"{host} has no MemoryKing entry")
        path = self.home / HOOK_FILES[host]
        hooks = hook_check.grok_hooks(path) if host == "grok-build" else hook_check.commands(path)
        known = profiles.load(self.home / ".memoryking" / "config.toml")
        commands = [[e["command"], *e["args"]] for e in entries if e]
        commands += [shlex.split(str(command)) for command in hooks.values()]
        for command in commands:
            named = {command[n]: command[n + 1] for n in range(len(command) - 1)}
            name = named.get("--store-profile") or named.get("--profile")
            found = known[name]["store"] if name in known else Path(named["--socket"]).parent
            check(Path(found) == self.store, f"{host} uses {found}: {' '.join(command)}")

    def replay(self) -> str:
        for host in self.hosts:
            if host == "claude-code":  # doctor replays these through Windows' shells only
                self.hooks([host])
                continue
            for args in ([], ["--replay-hooks"]):
                done = self.run([sys.executable, "-m", "memoryking", "doctor", "--host", host, *args], self.new_env, ok=False)  # fmt: skip
                bad = [x for x in done.stdout.splitlines() if x.startswith("FAIL")]
                check(done.returncode == 0, f"{host}: " + (" | ".join(bad) or tail(done)))
        return ""

    def holds_everything(self) -> None:
        owner = self.control / "owner.credential"
        for word, project in (("payment_retry", self.project), ("standup", self.project), ("obsidian", "other")):  # fmt: skip
            check(self.lines(word, owner, project), f"the restored store lost {word!r}")
        check(not self.lines("verdigris", owner, self.project), "the purged record came back")

    def backup(self) -> str:
        self.stop()
        made = self.home / "new-backup"
        where = ["--store", str(self.store), "--control", str(self.control), "--backup", str(made)]
        self.new("backup", *where)
        self.new("restore", *where)
        self.serve(sys.executable, self.new_env)
        self.holds_everything()
        return ""

    def after_restore(self) -> str:
        """A restore retires every credential; the guide says to run setup again."""
        limit = None
        try:
            self.run_setup("codex")
        except StepError as exc:
            if self.by_setup or "history_changed" not in str(exc):
                raise
            limit = Limit(RETIRED)
            self.agent.unlink()
            self.new("credential", "issue", "agent", *self.by(project=self.project), "--capabilities",
                     "capture,read,checkpoint,handoff", "--output", str(self.agent))  # fmt: skip
            self.run_setup("codex")
        found = self.tool("recall", {"query": NOTES["deploys"]}, self.new_env)
        check(NOTES["deploys"] in found, "the agent does not recall")
        if limit:
            raise limit
        return ""

    def old_backup_restores(self) -> str:
        """On the copy kept aside: the store as upgraded, with its current control directory."""
        self.stop()
        self.store, self.control = self.home / "aside" / "store", self.home / "aside" / "control"
        self.profile = None
        self.new("restore", "--store", str(self.store), "--control", str(self.control),
                 "--backup", str(self.old_backup))  # fmt: skip
        self.serve(sys.executable, self.new_env)
        self.holds_everything()
        self.stop()
        return ""


def run_release(tag: str, scratch: Path, options: argparse.Namespace) -> dict[str, dict[str, str]]:
    """Every step for one release: {step: {"result": ..., "detail": ...}}."""
    results: dict[str, dict[str, str]] = {}
    installation: Installation | None = None
    started = time.monotonic()
    try:
        source = source_of(tag, scratch / "sources")
        with BUILDING:
            python = environment_of(
                source / "requirements-core.lock",
                options.environments,
                options.offline,
                options.own,
            )
        installation = Installation(tag, source, python, scratch / tag)
        i = installation
        actions: dict[str, Callable[[], str | None]] = {
            "backup": i.backup,
            "after restore": i.after_restore,
            "old backup": i.old_backup_restores,
            **{f"setup {host}": functools.partial(i.setup, host) for host in HOSTS},
        }
        for step in STEPS:
            if step == options.until:
                break
            try:
                detail = actions[step]() if step in actions else getattr(i, step)()
                result = "n/a" if detail is None and step != "build" else "pass"
            except Limit as exc:
                result, detail = "limit", str(exc)
            except (*EXPECTED, OSError, ValueError, KeyError) as exc:
                result, detail = "FAIL", str(exc) if isinstance(exc, StepError) else repr(exc)
            results[step] = {"result": result, "detail": detail or ""}
            if result == "FAIL" and step in ("build", "start"):
                break
    except EXPECTED as exc:
        results["build"] = {"result": "FAIL", "detail": str(exc)}
    finally:
        if installation is not None:
            with contextlib.suppress(*EXPECTED):
                installation.stop()
    results["seconds"] = {"result": f"{time.monotonic() - started:.0f}", "detail": ""}
    return results


def table(results: dict[str, dict[str, dict[str, str]]]) -> str:
    """Release by step in Markdown, with what each `limit` and `FAIL` means below it."""
    lines = ["| Release | " + " | ".join(STEPS) + " |", "| --- |" + " --- |" * len(STEPS)]
    notes: dict[str, list[str]] = {}
    for tag, steps in results.items():
        cells = [steps.get(step, {"result": "not run"})["result"] for step in STEPS]
        lines.append(f"| {tag} | " + " | ".join(cells) + " |")
        for step in STEPS:
            if steps.get(step, {}).get("result") in ("limit", "FAIL"):
                said = f"{steps[step]['result']} {step}: {steps[step]['detail']}"
                notes.setdefault(said, []).append(tag)
    return "\n".join(
        [*lines, "", *(f"- {', '.join(tags)}: {said}" for said, tags in notes.items())]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--release", action="append", metavar="TAG", help="Only this; repeatable")
    parser.add_argument("--jobs", type=int, default=2, help="Releases at a time (default 2)")
    parser.add_argument("--output", type=Path, metavar="NEW.json", help="Write the results here")
    parser.add_argument(
        "--environments",
        type=Path,
        default=ROOT / "tmp" / "release-environments",
        help="Where a release's own Python environment is built and kept, if it needs one",
    )
    parser.add_argument("--offline", action="store_true", help="Build no environment")
    parser.add_argument(
        "--own", action="store_true", help="Use a release's own environment even where not needed"
    )
    parser.add_argument("--until", choices=list(STEPS), help="Stop before this step")
    parser.add_argument("--scratch", type=Path, help="A new, short directory to use and keep")
    options = parser.parse_args()
    known = releases()
    missing = untagged(known)
    if missing:
        print(f"no tag here for {', '.join(missing)}; run `git fetch --tags origin`")
        return 1
    tags = options.release or [t for t in known if t in git("tag", "--list", "v*").split()]
    results = {}
    with contextlib.ExitStack() as stack:
        if options.scratch:
            options.scratch.mkdir(parents=True)
        scratch = options.scratch or Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix="mk-up-", dir="/tmp"))
        )
        with concurrent.futures.ThreadPoolExecutor(options.jobs) as pool:
            for tag, found in zip(
                tags, pool.map(lambda t: run_release(t, scratch, options), tags), strict=True
            ):
                results[tag] = found
                failed = [f"{k} ({v['detail']})" for k, v in found.items() if v["result"] == "FAIL"]
                print(f"{tag}: {'FAIL ' + '; '.join(failed) if failed else 'pass'} in {found['seconds']['result']} s", flush=True)  # fmt: skip
    print("\n" + table(results))
    if options.output:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return int(any(v["result"] == "FAIL" for found in results.values() for v in found.values()))


if __name__ == "__main__":
    sys.exit(main())
