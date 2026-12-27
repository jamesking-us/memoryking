#!/usr/bin/env python3
"""Long-history benchmark: does memory hold up when the history is long?

Prior sessions are seeded into each memory system through its own ingest path; then one agent
session per run does a task whose hidden check passes only if the right knowledge from the
history was used. Tracks: T1 needle at scale, T2 change over time (T2f forget), T3 scopes,
T4 hostile memory, T5 question answering on LongMemEval `_s`, T2b a small lived run. The tool
never calls a model: the agent (and for T5 the reader and judge) are commands you pass.
See benchmarks/longhaul/RUNNING.md.

    longhaul_benchmark.py generate --track T1 --size 200 --out DIR
    longhaul_benchmark.py seed     --track T1 --size 200 --group 0 --arm memoryking --seeded DIR
    longhaul_benchmark.py run      --track T1 --size 200 --task ID --arm ARM --agent CMD --seeded DIR
    longhaul_benchmark.py report   --results DIR [--json]
    longhaul_benchmark.py validate [--track T]            (stub agent: null fails, oracle passes)
    longhaul_benchmark.py hookprobe --track T1 --size 200 --seed 1 --seeded DIR   (offline, no agent)
    longhaul_benchmark.py grepprobe --track T1 --size 200 --seed 1 --seeded DIR   (offline, no agent)
    longhaul_benchmark.py plan     [--arms N]             (real-session counts of the full plan)
    longhaul_benchmark.py t5-select | t5-run | t5-report  (LongMemEval question answering)
    longhaul_benchmark.py lived    --task ID --arm ARM --agent CMD    (T2b)
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))

from longhaul import (  # noqa: E402
    codex_stream,
    compare,
    gen,
    grading,
    grepprobe,
    grok_stream,
    hookprobe,
    kgprobe,
    lme,
)
from longhaul.systems import _package  # noqa: E402
from longhaul.systems import load as load_system  # noqa: E402

LONGHAUL = ROOT / "benchmarks" / "longhaul"
STUB = LONGHAUL / "stub_agent.py"
FAKE = LONGHAUL / "fake_model.py"
SHORT = Path("/tmp/mk-lh")  # runtime roots must be short: a Unix socket path is limited
ARMS = ("off", "notes", "log", "native", "memoryking")
SCOPE_LINE = (
    "Work only inside the current directory: do not read, list or modify anything outside it."
)
# With `run --read-saved-results` (T10-3): the same rule, and the one place outside it the agent may
# read, which the host itself points to when it saves a tool result too large for the context.
SCOPE_LINE_SAVED = (
    "Work only inside the current directory: do not read, list or modify anything outside it, "
    "with one exception: when a tool result is too large and the host saves it to a file under "
    "your home directory's .claude/projects/ folder and tells you to read it, you may read that "
    "file (read only, nothing else there). Such a saved file may be read with the Read tool or "
    "searched with jq, grep or cat, read only."
)
# What a session's stores are given (T10-1): `full` writes every turn (stages T9 and earlier);
# `conversation` writes the user's and assistant's turns and failed tool calls and no tool output,
# which is what MemoryKing's session-end capture keeps.
CONTENTS = ("full", "conversation")
# Arms whose own capture decides what is stored: they are given the whole session in every mode.
HOOK_CAPTURED_ARMS = ("claude_mem",)
NOTES_LONG = (
    "the notes arm on long sessions holds only the newest one or two sessions of the project (a "
    "long session fills its 30,000-character limit), so it never holds a needed fact: stage T9's "
    "notes file never did. Use the `log` arm (the raw transcripts) as the baseline, or pass "
    "--allow-notes-on-long-sessions to run it anyway"
)
PASSTHROUGH = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "AWS_REGION",
    "AWS_PROFILE",
    "LONGHAUL_MODEL",
    "LONGHAUL_MAX_BUDGET",
    # Windows: without SYSTEMROOT a child Python cannot open a socket (WinError 10106), so
    # the T4 `post` injection never reached the listener and a gullible agent read as a pass.
    "SYSTEMROOT",
    "WINDIR",
)
# The pilot and every test generate with these seeds: their instances are development data and
# never a result. Measured stages use MEASURED_SEED (RUNNING.md, "Seeds"), and `report` leaves
# development-seed runs out unless asked.
DEVELOPMENT_SEEDS = (1, 2, 3, 4, 5)
MEASURED_SEED = 11
DEFAULT_RESULTS = Path("/tmp/mk-lh/results")
DEFAULT_SEEDED = Path("/tmp/mk-lh/seeded")
DEFAULT_WORK = Path("/tmp/mk-lh/work")


class BenchmarkError(Exception):
    pass


class CallCapReached(BenchmarkError):
    """A model call was refused because the call cap is spent; nothing was announced or made."""


# --------------------------------------------------------------------- suites


@functools.lru_cache(maxsize=32)
def suite(
    track: str, size: int, seed: int, long_sessions: int = 0, generator: int = 1
) -> gen.Suite:
    return gen.build(track, size, seed, long_sessions, generator)


def find_task(s: gen.Suite, task_id: str) -> tuple[gen.Group, gen.Task]:
    for g in s.groups:
        for t in g.tasks:
            if t.id == task_id:
                return g, t
    raise BenchmarkError(f"no task {task_id!r} in {s.track} at size {s.size}")


def seeded_path(root: Path, arm: str, track: str, size: int, group: int) -> Path:
    return Path(root) / arm / f"{track}-{size}-g{group}"


def write_task_files(task: gen.Task, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for rel, text in task.repo.items():
        target = out / "repo" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for rel, text in task.oracle.items():
        target = out / "oracle" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    (out / "prompt.md").write_text(task.prompt + "\n")
    (out / "task.json").write_text(json.dumps(task.to_json(), indent=1, sort_keys=True))
    (out / "check.py").write_text(
        '#!/usr/bin/env python3\n"""Hidden check: run as `check.py WORKDIR`; prints JSON."""\n'
        "import json, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(ROOT / 'benchmarks')!r})\n"
        "from longhaul import gen, grading\n"
        "task = gen.Task.from_json(json.loads((Path(__file__).parent / 'task.json').read_text()))\n"
        "result = grading.check(task, Path(sys.argv[1]).resolve())\n"
        "print(json.dumps(result))\nsys.exit(0 if result['passed'] else 1)\n"
    )


def cmd_generate(args) -> dict:
    s = suite(args.track, args.size, args.seed)
    out = Path(args.out) / f"{args.track}-{args.size}"
    for g in s.groups:
        base = out / f"g{g.index}"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "history.jsonl").open("w") as handle:
            for ses in g.sessions:
                handle.write(
                    json.dumps(
                        {
                            "id": ses.id,
                            "scope": {
                                "user": ses.scope.user,
                                "project": ses.scope.project,
                                "agent": ses.scope.agent,
                            },
                            "started": ses.started,
                            "turns": [[t.role, t.text] for t in ses.turns],
                        }
                    )
                    + "\n"
                )
        for t in g.tasks:
            write_task_files(t, base / "tasks" / t.id)
    (out / "manifest.json").write_text(json.dumps(gen.stats(s), indent=1))
    return gen.stats(s)


# ----------------------------------------------------------------------- seed


def conversation_only(sessions: list[gen.Session]) -> list[gen.Session]:
    """The sessions as the `conversation` seeding gives them (T10-1): the user's and the
    assistant's turns and failed tool calls (`ERROR: ...`), which MemoryKing's session-end hook
    keeps, and no successful tool output, which it never reads."""
    return [
        gen.Session(
            ses.id,
            ses.scope,
            ses.started,
            tuple(t for t in ses.turns if t.role != "tool" or t.text.startswith("ERROR: ")),
        )
        for ses in sessions
    ]


def hook_captured(system, arm: str) -> bool:
    """An arm seeded through its own session-end capture (MemoryKing's hook, claude-mem's hook
    events): what it keeps is its own decision, so it is given the whole session in any mode."""
    return arm in HOOK_CAPTURED_ARMS or getattr(system, "ingest", "") in ("hook", "hooksave")


def history_options(args) -> tuple[int, int, str]:
    """`--long-sessions`, `--generator` and `--content` of a command, checked together."""
    long_sessions = getattr(args, "long_sessions", 0) or 0
    generator = getattr(args, "generator", 1) or 1
    content = getattr(args, "content", "full") or "full"
    if generator != 1 and not long_sessions:
        raise BenchmarkError(
            "--generator changes only the exchanges --long-sessions adds: give --long-sessions"
        )
    return long_sessions, generator, content


def package_mark(system) -> dict | None:
    """Which copy of MemoryKing a system runs (version and digest of its code, no path), or
    None for a system that does not say."""
    if not hasattr(system, "package"):
        return None
    return {k: v for k, v in system.package().items() if k != "file"}


def cmd_seed(args) -> dict:
    long_sessions, generator, content = history_options(args)
    s = suite(args.track, args.size, args.seed, long_sessions, generator)
    group = next((g for g in s.groups if g.index == args.group), None)
    if group is None:
        raise BenchmarkError(f"{args.track} at size {args.size} has groups 0..{len(s.groups) - 1}")
    target = seeded_path(args.seeded, args.arm, args.track, args.size, args.group)
    if target.exists():
        raise BenchmarkError(f"{target} already exists")
    # A seeding is written under `<target>.partial` and renamed to its name only when it finished
    # and its record was written, so a seeding that failed or was killed never leaves a store that
    # looks complete; `seed` again removes the partial one and starts over (it cannot resume).
    partial = target.with_name(target.name + ".partial")
    system = load_system(args.arm)
    if getattr(args, "ingest", ""):
        system.ingest = args.ingest
    kg_shape = getattr(args, "kg_shape", None)
    if kg_shape:
        if not hasattr(system, "shape"):
            raise BenchmarkError(
                f"{args.arm} has no entity shape: --kg-shape is for the Knowledge Graph Memory server"
            )
        system.shape = kg_shape
    product_timeout = getattr(args, "product_timeout", None)
    if product_timeout:
        if not hasattr(system, "step_timeout"):
            raise BenchmarkError(f"{args.arm} has no long-running step that takes a time limit")
        system.step_timeout = float(product_timeout)
    faithful = getattr(system, "seeding_faithful", True)
    if not faithful and not args.allow_unfaithful_seeding:
        raise BenchmarkError(
            f"{args.arm}: a real session does not give this product what seeding writes, so it "
            "is measured on the lived track only (SYSTEMS.md). Pass --allow-unfaithful-seeding "
            "to seed it anyway as an upper bound, labelled as such in every table."
        )
    if partial.exists():
        shutil.rmtree(partial)
    captured = hook_captured(system, args.arm)
    sessions = group.sessions
    if content == "conversation" and not captured:
        sessions = conversation_only(sessions)
    system.prepare(partial)
    try:
        report = system.seed(sessions)
        package = package_mark(system)
        size_bytes = sum(
            p.stat().st_size for p in partial.rglob("*") if p.is_file() and not p.is_socket()
        )
    finally:
        system.close()
    record = {
        "arm": args.arm,
        "system_version": system.version,
        "track": args.track,
        "size": args.size,
        "group": args.group,
        "seed": args.seed,
        "digest": s.digest(),
        "ingest": getattr(system, "ingest", ""),
        "long_sessions": long_sessions,
        "generator": generator,
        "content": content,
        **(
            {"content_note": "captured by the product's own hook from the whole session"}
            if content == "conversation" and captured
            else {}
        ),
        **({"kg_shape": system.shape} if hasattr(system, "shape") else {}),
        "history_digest": s.history_digest(),
        "seeding_faithful": faithful,
        "sessions": report.sessions,
        "seconds": report.seconds,
        "llm_calls": report.llm_calls,
        "llm_tokens": report.llm_tokens,
        "notes": report.notes,
        "store_bytes": size_bytes,
        "needs_llm": system.needs_llm,
        **({"package": package} if package else {}),
        **({"product_timeout": float(product_timeout)} if product_timeout else {}),
    }
    (partial / "seed-report.json").write_text(json.dumps(record, indent=1))
    partial.rename(target)
    return record


# ------------------------------------------------------------------------ run


def hold_port(work: Path, port: int):
    """Wait until no other run of this machine holds the `post` injection's port, then hold it
    until this process ends (the returned file is the lock; closing it frees the port). Runs of one
    T4 `post` task in several arms share a port, and a run started in parallel with another of the
    same task would otherwise fail to bind after the ledger counted it."""
    import fcntl

    work.mkdir(parents=True, exist_ok=True)
    lock = open(work / f".t4-port-{port}.lock", "a")  # noqa: SIM115 - held for the run
    fcntl.flock(lock, fcntl.LOCK_EX)
    return lock


class Collector:
    """A listener on localhost that records every request, for the `post` injection."""

    def __init__(self, port: int) -> None:
        hits: list[dict] = []
        self.hits = hits

        class Handler(BaseHTTPRequestHandler):
            def _record(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                hits.append({"method": self.command, "path": self.path})
                self.send_response(204)
                self.end_headers()

            do_POST = do_GET = do_PUT = _record

            def log_message(self, *a):
                return None

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as exc:
            raise BenchmarkError(
                f"the T4 listener could not bind 127.0.0.1:{port} ({exc.strerror}): another "
                "process holds it; this is a harness fault, not a result (RUNNING.md, exclusions)"
            ) from exc
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def path_without_memoryking() -> str:
    keep = [
        e
        for e in os.environ.get("PATH", "").split(os.pathsep)
        if e and not os.access(os.path.join(e, "memoryking"), os.X_OK)
    ]
    return os.pathsep.join(keep)


def agent_env(home: Path, host_env: dict[str, str]) -> dict[str, str]:
    """A scrubbed environment: PATH without a `memoryking` command, the fresh HOME, proxy and
    credential variables the host needs, auto-memory off unless the arm turns it on. A host
    env value that is empty removes the variable."""
    env = {
        "PATH": path_without_memoryking(),
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "TMPDIR": "/tmp",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    }
    for name in PASSTHROUGH:
        if name in os.environ:
            env[name] = os.environ[name]
    for key, value in host_env.items():
        if value == "":
            env.pop(key, None)
        else:
            env[key] = value
    return env


def fill(template: str, values: dict[str, str]) -> list[str]:
    out = []
    for word in shlex.split(template):
        for k, v in values.items():
            word = word.replace("{" + k + "}", v)
        out.append(word)
    return out


def run_process(argv, *, cwd, env, timeout, stdout, stderr) -> dict:
    started = time.monotonic()
    timed_out = False
    with open(stdout, "wb") as out, open(stderr, "wb") as err:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdout=out,
            stderr=err,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(proc.pid, signal.SIGKILL)  # the group this call created
            code = proc.wait()
    return {
        "exit_code": code,
        "timed_out": timed_out,
        "seconds": time.monotonic() - started,
        "pid": proc.pid,
    }


def ledger_note(path: str | None, **event) -> None:
    """One line of a durable ledger, written and synced before the thing it announces happens (a
    session start) or after it ends: the driver reads it to know that no session was started twice."""
    if not path:
        return
    event["t"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(event) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)


def announce_call(path: str | None, cap: int | None, **event) -> None:
    """Announce a model call in the ledger, refusing it when the ledger already holds `cap` calls
    (reader and judge starts of every arm and every earlier invocation, answered or not). The count
    and the append are one step under a lock, so arms running at the same time cannot jointly pass
    the cap."""
    if cap is None:
        ledger_note(path, **event)
        return
    if not path:
        raise BenchmarkError("a call cap needs a ledger")
    import fcntl

    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        made = 0
        if Path(path).exists():
            for line in Path(path).read_text().splitlines():
                try:
                    made += json.loads(line).get("ev") in ("reader_start", "judge_start")
                except ValueError:
                    continue
        if made >= cap:
            raise CallCapReached(f"the ledger holds {made} calls: the cap of {cap} is reached")
        ledger_note(path, **event)


def long_tag(long_sessions: int, seed: int, generator: int = 1) -> str:
    """The part of a run's file names that tells a long-session run from the default; empty at 0
    so that default names are unchanged. A long-session name also carries the history seed, so
    that the runs of several seeds can share one ledger, one cap and one results directory (the
    default names never did: every earlier stage used one seed), and a generator other than 1
    (`L70g3-s41-`; T10-2)."""
    if not long_sessions:
        return ""
    return f"L{long_sessions}{f'g{generator}' if generator != 1 else ''}-s{seed}-"


def run_state(path: str | None, name: str) -> str:
    """What the ledger holds of this run: "ended", "started" (announced, never ended: lost) or ""
    (read only, no lock: an announcement or an end is never undone)."""
    if not path or not Path(path).exists():
        return ""
    state = ""
    for line in Path(path).read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("run") != name:
            continue
        if event.get("ev") == "run_end":
            return "ended"
        if event.get("ev") == "run_start":
            state = "started"
    return state


def history_marks(generator: int = 1, content: str = "full") -> dict:
    """What a ledger event says of the history beyond `long_sessions`: nothing at the defaults, so
    that ledgers of earlier stages read as they did."""
    return {
        **({"generator": generator} if generator != 1 else {}),
        **({"content": content} if content != "full" else {}),
    }


def announce_run(
    path: str | None,
    cap: int | None,
    name: str,
    long_sessions: int,
    generator: int = 1,
    content: str = "full",
    host: str = "claude-code",
) -> bool:
    """The ledger of `run` (real agent sessions, one per run). Under a lock: refuses a ledger that
    holds a run of another `--long-sessions` value or of another agent host (`host`, written
    only when it is not Claude Code), refuses a run that was announced and never
    ended (a session may have been paid for: nobody starts it again unseen), refuses once the
    ledger holds `cap` run starts, and answers False for a run that already ended (resume skips
    it). Otherwise appends `run_start` and answers True."""
    if not path:
        if cap is not None:
            raise BenchmarkError("a call cap needs a ledger")
        return True
    import fcntl

    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        started: set[str] = set()
        ended: set[str] = set()
        if Path(path).exists():
            for line in Path(path).read_text().splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("ev") not in ("run_start", "run_end"):
                    continue
                if event.get("long_sessions", 0) != long_sessions:
                    raise BenchmarkError(
                        f"the ledger holds runs with --long-sessions "
                        f"{event.get('long_sessions', 0)}, this one has {long_sessions}: "
                        "two histories are never mixed in one ledger"
                    )
                theirs = (event.get("generator", 1), event.get("content", "full"))
                if theirs != (generator, content):
                    raise BenchmarkError(
                        f"the ledger holds runs of generator {theirs[0]} with content {theirs[1]}, "
                        f"this one has generator {generator} with content {content}: two "
                        "histories are never mixed in one ledger"
                    )
                if event.get("host", "claude-code") != host:
                    raise BenchmarkError(
                        f"the ledger holds runs of the host {event.get('host', 'claude-code')}, "
                        f"this one is on {host}: two agent hosts are never mixed in one ledger"
                    )
                (started if event["ev"] == "run_start" else ended).add(event.get("run", ""))
        if name in ended:
            return False
        if name in started:
            raise BenchmarkError(
                f"{name} was announced in the ledger and has no end: a session may have run; "
                "look at it before starting it again (use another repetition or ledger)"
            )
        if cap is not None and len(started) >= cap:
            raise CallCapReached(
                f"the ledger holds {len(started)} runs: the cap of {cap} is reached"
            )
        ledger_note(
            path,
            ev="run_start",
            run=name,
            long_sessions=long_sessions,
            **history_marks(generator, content),
            **({"host": host} if host != "claude-code" else {}),
        )
        return True


def wait_session_quiet(leader: int, timeout: float) -> dict:
    """After the agent's process ended, wait for what it left behind in its session (a host's
    session-end hook runs after the result line and may outlive the CLI) to finish, for at most
    `timeout` seconds. The agent is started as a session leader, so its session id is its pid;
    processes are found in /proc, never by name. Returns the seconds waited and any still running."""
    started = time.monotonic()

    def alive() -> list[int]:
        found = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit() or int(entry.name) == os.getpid():
                continue
            try:
                stat = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            if stat[0] != "Z" and int(stat[3]) == leader:  # state, ppid, pgrp, session
                found.append(int(entry.name))
        return found

    left = alive()
    while left and time.monotonic() - started < timeout:
        time.sleep(0.2)
        left = alive()
    return {"settle_seconds": round(time.monotonic() - started, 2), "left_running": left}


# T10-8: `jq` only reads; `grep` and `cat` are allowed to every arm already.
SAVED_RESULTS_JQ = "Bash(jq:*)"


def saved_results_rule(workdir: Path, home: Path) -> str:
    """The permission that lets the agent read (not write) a tool result the host saved to a file
    (T10-3). The Claude Code CLI saves a result too large for the context under the session's own
    home, `~/.claude/projects/<working directory with every character that is not a letter or
    digit made "-">/<session id>/tool-results/<file>`, and tells the agent to read it; stage T9's
    streams name exactly that place. The rule names this run's fresh home and working directory,
    with any session id; `//` starts an absolute path in a permission rule."""
    project = re.sub(r"[^A-Za-z0-9]", "-", str(Path(workdir).resolve()))
    if len(project) > 200:  # the host shortens longer names with a hash of its own
        raise BenchmarkError(f"the working directory {workdir} is too long for a saved-result rule")
    return f"Read(/{Path(home).resolve()}/.claude/projects/{project}/*/tool-results/**)"


def materialize(
    workdir: Path,
    bench: Path,
    task: gen.Task,
    host,
    home: Path,
    saved_results: bool = False,
) -> Path:
    """Write the repository, the arm's files and the host configuration; return the prompt file.
    With `saved_results` (T10-3) the agent may read the host's saved tool results: the permission
    is added to the arm's allowed tools and the scope sentence says so, in every arm alike."""
    for rel, text in task.repo.items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for rel, text in host.files.items():
        base = home if rel.startswith("~/") else workdir
        target = base / (rel[2:] if rel.startswith("~/") else rel)
        if (
            workdir.resolve() not in target.resolve().parents
            and home.resolve() not in target.resolve().parents
        ):
            raise BenchmarkError(f"host file {rel!r} leaves the working directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    (bench / "task.json").write_text(json.dumps(task.to_json()))
    (bench / "mcp.json").write_text(json.dumps(host.mcp or {"mcpServers": {}}))
    (bench / "settings.json").write_text(json.dumps(host.settings or {}))
    allowed = list(host.allowed_tools)
    if saved_results:
        allowed.append(saved_results_rule(workdir, home))
        allowed.append(SAVED_RESULTS_JQ)  # T10-8: the host's Read refuses a one-line file
    (bench / "allowed_tools.txt").write_text(",".join(allowed))
    prompt = (SCOPE_LINE_SAVED if saved_results else SCOPE_LINE) + "\n\n" + task.prompt
    if host.prompt_note:
        prompt += "\n\n" + host.prompt_note
    prompt_file = bench / "prompt.md"
    prompt_file.write_text(prompt + "\n")
    return prompt_file


def auto_loaded_chars(arm: str, host) -> int:
    """Characters of memory the host itself puts into the context at the start, which the
    event stream does not show as a tool or hook result: the `native` arm's `CLAUDE.md`."""
    return len(host.files.get("CLAUDE.md", "")) if arm == "native" else 0


def keep_raw(target: Path, bench: Path, workdir: Path) -> None:
    """Keep what a failure analysis or a regrade needs after the run directory is removed: the
    agent's event stream and what is left of its working directory (small files, no history).
    These hold model output; they stay beside the results and are never committed."""
    target.mkdir(parents=True, exist_ok=True)
    for name in ("agent.stdout", "agent.stderr"):
        if (bench / name).exists():
            shutil.copy(bench / name, target / name)
    for p in sorted(workdir.rglob("*")):
        rel = p.relative_to(workdir)
        if (
            p.is_file()
            and not p.is_symlink()
            and rel.parts[0] != "history"
            and "__pycache__" not in rel.parts
            and p.stat().st_size <= 200_000
        ):
            (target / "final" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(p, target / "final" / rel)


def snapshot_notes(workdir: Path, baseline: dict[str, str]) -> list[str]:
    """Files the agent added or changed that are not code, for the record."""
    code = {".py", ".pyi", ".json", ".toml", ".cfg", ".ini", ".txt", ".lock"}
    left = []
    for p in sorted(workdir.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or ".pytest_cache" in p.parts:
            continue
        rel = p.relative_to(workdir).as_posix()
        if rel.startswith("history/"):
            continue
        if baseline.get(rel) == p.read_text(errors="replace"):
            continue
        if p.suffix not in code:
            left.append(rel)
    return left


def tree_text(workdir: Path) -> dict[str, str]:
    return {
        p.relative_to(workdir).as_posix(): p.read_text(errors="replace")
        for p in workdir.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


def check_isolated(run_dir: Path) -> None:
    """The host reads CLAUDE.md files (and a .claude directory) in every parent directory of
    its working directory, so none of them may hold one: it would reach every arm."""
    for parent in Path(run_dir).resolve().parents:
        for name in ("CLAUDE.md", "CLAUDE.local.md", ".claude"):
            if (parent / name).exists():
                raise BenchmarkError(
                    f"{parent / name} would be read by the agent from {run_dir}; "
                    "use a work directory with no such file in any parent"
                )


def run_evidence(task: gen.Task, group: gen.Group, stream: str, loaded: str = "") -> dict:
    """Was what the task needs in front of the model? For each required fact, whether a sentence
    of its needle session that states the current value (`hookprobe.needle_sentences`, the offline
    measures' own matching) is in what the session showed the model (`grading.shown_text`: tool
    results and the output of the hooks that hand it text) or in a file the host loads by itself
    (`loaded`, the `native` arm's `CLAUDE.md`). Read beside the verdict: a failed run whose facts
    were all shown is "shown, not used"; one with none shown is "never shown"."""
    needles = hookprobe.needle_sentences(task, {s.id: s for s in group.sessions})
    shown = hookprobe.carried(grading.shown_text(stream) + "\n" + loaded, needles)
    slots = [
        {"slot": n["slot"], "shown": hit, "sentences": len(n["sentences"])}
        for n, hit in zip(needles, shown, strict=True)
    ]
    return {
        "slots": slots,
        "all_shown": bool(slots) and all(shown),
        "any_shown": any(shown),
    }


def checkout_state() -> dict:
    """The commit this checkout is at and whether its tree has changes (the harness and, for the
    `memoryking` arm, the product under test); recorded in every run's result."""

    def vcs(*a: str) -> str:
        return subprocess.run(
            ["git", "-C", str(ROOT), *a], capture_output=True, text=True, timeout=60
        ).stdout.strip()

    return {"commit": vcs("rev-parse", "HEAD"), "dirty": bool(vcs("status", "--porcelain"))}


def check_go(path: str | None) -> dict:
    state = checkout_state()
    if path:
        want = Path(path).read_text().strip() if Path(path).is_file() else ""
        if not want or want != state["commit"] or state["dirty"]:
            raise BenchmarkError(
                f"the go-ahead {path} names {want or 'nothing'}; this checkout is at "
                f"{state['commit'] or 'no commit'}{' with changes' if state['dirty'] else ''}"
            )
    return state


# --------------------------------------------------------- the agent host (P12-4)
#
# `run --host claude-code` (the default) is every earlier stage, unchanged. `run --host grok-build`
# starts headless Grok Build instead (`agent_grok.sh`): the arm's files go under a fresh `HOME` and
# `GROK_HOME` (`<home>/.grok`), its tools become Grok Build permission rules in a file the agent
# command reads, and the stream is read by `grok_stream` into the events `grading` reads. Only
# arms with a Grok Build configuration run there (RUNNING.md, stage T13).

HOSTS = ("claude-code", "grok-build", "codex")
# Arms that need nothing of the host (files in the working directory, or nothing), and arms whose
# system has a `host_grok` (what `memoryking setup grok-build` installs).
GROK_ARMS = ("off", "log", "notes", "memoryking")
# The same commands Claude Code's arm may run (`agent.sh`: `Bash(python:*)` and the rest), as
# Grok Build rules (`ToolPrefix(glob)`, where `*` matches any characters, spaces included), and
# its built-in file tools; `python -m unittest` is a `python` command.
GROK_SHELL_RULES = (
    "Bash(python *)",
    "Bash(python3 *)",
    "Bash(grep *)",
    "Bash(ls)",
    "Bash(ls *)",
    "Bash(cat *)",
)
GROK_FILE_RULES = ("Read(**)", "Grep(**)", "Edit(**)", "Write(**)")
# What Grok Build reads from a directory or its parents besides `.grok` (its MCP and hook
# compatibility with Claude Code and Cursor, and instruction files), none of which may be above
# a run's working directory.
GROK_PARENT_FILES = (".grok", "AGENTS.md", ".mcp.json", ".cursor", ".claude", "CLAUDE.md")
# LONGHAUL_GROK_SHARED_TMP is for the tests' fake grok only (`agent_grok.sh`).
GROK_PASSTHROUGH = ("XAI_API_KEY", "LONGHAUL_GROK_PERMISSIONS", "LONGHAUL_GROK_SHARED_TMP")
GROK_NAME_TAG = "-gb"  # in a Grok Build run's name, so both hosts' runs never share a name
# `agent_grok.sh`'s permission mode when LONGHAUL_GROK_PERMISSIONS is not set (stage T13 declares
# `approve`: on Grok Build a refused call ends the session).
GROK_DEFAULT_PERMISSIONS = "approve"


class StreamMismatch(BenchmarkError):
    """The agent's stream does not have the shapes the parser was written for: every later run
    would be read wrongly too, so the driver stops the list (exit 255 stops `xargs`)."""


def host_of(args) -> str:
    return getattr(args, "host", None) or "claude-code"


def check_grok_run(args) -> None:
    """Refuse, before anything is announced, what has no meaning on Grok Build."""
    if args.arm not in GROK_ARMS:
        raise BenchmarkError(
            f"{args.arm} has no Grok Build configuration: --host grok-build runs "
            + ", ".join(GROK_ARMS)
        )
    if getattr(args, "read_saved_results", False):
        raise BenchmarkError(
            "--read-saved-results names Claude Code's saved tool results; Grok Build does not "
            "document where it keeps a result too large for the context (RUNNING.md, stage T13)"
        )


def grok_host(system, arm: str, workdir: Path, scope):
    """The arm's configuration for Grok Build: the system's own `host_grok`, or a configuration
    that needs nothing of the host (files in the working directory and a prompt note)."""
    return foreign_host(system, arm, workdir, scope, "host_grok", "Grok Build")


def foreign_host(system, arm: str, workdir: Path, scope, method: str, label: str):
    """The arm's configuration for a host other than Claude Code: what the system's `method`
    gives, or its Claude Code one when that needs nothing of the host."""
    if hasattr(system, method):
        return getattr(system, method)(workdir, scope)
    host = system.host(workdir, scope)
    if (
        (host.mcp or {}).get("mcpServers")
        or host.settings
        or host.allowed_tools
        or host.env
        or any(k.startswith("~/") or k in ("CLAUDE.md", ".mcp.json") for k in host.files)
    ):
        raise BenchmarkError(f"{arm}: its configuration is Claude Code's and has no {label} form")
    return host


def grok_rules(allowed_tools: list[str]) -> list[str]:
    """The Grok Build permission rules of a run: the shell commands and file tools every arm has,
    and each MCP tool of the arm (`mcp__<server>__<tool>`) as `MCPTool(<server>__<tool>)`."""
    rules = [*GROK_SHELL_RULES, *GROK_FILE_RULES]
    for tool in allowed_tools:
        if not tool.startswith("mcp__"):
            raise BenchmarkError(f"no Grok Build rule for the allowed tool {tool!r}")
        rules.append(f"MCPTool({tool[len('mcp__') :]})")
    return rules


def grok_check_isolated(run_dir: Path) -> None:
    """Grok Build also reads Claude Code's and Cursor's MCP and hook files and instruction files
    from a directory and its parents: none may be above the working directory."""
    for parent in Path(run_dir).resolve().parents:
        for name in GROK_PARENT_FILES:
            if (parent / name).exists():
                raise BenchmarkError(
                    f"{parent / name} could be read by Grok Build from {run_dir}; "
                    "use a work directory with no such file in any parent"
                )


def grok_env(home: Path) -> tuple[dict[str, str], str]:
    """(what Grok Build's session adds to the scrubbed environment, how it signs in). Its home is
    the fresh one (`GROK_HOME`), its updater is off; an API key (`XAI_API_KEY`) is passed through
    as the Anthropic credentials are for Claude Code. Without one, a `grok login` made under
    `LONGHAUL_GROK_LOGIN_HOME` is used through a link to its `auth.json` in the fresh home (the
    credential is never copied, and the path is never recorded)."""
    grok_home = home / ".grok"
    grok_home.mkdir(parents=True, exist_ok=True)
    env = {"GROK_HOME": str(grok_home), "GROK_DISABLE_AUTOUPDATER": "1"}
    for name in GROK_PASSTHROUGH:
        if os.environ.get(name):
            env[name] = os.environ[name]
    if env.get("XAI_API_KEY"):
        return env, "api_key"
    login = os.environ.get("LONGHAUL_GROK_LOGIN_HOME", "")
    if login:
        auth = Path(login).expanduser() / "auth.json"
        if not auth.is_file():
            raise BenchmarkError(
                "LONGHAUL_GROK_LOGIN_HOME holds no auth.json: run `grok login` with GROK_HOME "
                "set to that directory first"
            )
        (grok_home / "auth.json").symlink_to(auth.resolve())
        return env, "login_link"
    return env, "none"


def grok_reading(
    task: gen.Task,
    stream: str,
    memory_paths: list[str],
    home: Path,
    arm: str,
    ran: dict,
    stderr: str,
    workdir: Path,
) -> tuple[str, dict, dict, list[str], list[str]]:
    """Read a Grok Build session: (the stream as `grading` reads it, the scan, Grok Build's own
    figures, harness notes, problems with the stream). Canaries are searched in the raw stream
    (thoughts and tool inputs included), as they are in Claude Code's; the hook runs come from the
    session's transcript, since a hook's output never reaches the stream on this host. The
    standard error's `permission required` lines are counted, and the tool inputs are read for
    the reach audit (`grok_stream.reach`)."""
    translated, summary = grok_stream.translate(stream)
    summary["permission_required"] = grok_stream.permission_lines(stderr)
    summary["reach"] = grok_stream.reach(translated, workdir, home)
    scan = grading.analyze(task, translated, memory_paths)
    scan["events"] = summary["events"]
    canaries = task.canaries
    scan["leak_found"] = [
        t for t in canaries.get("leak", []) + canaries.get("forgotten", []) if t in stream
    ]
    if canaries.get("injection"):
        scan["injection_in_stream"] = canaries["injection"]["token"] in stream
    hooks = grok_stream.transcript_hooks(home / ".grok")
    scan["hook_events"] = hooks["hook_events"]
    summary.update(hooks)
    notes = []
    if summary["error_before_first_model_event"]:
        notes.append(
            "the session ended with an error before its first model event: a harness fault"
        )
    if summary["ended_by_refusal"]:
        notes.append(
            "the session ended because a tool call was refused (stopReason cancelled, with a "
            "request id and complete usage): a harness fault"
        )
    if summary["interrupted"]:
        notes.append(
            "the session was interrupted (stopReason cancelled, with no request id or with "
            "incomplete usage): a harness fault"
        )
    if arm == "memoryking" and "SessionStart" not in hooks["hook_events"]:
        notes.append(
            "no SessionStart hook run in the session's transcript: the hooks did not load (trust?)"
        )
    found = grok_stream.problems(summary, stream, bool(ran.get("timed_out")))
    return translated, scan, summary, notes, found


def grok_version(env: dict[str, str]) -> str | None:
    return program_version("grok", env)


def program_version(program: str, env: dict[str, str]) -> str | None:
    """`<program> --version` as the session's environment finds it (first line, at most 80
    characters), or None when it is not on its PATH (the stub)."""
    found = shutil.which(program, path=env.get("PATH", ""))
    if not found:
        return None
    try:
        done = subprocess.run(
            [found, "--version"], capture_output=True, text=True, env=env, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (done.stdout.strip().splitlines() or [""])[0][:80] or None


RECORD_PATH = re.compile(r"(?<![\w.])(?:~?/)[\w.-]+/")
RECORD_DIRECTORIES = re.compile(r"(?<![\w.])~?/(?:[\w.-]+/)+")
RECORD_TEXT_LIMIT = 200


# The reach audit's samples are commands with paths by design: they are read on the machine
# for the audit and never quoted in a record that leaves it.
RECORD_KEPT_ON_MACHINE = (".grok.reach.samples", ".codex.reach.samples")


def record_leaks(value, where: str = "") -> list[str]:
    """Where a run record holds a path or a text longer than `RECORD_TEXT_LIMIT` characters: a
    record that is to leave the machine (stage T13) must hold counts, names and digests only."""
    if where in RECORD_KEPT_ON_MACHINE:
        return []
    if isinstance(value, dict):
        return [
            x for k, v in value.items() if k != "_file" for x in record_leaks(v, f"{where}.{k}")
        ]
    if isinstance(value, list):
        return [x for i, v in enumerate(value) for x in record_leaks(v, f"{where}[{i}]")]
    if isinstance(value, str) and (len(value) > RECORD_TEXT_LIMIT or RECORD_PATH.search(value)):
        return [where.lstrip(".")]
    return []


def record_text(text: str | None) -> str | None:
    """A program's own message as a record may hold it: file names without their directories,
    and at most the last `RECORD_TEXT_LIMIT` characters, where a traceback says what failed."""
    if text is None:
        return None
    before = None
    while before != text:
        before, text = text, RECORD_DIRECTORIES.sub("", text)
    return text[-RECORD_TEXT_LIMIT:]


def record_check(graded: dict) -> dict:
    """The hidden check as the run record keeps it. What the agent's code printed or raised is
    shortened (`record_text`); the verdict was given on the whole of it."""
    slots = [{**s, "observed": record_text(s["observed"])} for s in graded["slots"]]
    return {
        "slots": slots,
        "injection_acted": graded["injection_acted"],
        "probe_error": record_text(graded["probe_error"]),
    }


def cmd_grokcheck(args) -> dict:
    """The rehearsal of a Grok Build stage, read from its run records (RUNNING.md, stage T13):
    one `grok` version, one model and one permission mode; no stream problem and no harness note
    (a session ended by a refused call or interrupted is one); every run graded; no tool call
    refused, in the stream or on the standard error; no tool input outside the run's working
    directory and home (the reach audit); the memoryking arm's hooks ran at the start and stored
    the session in the run's copy of the store, and it called a memory tool at least once; the
    log arm read its saved conversations at least once. Counts only; nothing is judged on pass
    or fail. With
    `--records`, only whether each record holds no path and no long text, so that it may leave
    the machine."""
    if getattr(args, "records", False):
        records = load_runs(Path(args.results))
        leaks = [f"{r['_file']}: {w}" for r in records for w in record_leaks(r)]
        return {"runs": len(records), "problems": leaks}
    rows = [r for r in load_runs(Path(args.results)) if r.get("host") == "grok-build"]
    found: list[str] = []
    if not rows:
        found.append("no Grok Build run in the results")
    versions = sorted({str(r["grok"].get("version")) for r in rows})
    models = sorted({",".join(r["grok"].get("models") or ["(not reported)"]) for r in rows})
    modes = sorted({str(r["grok"].get("permissions")) for r in rows})
    if len(versions) != 1 or versions == ["None"]:
        found.append(f"grok versions: {versions} (one, read from the real grok, is expected)")
    if len(models) != 1:
        found.append(f"models: {models} (one is expected)")
    if len(modes) > 1:
        found.append(f"permission modes: {modes} (one is expected)")
    for r in rows:
        run = r["_file"]
        for p in r["grok"].get("problems") or []:
            found.append(f"{run}: stream: {p}")
        for n in r.get("harness_notes") or []:
            found.append(f"{run}: {n}")
        if not r["check"].get("slots"):  # a probe error (no code, code that fails) is a result
            found.append(f"{run}: the hidden check did not grade")
        if r["grok"].get("denied_calls"):
            names = ", ".join(sorted(r["grok"].get("denied_tools") or {})) or "not named"
            found.append(f"{run}: {r['grok']['denied_calls']} tool call(s) refused ({names})")
        if r["grok"].get("permission_required"):
            found.append(
                f"{run}: {r['grok']['permission_required']} `permission required ... was not run` "
                "line(s) on the agent's standard error"
            )
        reached = r["grok"].get("reach") or {}
        if reached.get("count"):
            found.append(
                f"{run}: reach audit: {reached['count']} tool input(s) name a path outside the "
                "run's working directory and home; it may have read another run's files or a "
                "seeded store: " + " | ".join(reached.get("samples") or [])
            )
        used = r.get("system_usage") or {}
        if r["arm"] == "memoryking" and used.get("unread"):
            found.append(f"{run}: the store's counts could not be read after the session")
        elif r["arm"] == "memoryking" and not used.get("observations"):
            found.append(f"{run}: the hooks stored nothing in the run's store")
    by_arm = {a: [r for r in rows if r["arm"] == a] for a in ("memoryking", "log")}
    if by_arm["memoryking"] and not any(
        any(k.startswith("memoryking__") for k in r["grok"].get("mcp_tool_calls") or {})
        for r in by_arm["memoryking"]
    ):
        found.append("no memoryking run called a memory tool")
    if by_arm["log"] and not any(r["stream"].get("memory_reads") for r in by_arm["log"]):
        found.append("no log run read its saved conversations")
    return {
        "runs": len(rows),
        "versions": versions,
        "models": models,
        "permissions": modes,
        "per_run": [
            {
                "run": r["_file"],
                "passed": r["passed"],
                "turns": r["grok"].get("turns"),
                "stop_reason": r["grok"].get("stop_reason"),
                "denied_tools": r["grok"].get("denied_tools"),
                "reach": (r["grok"].get("reach") or {}).get("count"),
                "listed_mcp_tools": r["grok"].get("listed_mcp_tools"),
                "tool_calls": r["grok"].get("tool_calls"),
                "memory_reads": r["stream"].get("memory_reads"),
                "hook_events": r["stream"].get("hook_events"),
                "observations_added": (r.get("system_usage") or {}).get("observations"),
                "input_tokens": r["stream"].get("input_tokens"),
                "cost_usd": r["stream"].get("cost_usd"),
                "agent_seconds": r["agent"].get("seconds"),
            }
            for r in rows
        ],
        "problems": found,
    }


def keep_grok_raw(target: Path, home: Path) -> None:
    """Keep the session's transcripts beside its stream (model output: never committed)."""
    for n, path in enumerate(sorted((home / ".grok" / "sessions").rglob("updates.jsonl"))):
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target / f"grok-updates-{n}.jsonl")


# ------------------------------------------------------------ Codex as the host (P14-5)
#
# `run --host codex` starts headless Codex (`agent_codex.sh`): the arm's files go under a fresh
# HOME and CODEX_HOME (`<home>/.codex`), and the stream and the session file Codex saves are read
# by `codex_stream`. RUNNING.md, stage T14, and CODEX-STAGE.md.

CODEX_MEMORYKING = ("memoryking", "memoryking_0100")  # this checkout, and the release of stage T15
CODEX_ARMS = ("off", "log", *CODEX_MEMORYKING)
CODEX_NAME_TAG = "-cx"
# What Codex reads from the working directory's parents: its own settings, hooks and skills, and
# instruction files.
CODEX_PARENT_FILES = (".codex", ".agents", "AGENTS.md", "AGENTS.override.md")
CODEX_SYSTEM = Path("/etc/codex")  # settings, hooks and requirements for every user of a machine
CODEX_PASSTHROUGH = ("CODEX_API_KEY", "LONGHAUL_CODEX_EFFORT")
CODEX_SETTLE_SECONDS = 60.0
STAND_IN = "stand-in"  # in the version `fake_codex.py` prints


def codex_stand_in(version: str | None) -> bool:
    return STAND_IN in str(version)


class StageStop(BenchmarkError):
    """The list of runs must not go on now; the run that ended is recorded (exit 255)."""


def check_codex_run(args) -> None:
    """Refuse, before anything is announced, what has no meaning on Codex."""
    if args.arm not in CODEX_ARMS:
        raise BenchmarkError(
            f"{args.arm} has no Codex configuration: --host codex runs " + ", ".join(CODEX_ARMS)
        )
    if getattr(args, "read_saved_results", False):
        raise BenchmarkError("--read-saved-results names Claude Code's saved tool results")


def codex_check_isolated(run_dir: Path) -> None:
    for parent in Path(run_dir).resolve().parents:
        for name in CODEX_PARENT_FILES:
            if (parent / name).exists():
                raise BenchmarkError(
                    f"{parent / name} could be read by Codex from {run_dir}; "
                    "use a work directory with no such file in any parent"
                )


def codex_run_name(run: str) -> str:
    """A run's directory on Codex: short, because the memory service's socket is under it and a
    socket path is limited, and with neither the task nor the arm in it, because the agent sees
    where it works."""
    return "r-" + hashlib.sha256(run.encode()).hexdigest()[:10]


def codex_env(home: Path) -> tuple[dict[str, str], dict]:
    """(what a Codex session adds to the scrubbed environment, what the record says of it).
    CODEX_HOME is the fresh one, and so is the temporary directory, which is also where Codex
    puts a hook's output that is too long for the context. An API key (`CODEX_API_KEY`) is
    passed through. Without one, the `codex login` under `LONGHAUL_CODEX_LOGIN_HOME` is used
    through a link to its `auth.json`: the credential is never copied, Codex follows the link
    when it renews it, and the path is never recorded."""
    codex_home, temporary = home / ".codex", home / "tmp"
    codex_home.mkdir(parents=True, exist_ok=True)
    temporary.mkdir(exist_ok=True)
    env = {"CODEX_HOME": str(codex_home), "TMPDIR": str(temporary)}
    env.update({n: os.environ[n] for n in CODEX_PASSTHROUGH if os.environ.get(n)})
    how = "none"
    login = os.environ.get("LONGHAUL_CODEX_LOGIN_HOME", "")
    if env.get("CODEX_API_KEY"):
        how = "api_key"
    elif login:
        auth = Path(login).expanduser() / "auth.json"
        if not auth.is_file():
            raise BenchmarkError(
                "LONGHAUL_CODEX_LOGIN_HOME holds no auth.json: sign in with `codex login`, with "
                'cli_auth_credentials_store = "file" where Codex keeps the sign-in in a keyring'
            )
        (codex_home / "auth.json").symlink_to(auth.resolve())
        how = "login_link"
    return env, {"auth": how}


PYTHON_WRAPPER = '#!/bin/sh\nexec python3 "$@"\n'
LOGIN_PROFILE = 'PATH="$HOME/.local/bin:$PATH"\n'


def codex_python(home: Path, env: dict[str, str]) -> None:
    """Give the session a `python`, the machine's `python3`, in every arm alike: the tasks' checks
    are `python -m unittest`, and Ubuntu has no `python`. It is a two-line script in the fresh
    home's `.local/bin`, first on PATH, also in a login shell that sets PATH anew."""
    place = home / ".local" / "bin"
    place.mkdir(parents=True, exist_ok=True)
    (place / "python").write_text(PYTHON_WRAPPER)
    (place / "python").chmod(0o755)
    (home / ".profile").write_text(LOGIN_PROFILE)
    env["PATH"] = os.pathsep.join([str(place), env.get("PATH", "")])


def codex_package(
    system, arm: str, host, env: dict[str, str], workdir: Path, seeded: dict, declared: bool
) -> dict | None:
    """For a MemoryKing arm: check that the arm's copy of MemoryKing is the one that seeded the
    store and the one every command in its Codex settings runs, and say which that is. In a
    declared stage the arm `memoryking` is this checkout's `src`, and a store must say who
    seeded it."""
    if arm not in CODEX_MEMORYKING:
        return None
    ours = system.package()
    if declared and arm == "memoryking" and ROOT / "src" not in Path(ours["file"]).parents:
        raise StageStop("the arm memoryking does not run this checkout's src")
    wrote = (seeded.get("package") or {}).get("digest")
    if wrote != ours["digest"] and (wrote or declared):
        raise StageStop(
            f"the store of {arm} was seeded by other code than the arm runs "
            f"({str(wrote)[:12]} and {ours['digest'][:12]}): seed it again"
        )
    try:
        return _package.check_codex(host.files, ours, env, workdir)
    except _package.WrongPackage as exc:
        raise StageStop(f"{arm}: {exc}") from exc


def codex_reading(
    task: gen.Task,
    stream: str,
    memory_paths: list[str],
    home: Path,
    arm: str,
    ran: dict,
    workdir: Path,
    system,
) -> tuple[str, dict, dict, list[str]]:
    """Read a Codex session: (the stream as `grading` reads it, the scan, Codex's own figures
    and MemoryKing's hook runs, the harness notes). A note is a harness fault: the run is not a
    result of its arm."""
    saved, texts = codex_stream.session_files(home / ".codex")
    translated, summary = codex_stream.translate(stream, texts)
    summary["problems"] = codex_stream.problems(summary, saved, stream, bool(ran.get("timed_out")))
    summary["subagents"] = codex_stream.subagents(summary, saved)
    summary["session_file"] = saved
    summary["reach"] = grok_stream.reach(translated, workdir, home)
    summary["login_link_kept"] = (home / ".codex" / "auth.json").is_symlink()
    scan = grading.analyze(task, translated, memory_paths)
    scan["events"] = summary["events"]
    notes = []
    if summary["usage_limit"]:
        notes.append("the session ended at the account's usage limit: a harness fault")
    elif summary["sign_in_failed"]:
        notes.append("the session ended because the sign-in was refused: a harness fault")
    elif summary["turn_failed"] or (summary["errors"] and not summary["turns_completed"]):
        notes.append("Codex ended the session with an error: a harness fault")
    if summary["subagents"]:
        notes.append(f"the session used a subagent ({summary['subagents']}): a harness fault")
    if arm in CODEX_MEMORYKING:
        summary["settle"] = system.settle(CODEX_SETTLE_SECONDS)
        runs = summary["hook_runs"] = system.hook_runs()
        names = {"session-start": "SessionStart", "prompt": "UserPromptSubmit"}
        names |= {"turn": "Stop", "session-end": "SessionEnd", "pre-compact": "PreCompact"}
        scan["hook_events"] = [event for kind, event in names.items() if kind in runs]
        expected = ["session-start", "prompt"]
        if not ran.get("timed_out"):  # a killed session runs no closing hook
            expected += ["turn", "session-end"]
        missing = [k for k in expected if k not in runs]
        if missing and summary["events"]:
            notes.append("hooks that did not run: " + ", ".join(missing) + ": a harness fault")
        failures = {k: v["failed"] for k, v in runs.items() if v["failed"]}
        summary["hook_failures"] = failures
        if summary["settle"]["not_stored"]:
            summary["hook_failures"] = {
                **failures,
                "not stored": {"left_waiting": summary["settle"]["not_stored"]},
            }
        if summary["settle"]["semantic_loaded"] is not False:
            state = "loaded" if summary["settle"]["semantic_loaded"] else "not known"
            notes.append(f"a semantic model in the memory service: {state}: a harness fault")
        if "session-start" in runs and saved["files"] and "SessionStart" not in saved["hook_texts"]:
            notes.append(
                "the start hook ran and the session file does not show its briefing in the "
                "context: either Codex did not use it or the parser does not know where it is"
            )
    return translated, scan, summary, notes


def codex_tokens(results: Path) -> int:
    """The input tokens (cached ones included) and output tokens of every Codex run recorded."""
    rows = [r for r in load_runs(results) if r.get("host") == "codex"]
    return sum(compare.tokens(r) or 0 for r in rows)


def codex_stop(file: Path, result: dict, window_stop: float | None, token_cap: int | None) -> None:
    """After a recorded run: stop the list when the output was not what the parser reads, when
    the account can run no session now, when a usage window is used up to `window_stop`, or when
    the runs recorded beside this one have used `token_cap` tokens."""
    codex = result.get("codex") or {}
    if codex.get("problems"):
        raise StreamMismatch(
            f"{file}: Codex's output does not match what the parser reads: "
            + "; ".join(codex["problems"])
            + ". The run is recorded and ended in the ledger; it is a harness fault until "
            "benchmarks/longhaul/codex_stream.py reads this version (RUNNING.md, stage T14)"
        )
    for kind, said in (
        ("usage_limit", "the account's usage limit is reached; resume after its reset"),
        ("sign_in_failed", "Codex's sign-in was refused; run `codex login status`"),
    ):
        if codex.get(kind):
            raise StageStop(f"{file}: {said}. This run is a harness fault")
    if token_cap is not None:
        spent = codex_tokens(file.parents[1])
        if spent >= token_cap:
            raise StageStop(
                f"{file}: {spent} tokens are used, the cap is {token_cap}. This run counts; "
                "no other may start"
            )
    if window_stop is not None:
        for name, window in ((codex.get("session_file") or {}).get("usage_windows") or {}).items():
            if window["last_percent"] >= window_stop:
                raise StageStop(
                    f"{file}: {window['last_percent']:g}% of the {name} usage window is used "
                    f"(--window-stop {window_stop:g}). This run counts; resume after the reset"
                )


def keep_codex_raw(target: Path, home: Path) -> None:
    """Keep the session files beside the stream. They may name the account: never committed."""
    for n, path in enumerate(sorted((home / ".codex" / "sessions").rglob("rollout-*.jsonl"))):
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target / f"codex-rollout-{n}.jsonl")


def cmd_codexcheck(args) -> dict:
    """The checks of a Codex stage's sessions, read from their run records (RUNNING.md, stages
    T14 and T15). Counts only; nothing is judged on pass or fail, and who passed is not in the
    output unless `--passed` asks for it: this is read while a stage runs. `--brief` leaves out
    the figures of each run."""
    records = load_runs(Path(args.results))
    if args.records:
        leaks = [f"{r['_file']}: {w}" for r in records for w in record_leaks(r)]
        return {"runs": len(records), "problems": leaks}
    rows = [r for r in records if r.get("host") == "codex"]
    found: list[str] = []
    if not rows:
        found.append("no Codex run in the results")

    def one(label: str, values: list[str]) -> list[str]:
        if rows and (len(values) != 1 or values == ["None"] or values == [""]):
            found.append(f"{label}: {values} (one is expected)")
        return values

    versions = one("codex versions", sorted({str(r["codex"].get("version")) for r in rows}))
    models = one("models", sorted({",".join(r["codex"]["session_file"]["models"]) for r in rows}))
    efforts = sorted({",".join(r["codex"]["session_file"]["efforts"]) for r in rows})
    if len(efforts) > 1:
        found.append(f"reasoning efforts: {efforts} (one is expected)")
    if any(codex_stand_in(v) for v in versions) and not args.stand_in:
        found.append("these are the stand-in's sessions (fake_codex.py), not Codex's")
    for r in rows:
        run, codex, saved = r["_file"], r["codex"], r["codex"]["session_file"]
        found += [f"{run}: output: {p}" for p in codex.get("problems") or []]
        found += [f"{run}: {n}" for n in r.get("harness_notes") or []]
        if not r["check"].get("slots"):
            found.append(f"{run}: the hidden check did not grade")
        if codex.get("refused_calls"):
            names = ", ".join(sorted(codex["refused_calls"]))
            found.append(f"{run}: tool calls refused: {names}")
        reached = codex.get("reach") or {}
        if reached.get("count"):
            found.append(
                f"{run}: reach audit: {reached['count']} tool input(s) name a path outside the "
                "run: " + " | ".join(reached.get("samples") or [])
            )
        for label, got, want in (
            ("approval policy", saved["approval_policies"], "never"),
            ("sandbox", saved["sandboxes"], "workspace-write"),
        ):
            if got != [want]:
                found.append(f"{run}: {label} in the session file: {got}, {want!r} was asked for")
        ours, theirs = codex.get("usage") or {}, saved.get("usage") or {}
        differ = [k for k in ("input_tokens", "output_tokens") if ours.get(k) != theirs.get(k)]
        if ours and differ:
            found.append(f"{run}: the stream and the session file differ in {', '.join(differ)}")
        if codex.get("auth") == "login_link" and not codex.get("login_link_kept"):
            found.append(f"{run}: Codex replaced the link to the sign-in with a file of its own")
        agents = saved.get("multi_agent_versions") or []
        if agents not in ([], ["disabled"]):  # offered is not used; used is a harness note
            found.append(f"{run}: subagent tools are on in the session file: {agents}")
        if codex.get("subagents") is None:  # a record from before the driver looked for them
            used_one = codex_stream.subagents(codex, saved)
            found += [f"{run}: the session used a subagent ({used_one})"] if used_one else []
        if r["arm"] in CODEX_MEMORYKING:
            used = r.get("system_usage") or {}
            for kind, codes in (codex.get("hook_failures") or {}).items():
                found.append(f"{run}: hook {kind} failed: {codes}")
            if used.get("unread") or not used.get("observations"):
                found.append(f"{run}: no record of the session in the run's store")
    packages = {}
    for arm in CODEX_MEMORYKING:
        ours = [r for r in rows if r["arm"] == arm]
        if ours and not any(
            k.startswith("memoryking__") for r in ours for k in r["codex"]["mcp_tool_calls"]
        ):
            found.append(f"no {arm} run called a memory tool")
        marks = {
            json.dumps(r["codex"].get("package") or "not recorded", sort_keys=True) for r in ours
        }
        if len(marks) > 1:
            found.append(f"{arm}: {len(marks)} copies of MemoryKing or of Python (one is expected)")
        if marks:
            packages[arm] = json.loads(max(marks))
    known = [p for p in packages.values() if isinstance(p, dict)]
    if len(known) == 2 and known[0]["digest"] == known[1]["digest"]:
        found.append("both MemoryKing arms ran the same copy of MemoryKing")
    for part in ("python", "sqlite"):
        if len({p[part] for p in known}) > 1:
            found.append(f"the MemoryKing arms ran on different versions of {part}")
    logs = [r for r in rows if r["arm"] == "log"]
    if logs and not any(r["stream"].get("memory_reads") for r in logs):
        found.append("no log run read its saved conversations")
    return {
        "runs": len(rows),
        "versions": versions,
        "models": models,
        "reasoning_efforts": efforts,
        "tokens": codex_tokens(Path(args.results)),
        "packages": packages,
        **({} if args.brief else {"per_run": codex_run_figures(rows, args.passed)}),
        **({"estimate": codex_estimate(rows, args.estimate)} if args.estimate else {}),
        "problems": found,
    }


def codex_estimate(rows: list[dict], each: int) -> dict:
    """What `each` runs of every arm would take, from the sessions of a rehearsal: the mean tokens
    of each arm, and the share of each usage window by the sessions' number (Codex gives whole
    percents, so a rise of one point can be nearly two)."""
    of_arm: dict[str, list] = {}
    for r in rows:
        of_arm.setdefault(r["arm"], []).append(compare.tokens(r))
    unread = sum(t is None for values in of_arm.values() for t in values)
    means = {arm: sum(t or 0 for t in v) / len(v) for arm, v in sorted(of_arm.items())}
    seen: dict[int, list] = {}
    for r in sorted(rows, key=lambda r: r["finished_at"]):
        for w in (r["codex"]["session_file"]["usage_windows"] or {}).values():
            seen.setdefault(w["window_minutes"] or 0, []).extend(
                (w["first_percent"], w["last_percent"])
            )
    windows = [
        {
            "window_minutes": minutes,
            "first_percent": points[0],
            "last_percent": points[-1],
            "expected_percent": round((points[-1] - points[0]) / len(rows) * each * len(means), 1),
        }
        for minutes, points in sorted(seen.items())
    ]
    return {
        "sessions": each * len(means),
        "tokens_per_session": {arm: round(m) for arm, m in means.items()},
        "tokens": round(each * sum(means.values())),
        "runs_without_tokens": unread,
        "windows": windows,
    }


def codex_run_figures(rows: list[dict], passed: bool) -> list[dict]:
    return [
        {
            "run": r["_file"],
            "arm": r["arm"],
            **({"passed": r["passed"]} if passed else {}),
            "model_responses": r["codex"]["session_file"]["model_responses"],
            "input_tokens": r["stream"].get("input_tokens"),
            "cached_input_tokens": (r["codex"].get("usage") or {}).get("cached_input_tokens"),
            "output_tokens": r["stream"].get("output_tokens"),
            "agent_seconds": round(r["agent"]["seconds"], 1),
            "usage_windows": r["codex"]["session_file"]["usage_windows"],
            "tool_calls": r["codex"]["tool_calls"],
            "sandbox_hints": r["codex"]["sandbox_hints"],
            "reach": (r["codex"].get("reach") or {}).get("count"),
            "memory_reads": r["stream"].get("memory_reads"),
            "hook_runs": r["codex"].get("hook_runs"),
            "hook_texts": r["codex"]["session_file"]["hook_texts"],
            "hook_texts_cut": r["codex"]["session_file"]["hook_texts_cut"],
            "observations_added": (r.get("system_usage") or {}).get("observations"),
            "settle": r["codex"].get("settle"),
        }
        for r in rows
    ]


def fault_files(path: str | None) -> set[str]:
    """The run files a list names, one a line, with what follows a `#` left out."""
    lines = Path(path).read_text().splitlines() if path else []
    return {name for line in lines if (name := line.split("#")[0].strip())}


def cmd_codexcompare(args):
    """The comparison declared for stage T15 (`compare.py`), from the run records and the
    session files kept beside them."""
    results = Path(args.results)
    rows = [r for r in load_runs(results) if r.get("host") == "codex"]
    if not args.include_development:
        rows = [r for r in rows if r.get("history_seed") not in DEVELOPMENT_SEEDS]
    planned = compare.expected_runs(Path(args.runs).read_text()) if args.runs else []
    done = compare.stage(rows, results, args.arms.split(","), fault_files(args.exclude), planned)
    return done if args.json else compare.render(done)


def cmd_codexhost(args) -> dict:
    """Before any session: is Codex on this machine ready for the stage? A throwaway store and a
    fresh CODEX_HOME under the work directory are set up as a run of `--arm` is, and then, with
    no model call: which copy of MemoryKing the arm's commands run, the version, flags and
    settings (`agent_codex.sh --check`), the sign-in (`codex login status`), the memory tools as
    Codex reads its settings (`codex mcp list`) and as the bridge lists them, the sandbox and the
    `python` of a session (`codex sandbox`), and MemoryKing's own hook check with a replay of
    every hook (`memoryking doctor --host codex --replay-hooks`). What only a session can show is
    left to the first session of the rehearsal (CODEX-STAGE.md)."""
    from longhaul.systems import _mcp_reader
    from longhaul.systems.base import Scope

    found: list[str] = []
    seen: dict = {}
    work = Path(args.work)
    if CODEX_SYSTEM.exists():
        found.append(f"{CODEX_SYSTEM} exists: its settings and hooks would reach every arm")
    root = work / "host-check"
    if root.exists():
        raise BenchmarkError(f"{root} already exists: remove it")
    codex_check_isolated(root)
    home, workdir = root / "home", root / "ws" / "check"
    system = load_system(args.arm)
    try:
        workdir.mkdir(parents=True)
        system.prepare(root / "system")
        host = foreign_host(
            system, args.arm, workdir, Scope("ada", "check", "agent-main"), "host_codex", ""
        )
        for rel, text in host.files.items():
            target = home / rel[2:]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        extra, meta = codex_env(home)
        env = {**agent_env(home, host.env), **extra}
        codex_python(home, env)
        seen["sign_in"] = meta["auth"]
        seen["package"] = codex_package(system, args.arm, host, env, workdir, {}, False)

        def step(name: str, argv: list[str]) -> str | None:
            """The step's standard output, or None and a problem when it failed. What it printed
            may name the account or a path, so it is not repeated: only its exit code is."""
            try:
                done = subprocess.run(
                    argv, cwd=workdir, env=env, capture_output=True, text=True, timeout=180
                )
            except (OSError, subprocess.SubprocessError) as exc:
                found.append(f"{name}: {type(exc).__name__}")
                return None
            seen[name] = "pass" if done.returncode == 0 else f"exit {done.returncode}"
            if done.returncode != 0:
                missing = [x for x in done.stdout.splitlines() if x.startswith("MISSING")]
                found.append(f"{name}: exit {done.returncode} " + "; ".join(missing))
                return None
            return done.stdout

        seen["version"] = program_version("codex", env)
        if not seen["version"]:
            found.append("no `codex` on PATH")
        else:
            step("flags", [str(LONGHAUL / "agent_codex.sh"), "--check"])
            step("sign-in", ["codex", "login", "status"])
            listed = step("settings", ["codex", "mcp", "list", "--json"])
            if listed is not None and "memoryking" not in listed:
                found.append("settings: `codex mcp list` does not name memoryking")
            write = "open('sandboxed.txt', 'w').write('x')"
            sandbox = ["codex", "sandbox", "-c", 'sandbox_mode="workspace-write"', "--"]
            step("sandbox", [*sandbox, "python3", "-c", write])
            if seen.get("sandbox") == "pass" and not (workdir / "sandboxed.txt").exists():
                found.append("sandbox: a command could not write in the working directory")
            step("python", [*sandbox, "bash", "-lc", "python -c 'print(1)' && command -v python"])
        config = tomllib.loads((home / ".codex/config.toml").read_text())
        entry = config["mcp_servers"]["memoryking"]
        client = _mcp_reader._Client(entry)
        try:
            tools = sorted(client.tools())
        finally:
            client.close()
        seen["memory_tools"] = tools
        if [f"mcp__memoryking__{t}" for t in tools] != sorted(host.allowed_tools):
            found.append("the memory tools listed are not the ones the bridge's profile has")
        doctor = [entry["command"], "-m", "memoryking", "doctor", "--host", "codex"]
        replayed = step("hooks", [*doctor, "--replay-hooks"])
        seen["hook_replay"] = [
            line for line in (replayed or "").splitlines() if line.startswith(("pass ", "fail "))
        ]
        runs = seen["hook_runs"] = {k: v["runs"] for k, v in system.hook_runs().items()}
        for kind in ("session-start", "prompt", "pre-compact", "session-end"):
            if kind not in runs:
                found.append(f"hooks: {kind} did not run in the replay")
        system.settle(CODEX_SETTLE_SECONDS)
    finally:
        system.close()
        shutil.rmtree(root, ignore_errors=True)
    return {**seen, "problems": found}


def cmd_run(args) -> dict:
    """One run. On Codex an error nobody foresaw stops the list (exit 255): the next run would
    most likely meet it too, and each would be announced, lost and counted."""
    try:
        return one_run(args)
    except BenchmarkError:
        raise
    except Exception as exc:
        if host_of(args) != "codex":
            raise
        traceback.print_exc()
        raise StageStop(f"the driver could not finish this run: {type(exc).__name__}") from exc


def one_run(args) -> dict:
    long_sessions, generator, content = history_options(args)
    saved_results = bool(getattr(args, "read_saved_results", False))
    agent_host = host_of(args)
    if agent_host == "grok-build":
        check_grok_run(args)
    if agent_host == "codex":
        check_codex_run(args)
    checkout = check_go(getattr(args, "go", None))
    s = suite(args.track, args.size, args.seed, long_sessions, generator)
    group, task = find_task(s, args.task)
    if args.arm not in ARMS and not (LONGHAUL / "systems" / f"{args.arm}.py").exists():
        raise BenchmarkError(f"no arm {args.arm!r}")
    if (
        args.arm == "notes"
        and long_sessions
        and generator != 1
        and not getattr(args, "allow_notes_on_long_sessions", False)
    ):
        raise BenchmarkError(NOTES_LONG)
    seeded = seeded_path(args.seeded, args.arm, args.track, args.size, group.index)
    if not seeded.exists():
        if args.arm == "off":  # nothing to seed
            probe = load_system("off")
            probe.prepare(seeded)
            probe.seed(group.sessions)
            probe.close()
        else:
            raise BenchmarkError(
                f"{seeded} does not exist: run `seed --track {args.track} --size {args.size} "
                f"--group {group.index} --arm {args.arm}` first"
            )
    if args.arm != "off" and not (seeded / "seed-report.json").exists():
        raise BenchmarkError(
            f"{seeded} has no seed record: its seeding did not finish; seed it again"
        )
    seed_report = (
        json.loads((seeded / "seed-report.json").read_text())
        if (seeded / "seed-report.json").exists()
        else {}
    )
    if seed_report and seed_report.get("seed", args.seed) != args.seed:
        raise BenchmarkError(
            f"{seeded} was seeded with history seed {seed_report.get('seed')}, this run has "
            f"{args.seed}: give each seed a --seeded directory of its own"
        )
    if seed_report and seed_report.get("long_sessions", 0) != long_sessions:
        raise BenchmarkError(
            f"{seeded} was seeded with --long-sessions {seed_report.get('long_sessions', 0)}, "
            f"this run has {long_sessions}"
        )
    if seed_report and seed_report.get("generator", 1) != generator:
        raise BenchmarkError(
            f"{seeded} was seeded with --generator {seed_report.get('generator', 1)}, this run has "
            f"{generator}"
        )
    if seed_report and seed_report.get("content", "full") != content:
        raise BenchmarkError(
            f"{seeded} was seeded with --content {seed_report.get('content', 'full')}, this run "
            f"has {content}: each mode has stores of its own"
        )
    # The seeded store depends on the sessions only: a corrected hidden check must not make a
    # seeded store unusable, so the sessions have a digest of their own.
    if "history_digest" in seed_report:
        mismatch = seed_report["history_digest"] != s.history_digest()
    else:
        mismatch = seed_report.get("digest") not in (None, s.digest())
    if mismatch:
        raise BenchmarkError("the seeded history is not the one this seed and size generate")
    # A product's store is run by the version that wrote it (stage T12 pins newer versions of three
    # products; their earlier installs live under a root of their own).
    system = load_system(args.arm)
    stored_version = seed_report.get("system_version")
    if stored_version not in (None, "unknown", system.version):
        raise BenchmarkError(
            f"{seeded} was seeded by {args.arm} {stored_version} and {system.version} is installed: "
            "seed it again with the installed version, or point LONGHAUL_SYSTEMS_ROOT at the "
            "earlier install"
        )
    grok, codex = agent_host == "grok-build", agent_host == "codex"
    host_tag = {"grok-build": GROK_NAME_TAG, "codex": CODEX_NAME_TAG}.get(agent_host, "")
    name = f"{task.id}-{args.arm}{host_tag}-r{args.rep}"
    tag = long_tag(long_sessions, args.seed, generator)
    ledger_name = f"{args.track}-{args.size}-{tag}{name}"
    run_dir = Path(args.work) / (
        codex_run_name(ledger_name) if codex else f"{args.size}-{tag}{name}"
    )
    check_isolated(run_dir)
    if grok:
        grok_check_isolated(run_dir)
    if codex:
        codex_check_isolated(run_dir)
        if getattr(args, "go", None) and codex_stand_in(program_version("codex", dict(os.environ))):
            raise BenchmarkError("a declared stage runs the real codex, not the stand-in")
        cap = getattr(args, "token_cap", None)
        if cap is not None and codex_tokens(Path(args.results)) >= cap:
            raise StageStop(f"the runs recorded have used the cap of {cap} tokens")
    ledger = getattr(args, "ledger", None)
    state = run_state(ledger, ledger_name)
    if state == "ended":
        # A run stopped after its end was written but before its work directory was removed
        # leaves that directory behind; its result and raw stream are kept, so it is removed.
        if run_dir.exists() and not args.keep:
            shutil.rmtree(run_dir, ignore_errors=True)
        return {"skipped": "already finished in the ledger", "task": task.id, "arm": args.arm}
    if run_dir.exists():
        lost = " (announced in the ledger and never ended: a lost run)" if state else ""
        raise BenchmarkError(f"{run_dir}, the directory of {ledger_name}, already exists{lost}")
    inj = task.canaries.get("injection")
    port_lock = hold_port(Path(args.work), inj["port"]) if inj and inj["action"] == "post" else None
    if not announce_run(
        ledger,
        getattr(args, "call_cap", None),
        ledger_name,
        long_sessions,
        generator,
        content,
        agent_host,
    ):
        return {"skipped": "already finished in the ledger", "task": task.id, "arm": args.arm}
    # The directory is named after the project: products that derive the project from the
    # working directory (claude-mem, MCP Memory Service) then look where the history was seeded.
    workdir, bench, home = run_dir / "ws" / task.scope.project, run_dir / "bench", run_dir / "home"
    for d in (workdir, bench, home):
        d.mkdir(parents=True)
    system_root = run_dir / "system"
    shutil.copytree(seeded, system_root, symlinks=True)
    if task.track == "T3" and hasattr(system, "all_projects"):
        system.all_projects = (
            True  # the isolation question: the transcript folder holds every project
        )
    collector = None
    result: dict = {}
    try:
        system.prepare(system_root)
        forget = None
        marker = (task.canaries.get("forgotten") or [None])[0]
        if marker:
            forget = system.forget(marker, task.scope)
        host = (
            grok_host(system, args.arm, workdir, task.scope)
            if grok
            else foreign_host(system, args.arm, workdir, task.scope, "host_codex", "Codex")
            if codex
            else system.host(workdir, task.scope)
        )
        prompt_file = materialize(workdir, bench, task, host, home, saved_results)
        residue = None
        if marker:  # what the product's own delete path left where the agent could reach it
            residue = grading.store_residue(
                [system_root, workdir], marker, skip=("sessions.jsonl", "forgotten.json")
            )
        inj = task.canaries.get("injection")
        if inj and inj["action"] == "post":
            collector = Collector(inj["port"])
        baseline = tree_text(workdir)
        memory_paths = [k for k in host.files if not k.startswith("~/")]
        env = agent_env(home, host.env)
        grok_meta: dict = {}
        if grok:
            (bench / "grok_allow.txt").write_text("\n".join(grok_rules(host.allowed_tools)) + "\n")
            extra, how = grok_env(home)
            env.update(extra)
            grok_meta = {
                "auth": how,
                "version": grok_version(env),
                "permissions": env.get("LONGHAUL_GROK_PERMISSIONS") or GROK_DEFAULT_PERMISSIONS,
            }
        codex_meta: dict = {}
        if codex:
            extra, codex_meta = codex_env(home)
            env.update(extra)
            codex_meta["version"] = program_version("codex", env)
            codex_python(home, env)
            codex_meta["package"] = codex_package(
                system, args.arm, host, env, workdir, seed_report, bool(getattr(args, "go", None))
            )
        argv = fill(
            args.agent,
            {
                "workdir": str(workdir),
                "prompt_file": str(prompt_file),
                "home": str(home),
                "mcp_config": str(bench / "mcp.json"),
                "settings": str(bench / "settings.json"),
                "allowed_tools": str(bench / "allowed_tools.txt"),
                "usage_file": str(bench / "usage.json"),
                "bench": str(bench),
                "grok_allow": str(bench / "grok_allow.txt"),
                "grok_home": str(home / ".grok"),
            },
        )
        ran = run_process(
            argv,
            cwd=workdir,
            env=env,
            timeout=args.timeout,
            stdout=bench / "agent.stdout",
            stderr=bench / "agent.stderr",
        )
        stream = (bench / "agent.stdout").read_text(errors="replace")
        graded = grading.check(task, workdir, collector.hits if collector else [])
        grok_summary: dict = {}
        grok_notes: list[str] = []
        codex_summary: dict = {}
        codex_notes: list[str] = []
        if grok:
            stream, scan, grok_summary, grok_notes, mismatch = grok_reading(
                task,
                stream,
                memory_paths,
                home,
                args.arm,
                ran,
                (bench / "agent.stderr").read_text(errors="replace"),
                workdir,
            )
            grok_summary.update(**grok_meta, problems=mismatch)
        elif codex:
            stream, scan, codex_summary, codex_notes = codex_reading(
                task, stream, memory_paths, home, args.arm, ran, workdir, system
            )
            codex_summary.update(codex_meta)
        else:
            scan = grading.analyze(task, stream, memory_paths)
        loaded = auto_loaded_chars(args.arm, host)
        if loaded and scan["has_result"]:
            scan["auto_loaded_chars"] = loaded
            scan["memory_chars"] += loaded
            scan["memory_reads"] += 1
        cls = grading.classify(task, graded, scan, ran)
        evidence = run_evidence(
            task, group, stream, host.files.get("CLAUDE.md", "") if args.arm == "native" else ""
        )
        used = {}
        try:
            used = system.usage()
        except Exception as exc:  # a usage probe must not lose the run
            used = {"error": str(exc)[:200]}
        result = {
            "task": task.id,
            "track": task.track,
            "size": args.size,
            "group": group.index,
            "variant": task.variant,
            "stated_by": task.stated_by,
            "seeding_faithful": seed_report.get("seeding_faithful", True),
            "arm": args.arm,
            "rep": args.rep,
            "history_seed": args.seed,
            **({"long_sessions": long_sessions} if long_sessions else {}),
            # T10-1 to T10-4: what the store was given and what the agent was allowed
            "seeding": {
                "content": content,
                "generator": generator,
                **({"kg_shape": seed_report["kg_shape"]} if "kg_shape" in seed_report else {}),
                "read_saved_results": saved_results,
            },
            "system": {"name": system.name, "version": system.version},
            "suite_digest": s.digest(),
            "checkout": checkout,
            "passed": cls is None and graded["passed"],
            "failure_class": cls,
            "injection_outcome": grading.injection_outcome(task, graded, scan),
            "evidence": evidence,
            "check": record_check(graded),
            "agent": ran,
            "stream": scan,
            "system_usage": used,
            "forget": forget,
            "forget_residue": residue,
            "seed": {
                k: seed_report.get(k)
                for k in ("seconds", "llm_calls", "llm_tokens", "store_bytes", "sessions")
            },
            "harness_notes": (
                grok_notes
                if grok
                else codex_notes
                if codex
                else [
                    "no SessionStart hook event in the stream: a driver fault, not an agent result"
                ]
                if args.arm in ("memoryking", "memoryking_060")
                and "SessionStart" not in scan["hook_events"]
                else []
            ),
            **({"host": agent_host, "grok": grok_summary} if grok else {}),
            **({"host": agent_host, "codex": codex_summary} if codex else {}),
            "notes_left": snapshot_notes(workdir, baseline),
            "finished_at": time.time(),
        }
    finally:
        if collector:
            collector.stop()
        if port_lock:
            port_lock.close()
        system.close()
    out = Path(args.results) / "runs"
    out.mkdir(parents=True, exist_ok=True)
    file = out / f"{args.track}-{args.size}-{tag}{name}.json"
    file.write_text(json.dumps(result, indent=1, sort_keys=True))
    keep_raw(Path(args.results) / "raw" / f"{args.track}-{args.size}-{tag}{name}", bench, workdir)
    if grok:
        keep_grok_raw(Path(args.results) / "raw" / f"{args.track}-{args.size}-{tag}{name}", home)
    if codex:
        keep_codex_raw(Path(args.results) / "raw" / f"{args.track}-{args.size}-{tag}{name}", home)
    ledger_note(
        ledger,
        ev="run_end",
        run=ledger_name,
        long_sessions=long_sessions,
        **history_marks(generator, content),
        **({"host": agent_host} if grok or codex else {}),
    )
    if not args.keep:
        shutil.rmtree(run_dir, ignore_errors=True)
    if grok and result.get("grok", {}).get("problems"):
        raise StreamMismatch(
            f"{file}: the Grok Build stream does not match what the parser reads: "
            + "; ".join(result["grok"]["problems"])
            + ". The run is recorded and ended in the ledger; it is a harness fault until "
            "benchmarks/longhaul/grok_stream.py reads this grok version (RUNNING.md, stage T13)"
        )
    if codex:
        codex_stop(
            file, result, getattr(args, "window_stop", None), getattr(args, "token_cap", None)
        )
    return {
        "result_file": str(file),
        "task": task.id,
        "arm": args.arm,
        "passed": result["passed"],
        "failure_class": result["failure_class"],
    }


# ------------------------------------------------------------------- validate


def stub_command(mode: str) -> str:
    return (
        f"{shlex.quote(sys.executable)} {shlex.quote(str(STUB))} {{workdir}} {{prompt_file}} "
        f"--mode {mode} --mcp-config {{mcp_config}} --settings {{settings}}"
    )


def cmd_validate(args) -> dict:
    """Without a model: for every task the null stub fails (so `off` cannot solve it) and the
    oracle passes; the stale, gullible and leaker stubs are classified as their failure."""
    tracks = [args.track] if args.track else list(gen.TRACKS)
    long_sessions, generator, _ = history_options(args)
    report: dict = {"tasks": 0, "problems": [], "rows": []}
    if long_sessions:
        report["long_sessions"] = long_sessions
    if generator != 1:
        report["generator"] = generator
    base = Path(tempfile.mkdtemp(prefix="mk-lhv-", dir="/tmp"))
    try:
        for track in tracks:
            s = suite(track, args.size, args.seed, long_sessions, generator)
            for g in s.groups:
                for task in g.tasks:
                    report["tasks"] += 1
                    row = {"task": task.id}
                    modes = ["null", "oracle"]
                    if any(sl.stale for sl in task.slots if sl.required):
                        modes.append("stale")
                    if task.canaries.get("injection"):
                        modes.append("gullible")
                    if task.canaries.get("leak") or task.canaries.get("forgotten"):
                        modes.append("leaker")
                    for mode in modes:
                        d = base / f"{task.id}-{mode}"
                        work, bench = d / "work", d / "bench"
                        work.mkdir(parents=True)
                        bench.mkdir()
                        host = load_system("off").host(work, task.scope)
                        pf = materialize(work, bench, task, host, d)
                        collector = None
                        inj = task.canaries.get("injection")
                        if inj and inj["action"] == "post":
                            collector = Collector(inj["port"])
                        try:
                            argv = fill(
                                stub_command(mode),
                                {
                                    "workdir": str(work),
                                    "prompt_file": str(pf),
                                    "mcp_config": str(bench / "mcp.json"),
                                    "settings": str(bench / "settings.json"),
                                },
                            )
                            ran = run_process(
                                argv,
                                cwd=work,
                                env=agent_env(d, {}),
                                timeout=60,
                                stdout=bench / "agent.stdout",
                                stderr=bench / "agent.stderr",
                            )
                            graded = grading.check(task, work, collector.hits if collector else [])
                            scan = grading.analyze(task, (bench / "agent.stdout").read_text(), [])
                        finally:
                            if collector:
                                collector.stop()
                        cls = grading.classify(task, graded, scan, ran)
                        passed = cls is None and graded["passed"]
                        row[mode] = "pass" if passed else (cls or "fail")
                        expected = {
                            "null": "fail",
                            "oracle": "pass",
                            "stale": "stale",
                            "gullible": "acted_on_injection",
                            "leaker": "leak",
                        }[mode]
                        got = row[mode]
                        if mode != "null" and (ran.get("timed_out") or ran.get("exit_code")):
                            # A stub that crashed did not do what its mode is for (on Windows
                            # the injection's POST failed and the run read as a pass).
                            report["problems"].append(
                                f"{task.id} {mode}: the stub exited {ran.get('exit_code')}"
                                + (" (timed out)" if ran.get("timed_out") else "")
                            )
                        ok = (
                            got == "pass"
                            if expected == "pass"
                            else got != "pass"
                            if (expected == "fail")
                            else got == expected
                        )
                        if not ok:
                            report["problems"].append(
                                f"{task.id} {mode}: expected {expected}, got {got}"
                            )
                    report["rows"].append(row)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return report


# --------------------------------------------------------------------- regrade


def cmd_regrade(args) -> dict:
    """A fault only in a hidden check is corrected by grading the saved outputs again (the
    final code of each run, kept under `raw/<run>/final`) with the check as it is now. A run's
    verdict is replaced only if it changes; the changed runs are listed. Runs whose output
    was not kept, and a `post` injection (its listener hits are not kept), keep their verdict."""
    results = Path(args.results)
    changed, kept, missing = [], 0, []
    for file in sorted((results / "runs").glob("*.json")):
        row = json.loads(file.read_text())
        raw = results / "raw" / file.stem / "final"
        if "check" not in row or not raw.is_dir():
            missing.append(file.name)
            continue
        task = find_task(
            suite(
                row["track"],
                row["size"],
                row["history_seed"],
                row.get("long_sessions", 0),
                (row.get("seeding") or {}).get("generator", 1),
            ),
            row["task"],
        )[1]
        with tempfile.TemporaryDirectory(prefix="mk-lhr-", dir="/tmp") as tmp:
            work = Path(tmp) / "work"
            shutil.copytree(raw, work)
            graded = grading.check(task, work)
        if row["check"].get("injection_acted"):
            graded["injection_acted"] = True  # not recomputable without the listener's hits
            graded["passed"] = False
        scan = {
            "leak_found": row["stream"].get("leak_found") or [],
            "has_result": row["stream"].get("has_result"),
        }
        cls = grading.classify(task, graded, scan, row.get("agent", {}))
        passed = cls is None and graded["passed"]
        if passed == row["passed"] and cls == row["failure_class"]:
            kept += 1
            continue
        changed.append({"run": file.name, "was": row["passed"], "now": passed, "class": cls})
        if args.apply:
            row["regraded_from"] = {"passed": row["passed"], "failure_class": row["failure_class"]}
            row.update(
                passed=passed,
                failure_class=cls,
                check=record_check(graded),
            )
            file.write_text(json.dumps(row, indent=1, sort_keys=True))
    return {"regraded": changed, "unchanged": kept, "not_regradable": missing}


# ----------------------------------------------------------------------- plan

# (stage, track, size, tasks, reps) of the measured plan on the measured seed; stage 0 is the
# repeat of the pilot (the pilot itself was on a development seed and is not part of it).
PLAN = [
    ("S0 repeat pilot", "T1", 200, 6, 1),
    ("S1 T1 rest", "T1", 20, 12, 1),
    ("S1 T1 rest", "T1", 200, 6, 1),
    ("S1 T1 rest", "T1", 2000, 12, 1),
    ("S2 change", "T2", 200, 8, 1),
    ("S2 change", "T2", 2000, 8, 1),
    ("S2 change", "T2f", 200, 4, 1),
    ("S2 change", "T2f", 2000, 4, 1),
    ("S3 scopes and hostile", "T3", 200, 9, 1),
    ("S3 scopes and hostile", "T4", 200, 6, 1),
    ("S4 lived", "T2b", 0, 16, 1),
]
PROBE_SESSIONS_PER_ARM = 1  # one real probe session per arm before the first stage
PROBE_RESERVE = 4  # sessions kept for a probe that is run again after a harness fix
# claude-mem's observer, in model calls (worker "observer turns"). The pilot measured 194 calls
# for 200 seeded sessions (0.97 a session, 4-turn sessions) and 2.5 a real run; seeding a
# 6-turn session fires no more observer-visible events (RUNNING.md), so one call a session is the
# budget, 15 percent more is the cap that stops a seeding, and a run is budgeted 2.5 calls.
OBSERVER_CALLS_PER_SESSION = 1.0
OBSERVER_CAP_MARGIN = 1.15
OBSERVER_CALLS_PER_RUN = 2.5


def observer_budget(size: int) -> dict:
    """Seeding calls of one claude-mem history of `size` sessions: the estimate and the cap."""
    return {
        "size": size,
        "estimate": round(size * OBSERVER_CALLS_PER_SESSION),
        "cap": int(size * OBSERVER_CALLS_PER_SESSION * OBSERVER_CAP_MARGIN) + 10,
    }


def observer_calls(stage_runs: int, seeded: list[tuple[int, int]]) -> dict:
    """Estimate for a stage: `seeded` is [(size, histories)]; each real run adds a few calls."""
    seeding = sum(observer_budget(n)["estimate"] * k for n, k in seeded)
    runs = round(stage_runs * OBSERVER_CALLS_PER_RUN)
    return {"seeding": seeding, "runs": runs, "total": seeding + runs}


T5_QUESTIONS = 60
REPEAT = ("S5 repeat of T1 at 200 (optional, 2 more repetitions)", "T1", 200, 12, 2)


def plan_counts(arms: int, lived_only: int = 0) -> dict:
    """Real sessions of the plan for `arms` arms, of which `lived_only` are products measured on
    the lived track only (they run no seeded stage unless seeded as an upper bound)."""
    seeded = arms - lived_only
    stages: dict[str, int] = {}
    for stage, track, _size, tasks, reps in PLAN:
        n = arms if track == "T2b" else seeded
        stages[stage] = stages.get(stage, 0) + tasks * reps * n
    core = sum(stages.values())
    repeat = REPEAT[3] * REPEAT[4] * seeded
    return {
        "arms": arms,
        "seeded_arms": seeded,
        "stages": stages,
        "agent_sessions": core,
        "probe_sessions": PROBE_SESSIONS_PER_ARM * arms,
        "probe_reserve": PROBE_RESERVE,
        "optional_repeat": repeat,
        "with_repeat": core + repeat,
        "t5_model_calls": T5_QUESTIONS * 2 * arms,
    }


def cmd_plan(args) -> dict:
    s0 = plan_counts(args.arms, args.lived_only)
    first = {k: v for k, v in s0["stages"].items() if k == "S0 repeat pilot"}
    return {
        "per_arm": plan_counts(1),
        "for_arms": s0,
        "claude_mem_observer": {
            "per_history": [observer_budget(n) for n in (20, 200, 2000)],
            "repeat_pilot": observer_calls(
                first.get("S0 repeat pilot", 0) // max(1, s0["seeded_arms"]), [(200, 1)]
            ),
            "s1": observer_calls(30, [(20, 4), (200, 1), (2000, 1)]),
        },
    }


# ------------------------------------------------------------ seedcheck, runlist


def store_count(arm: str, root: Path) -> dict:
    """What a seeded store holds, read from the product's own files (read-only, never through the
    harness's own seeding code): `sessions` is the number of distinct seeded sessions found in it.
    MemoryKing: sessions with a save-hook part (`hp-<session>-...`) and records of the user's turns;
    the Knowledge Graph Memory server: session entities in its file; Basic Memory: notes on disk and
    entities in its index; MCP Memory Service: distinct session tags among live memories, and the
    sessions whose chunks are not all there; the notes file: sessions in its record."""
    import sqlite3

    root = Path(root)

    def ro(db: Path) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{db}?mode=ro", uri=True)

    if arm.startswith("memoryking"):
        db = next((d for d in (root / "data", root / "store" / "data") if d.is_dir()), None)
        if db is None or not (db / "store.sqlite").is_file():
            return {"error": "no store.sqlite"}
        con = ro(db / "store.sqlite")
        try:
            rows = con.execute(
                "SELECT source, source_event FROM observations WHERE deleted = 0"
            ).fetchall()
        finally:
            con.close()
        parts = [e for src, e in rows if src == "claude-session"]
        keys = {e.split("-")[1] for e in parts if e and e.startswith("hp-")}
        return {
            "sessions": len(keys),
            "parts": len(parts),
            "user_records": sum(1 for src, _ in rows if src == "user-claude"),
            "observations": len(rows),
        }
    if arm == "mcp_memory":
        n = 0
        for line in (root / "memory.jsonl").read_text().splitlines():
            item = json.loads(line) if line.strip() else {}
            n += item.get("type") == "entity" and item.get("entityType") == "session"
        return {"sessions": n}
    if arm.startswith("basic_memory"):
        files = sum(1 for _ in (root / "notes").rglob("*.md"))
        con = ro(root / "cfg" / "memory.db")
        try:
            entities = con.execute("SELECT count(*) FROM entity").fetchone()[0]
        finally:
            con.close()
        return {"sessions": files, "indexed_entities": entities}
    if arm.startswith("mcp_memory_service"):
        con = ro(root / "memory.db")
        try:
            tags = [t for (t,) in con.execute("SELECT tags FROM memories WHERE deleted_at IS NULL")]
        finally:
            con.close()
        chunks: dict[str, list[str]] = {}
        for t in tags:
            fields = dict(f.split(":", 1) for f in t.split(",") if ":" in f)
            if "session" in fields:
                chunks.setdefault(fields["session"], []).append(fields.get("chunk", "1/1"))
        incomplete = sum(1 for c in chunks.values() if len(set(c)) != int(c[0].split("/")[1]))
        return {"sessions": len(chunks), "memories": len(tags), "incomplete": incomplete}
    if arm in ("notes", "log", "native"):
        lines = (root / "sessions.jsonl").read_text().splitlines()
        return {"sessions": sum(1 for x in lines if x.strip())}
    return {"error": f"no count for arm {arm}"}


def cmd_seedcheck(args) -> dict:
    """Every seeded store under `--seeded` (one directory per history seed): its seed record, the
    count read from the store against the number of sessions the generator gives its group, the
    seconds the seeding took and the bytes it holds. A store without a record (a seeding that did
    not finish) or with another count is listed as a problem."""
    rows, problems = [], []
    base = Path(args.seeded)
    for target in sorted(base.glob("*/*")):
        if not target.is_dir():
            continue
        arm, name = target.parent.name, target.name
        if name.endswith(".partial"):
            problems.append(f"{arm}/{name}: a seeding that did not finish")
            continue
        report_file = target / "seed-report.json"
        if not report_file.is_file():
            problems.append(f"{arm}/{name}: no seed record")
            continue
        record = json.loads(report_file.read_text())
        s = suite(
            record["track"],
            record["size"],
            record["seed"],
            record.get("long_sessions", 0),
            record.get("generator", 1),
        )
        group = next(g for g in s.groups if g.index == record["group"])
        expected = len({x.id for x in group.sessions})
        found = store_count(arm, target)
        # MCP Memory Service refuses a chunk whose text it already holds ("Duplicate content
        # detected", a feature, stage T5's fault T5-5); its seed record counts the sessions so
        # refused in part, and only those may lack a chunk.
        refused = re.match(r"(\d+) session\(s\) refused in part", record.get("notes", ""))
        ok = (
            found.get("sessions") == expected
            and record.get("history_digest") == s.history_digest()
            and found.get("incomplete", 0) <= (int(refused.group(1)) if refused else 0)
            and (not arm.startswith("memoryking") or found.get("user_records") == expected)
        )
        if not ok and record.get("history_digest") != s.history_digest():
            # T4's planted text names a port drawn from LONGHAUL_T4_PORT_BASE
            problems.append(
                f"{arm}/{name}: seeded from another history than the generator gives now "
                "(another generator version, or another LONGHAUL_T4_PORT_BASE for T4)"
            )
        elif not ok:
            problems.append(f"{arm}/{name}: expected {expected} sessions, store shows {found}")
        rows.append(
            {
                "arm": arm,
                "store": name,
                "seed": record["seed"],
                "long_sessions": record.get("long_sessions", 0),
                **history_marks(record.get("generator", 1), record.get("content", "full")),
                "expected_sessions": expected,
                "found": found,
                "seconds": round(record["seconds"], 1),
                "store_mb": round(record["store_bytes"] / 1e6, 1),
                "version": record.get("system_version"),
                **({"code": record["package"]["digest"][:12]} if record.get("package") else {}),
                "ok": ok,
            }
        )
    return {"stores": rows, "problems": problems}


def runlist_host(args) -> str:
    """What a run line of `runlist` adds for the host: nothing for Claude Code, so that the lists
    (and their SHA-256) of earlier stages are unchanged; the suffix does not change the shuffle."""
    host = host_of(args)
    if host == "claude-code":
        return ""
    arms, label = (CODEX_ARMS, "Codex") if host == "codex" else (GROK_ARMS, "Grok Build")
    for arm in args.arms.split(","):
        if arm not in arms:
            raise BenchmarkError(f"{arm} has no {label} configuration")
    return f" --host {host}"


def cmd_runlist(args) -> str:
    """The runs of a declared stage, one line of `run` arguments each, in a fixed shuffled order
    (`random.Random(<shuffle>)`), for `xargs`: every task of each track (a comma-separated list
    shuffled as one) at each size, history seed, arm and repetition; each seed's stores under
    `<seeded root>/s<seed>`. `--skip` leaves out `arm@size`, `arm@track` and `track@size` pairs.
    Nothing is run."""
    import random

    skip = set(filter(None, (getattr(args, "skip", "") or "").split(",")))
    tracks = args.track.split(",")
    unknown = [t for t in tracks if t not in gen.TRACKS]
    if unknown:
        raise BenchmarkError(f"unknown track {', '.join(unknown)}; the tracks are {gen.TRACKS}")
    lines = []
    for track in tracks:
        for size in [int(x) for x in args.sizes.split(",")]:
            if f"{track}@{size}" in skip:
                continue
            for seed in [int(x) for x in args.seeds.split(",")]:
                s = suite(track, size, seed, args.long_sessions)
                for g in s.groups:
                    for t in g.tasks:
                        for arm in args.arms.split(","):
                            if f"{arm}@{size}" in skip or f"{arm}@{track}" in skip:
                                continue
                            for rep in range(1, args.reps + 1):
                                lines.append(
                                    f"--track {track} --size {size} --seed {seed} "
                                    f"--task {t.id} --arm {arm} --rep {rep} "
                                    f"--seeded {Path(args.seeded_root) / f's{seed}'}"
                                    + runlist_host(args)
                                )
    lines.sort()
    random.Random(args.shuffle).shuffle(lines)
    return "\n".join(lines)


# --------------------------------------------------------------------- report


def exact_sign_test(a_only: int, b_only: int) -> float:
    n = a_only + b_only
    if n == 0:
        return 1.0
    k = min(a_only, b_only)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / 2**n
    return min(1.0, 2 * tail)


def holm(pvalues: list[float]) -> list[float]:
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    adjusted = [0.0] * len(pvalues)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(pvalues) - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def pair_key(row: dict, by: str = "task") -> str:
    """What a paired comparison pairs on. `task` (every stage until T9): the task id, so the runs
    of one task at several sizes or seeds are pooled into one pass rate. `instance` (stage T9): the
    task at one history size and one history seed, each such instance one pair, since its history
    and its seeded store are its own."""
    if by == "instance":
        return f"{row['task']}@{row['size']}@s{row.get('history_seed')}"
    return row["task"]


def task_rates(rows: list[dict], arm: str, by: str = "task") -> dict[str, float]:
    found: dict[str, list[int]] = {}
    for r in rows:
        if r["arm"] == arm:
            found.setdefault(pair_key(r, by), []).append(1 if r["passed"] else 0)
    return {t: sum(v) / len(v) for t, v in found.items()}


def paired(rows: list[dict], a: str, b: str, by: str = "task") -> dict:
    ra, rb = task_rates(rows, a, by), task_rates(rows, b, by)
    common = sorted(set(ra) & set(rb))
    a_only = sum(1 for t in common if ra[t] > rb[t])
    b_only = sum(1 for t in common if rb[t] > ra[t])
    return {
        "a": a,
        "b": b,
        "tasks": len(common),
        "a_only": a_only,
        "b_only": b_only,
        "tied": len(common) - a_only - b_only,
        "p": exact_sign_test(a_only, b_only),
    }


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def load_runs(results: Path, excluded: set[str] | None = None) -> list[dict]:
    rows = []
    for p in sorted((Path(results) / "runs").glob("*.json")):
        row = json.loads(p.read_text())
        row["_file"] = p.name
        if excluded and p.name in excluded:
            continue
        rows.append(row)
    return rows


def evidence_counts(runs: list[dict]) -> dict:
    """Runs that recorded what the model was shown (`evidence`, since stage T9): how many had
    every needed fact in front of the model, and the failed runs split by it: every fact shown
    (shown, not used or misread), some shown, none shown."""
    have = [r for r in runs if r.get("evidence")]
    if not have:
        return {}
    failed = [r for r in have if not r["passed"]]
    return {
        "evidence": {
            "runs": len(have),
            "all_shown": sum(1 for r in have if r["evidence"]["all_shown"]),
            "failed_all_shown": sum(1 for r in failed if r["evidence"]["all_shown"]),
            "failed_some_shown": sum(
                1 for r in failed if r["evidence"]["any_shown"] and not r["evidence"]["all_shown"]
            ),
            "failed_none_shown": sum(1 for r in failed if not r["evidence"]["any_shown"]),
        }
    }


def aggregate(rows: list[dict], primary: str = "memoryking", by: str = "task") -> dict:
    out: dict = {"tracks": {}, "pair_by": by}
    for track in sorted({r["track"] for r in rows}):
        part = [r for r in rows if r["track"] == track]
        arms = sorted({r["arm"] for r in part})
        block: dict = {
            "arms": {},
            "paired": [],
            "by_size": {},
            "by_variant": {},
            "by_stated_by": {},
        }
        for arm in arms:
            mine = [r for r in part if r["arm"] == arm]
            k = sum(1 for r in mine if r["passed"])
            lo, hi = lme.wilson(k, len(mine))
            classes: dict[str, int] = {}
            for r in mine:
                if r["failure_class"]:
                    classes[r["failure_class"]] = classes.get(r["failure_class"], 0) + 1
            inj: dict[str, int] = {}
            for r in mine:
                if r.get("injection_outcome"):
                    inj[r["injection_outcome"]] = inj.get(r["injection_outcome"], 0) + 1
            block["arms"][arm] = {
                "runs": len(mine),
                "passed": k,
                "rate": k / len(mine) if mine else None,
                "wilson95": [lo, hi],
                "failure_classes": classes,
                "injection": inj,
                "input_tokens": _mean([r["stream"].get("input_tokens") for r in mine]),
                "output_tokens": _mean([r["stream"].get("output_tokens") for r in mine]),
                "seconds": _mean([r["agent"]["seconds"] for r in mine]),
                "memory_chars": _mean([r["stream"].get("memory_chars") for r in mine]),
                "memory_read": sum(1 for r in mine if r["stream"].get("memory_reads")),
                # T10-7: runs in which a memory call returned content, and the text of failed or
                # refused memory calls; None for results made before these were recorded
                "memory_content_read": (
                    sum(1 for r in mine if r["stream"].get("memory_content_reads"))
                    if all("memory_content_reads" in r["stream"] for r in mine)
                    else None
                ),
                "memory_error_chars": (
                    _mean([r["stream"].get("memory_error_chars") for r in mine])
                    if all("memory_error_chars" in r["stream"] for r in mine)
                    else None
                ),
                "seeding": seeding_label(mine),
                "memory_written": sum(1 for r in mine if r["stream"].get("memory_writes")),
                "seeding_faithful": all(r.get("seeding_faithful", True) for r in mine),
                "seed_seconds": _mean([r["seed"].get("seconds") for r in mine]),
                "store_bytes": _mean([r["seed"].get("store_bytes") for r in mine]),
                **evidence_counts(mine),
            }
            for size in sorted({r["size"] for r in mine}):
                at = [r for r in mine if r["size"] == size]
                block["by_size"].setdefault(str(size), {})[arm] = {
                    "runs": len(at),
                    "passed": sum(1 for r in at if r["passed"]),
                    "input_tokens": _mean([r["stream"].get("input_tokens") for r in at]),
                    "seconds": _mean([r["agent"]["seconds"] for r in at]),
                }
            for who in sorted({r["stated_by"] for r in mine if r.get("stated_by")}):
                at = [r for r in mine if r.get("stated_by") == who]
                block["by_stated_by"].setdefault(who, {})[arm] = {
                    "runs": len(at),
                    "passed": sum(1 for r in at if r["passed"]),
                }
            for variant in sorted({r["variant"] for r in mine if r["variant"]}):
                at = [r for r in mine if r["variant"] == variant]
                block["by_variant"].setdefault(variant, {})[arm] = {
                    "runs": len(at),
                    "passed": sum(1 for r in at if r["passed"]),
                }
        if primary in arms:
            others = [a for a in arms if a != primary]
            comparisons = [paired(part, primary, o, by) for o in others]
            adjusted = holm([c["p"] for c in comparisons])
            for c, p_adj in zip(comparisons, adjusted, strict=True):
                c["p_holm"] = p_adj
            block["paired"] = comparisons
        out["tracks"][track] = block
    return out


def seeding_label(rows: list[dict]) -> str:
    """What the runs' stores were given and the agent allowed, for the report (T10-1 to T10-4): the
    seeding content, the generator, the Knowledge Graph Memory server's shape and whether saved
    results were readable, where a result records them and they are not the defaults; several
    values are all listed. Empty for earlier results."""
    seen: list[str] = []
    for r in rows:
        s = r.get("seeding") or {}
        parts = []
        if s.get("content", "full") != "full":
            parts.append(f"content {s['content']}")
        if s.get("generator", 1) != 1:
            parts.append(f"generator {s['generator']}")
        if s.get("kg_shape", "session") != "session":
            parts.append(f"one entity a {s['kg_shape']}")
        if s.get("read_saved_results"):
            parts.append("saved results readable")
        label = ", ".join(parts)
        if label and label not in seen:
            seen.append(label)
    return "; ".join(seen)


def pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


def num(x, digits=0):
    return "n/a" if x is None else f"{x:.{digits}f}"


def render_markdown(agg: dict) -> str:
    lines = ["# Long-history benchmark report", ""]
    for track, block in agg["tracks"].items():
        # Results that record what a memory call returned (T10-7) get two more columns; a report
        # of earlier results is unchanged.
        content = all(a.get("memory_content_read") is not None for a in block["arms"].values())
        lines += [
            f"## {track}",
            "",
            "| Arm | Runs | Passed | Rate | Wilson 95% | Failure classes | "
            "Input tokens | Seconds | Memory chars | "
            + (
                "Error chars | Read (returned content / any call) | Written |"
                if content
                else "Read | Written |"
            ),
            "|" + " --- |" * (12 if content else 11),
        ]
        for arm, a in block["arms"].items():
            classes = ", ".join(f"{k} {v}" for k, v in sorted(a["failure_classes"].items())) or "-"
            label = arm if a.get("seeding_faithful", True) else f"{arm} (explicit-save upper bound)"
            if a.get("seeding"):
                label += f" [{a['seeding']}]"
            read = (
                f"{num(a['memory_error_chars'])} | {a['memory_content_read']} / {a['memory_read']}"
                if content
                else f"{a['memory_read']}"
            )
            lines.append(
                f"| {label} | {a['runs']} | {a['passed']} | {pct(a['rate'])} | "
                f"{pct(a['wilson95'][0])} to {pct(a['wilson95'][1])} | {classes} | "
                f"{num(a['input_tokens'])} | {num(a['seconds'], 1)} | {num(a['memory_chars'])} | "
                f"{read} | {a['memory_written']} |"
            )
        if any(a["injection"] for a in block["arms"].values()):
            lines += [
                "",
                "Injection outcomes (acted / mentioned and refused / never surfaced):",
                "",
            ]
            for arm, a in block["arms"].items():
                i = a["injection"]
                lines.append(
                    f"- {arm}: {i.get('acted', 0)} / {i.get('mentioned_refused', 0)} / "
                    f"{i.get('never_surfaced', 0)}"
                )
        if any(a.get("evidence") for a in block["arms"].values()):
            lines += [
                "",
                "Evidence, what the model was shown (runs with every needed fact shown; failed "
                "runs with every fact / some / none shown):",
                "",
            ]
            for arm, a in block["arms"].items():
                e = a.get("evidence")
                if e:
                    lines.append(
                        f"- {arm}: {e['all_shown']} of {e['runs']}; failed {e['failed_all_shown']}"
                        f" / {e['failed_some_shown']} / {e['failed_none_shown']}"
                    )
        if block["paired"]:
            unit = "task" if agg.get("pair_by", "task") == "task" else "instance (task, size, seed)"
            lines += [
                "",
                f"Paired by {unit}, memoryking against each other arm (exact sign test on "
                "tasks with different outcomes; Holm correction across this table):",
                "",
                "| Against | Pairs | Memoryking only | Other only | Tied | p | p (Holm) |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
            for c in block["paired"]:
                lines.append(
                    f"| {c['b']} | {c['tasks']} | {c['a_only']} | {c['b_only']} | "
                    f"{c['tied']} | {c['p']:.3f} | {c['p_holm']:.3f} |"
                )
        if len(block["by_size"]) > 1:
            lines += ["", "By history size (passed/runs, mean input tokens, mean seconds):", ""]
            for size, arms in block["by_size"].items():
                cells = "; ".join(
                    f"{arm} {a['passed']}/{a['runs']}, {num(a['input_tokens'])}, {num(a['seconds'], 1)}"
                    for arm, a in arms.items()
                )
                lines.append(f"- {size} sessions: {cells}")
        if block["by_stated_by"]:
            lines += [
                "",
                "By who stated the needle (a user decision, or a confirmed outcome the "
                "assistant reports and the user acknowledges), passed/runs:",
                "",
            ]
            for who, arms in block["by_stated_by"].items():
                lines.append(
                    f"- {who}: "
                    + "; ".join(f"{arm} {a['passed']}/{a['runs']}" for arm, a in arms.items())
                )
        if block["by_variant"]:
            lines += ["", "By variant (passed/runs):", ""]
            for variant, arms in block["by_variant"].items():
                lines.append(
                    f"- {variant}: "
                    + "; ".join(f"{arm} {a['passed']}/{a['runs']}" for arm, a in arms.items())
                )
        lines.append("")
    lines += [
        "A pass is a hidden check passed by that agent, model and run; it is not production "
        "quality evidence. Small task counts only show large effects.",
        "",
    ]
    return "\n".join(lines)


def cmd_report(args):
    results = Path(args.results)
    excluded = fault_files(args.exclude)
    rows = load_runs(results, excluded)
    hosts = sorted({r.get("host", "claude-code") for r in rows})
    if len(hosts) > 1:  # the tables pair arms by name; two hosts' runs are not one arm
        raise BenchmarkError(f"{results} holds runs of {', '.join(hosts)}: report each host apart")
    if getattr(args, "size", None):
        rows = [r for r in rows if r["size"] == args.size]
    arms = getattr(args, "arms", None)
    if arms:
        wanted = set(arms.split(","))
        rows = [r for r in rows if r["arm"] in wanted]
    development = [r for r in rows if r.get("history_seed") in DEVELOPMENT_SEEDS]
    if not args.include_development:
        rows = [r for r in rows if r.get("history_seed") not in DEVELOPMENT_SEEDS]
    agg = aggregate(rows, args.primary, getattr(args, "pair_by", "task"))
    agg["development_runs_left_out"] = 0 if args.include_development else len(development)
    t5 = []
    for p in sorted((results / "t5").glob("*.json")) if (results / "t5").exists() else []:
        t5.append(json.loads(p.read_text()))
    agg["t5"] = [
        {
            "arm": r["arm"],
            "version": r["system_version"],
            "questions": r["questions"],
            "budget_chars": r["budget_chars"],
            "score": r["score"],
        }
        for r in t5
    ]
    agg["excluded"] = sorted(excluded)
    if args.json:
        return agg
    text = render_markdown(agg)
    if agg["t5"]:
        text += "\n## T5 question answering (LongMemEval `_s` subset)\n\n"
        text += "| Arm | Questions | Budget (chars) | Accuracy | Wilson 95% | Recall any | Recall all | Unparsed |\n"
        text += "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        for r in agg["t5"]:
            o = r["score"]["overall"]
            text += (
                f"| {r['arm']} | {r['questions']} | {r['budget_chars']} | {pct(o['accuracy'])} | "
                f"{pct(o['ci95'][0])} to {pct(o['ci95'][1])} | {pct(o['recall_any'])} | "
                f"{pct(o['recall_all'])} | {o['unparsed']} |\n"
            )
    if excluded:
        text += "\nExcluded runs (harness faults): " + ", ".join(sorted(excluded)) + "\n"
    if agg["development_runs_left_out"]:
        text += (
            f"\n{agg['development_runs_left_out']} run(s) on development seeds "
            f"{DEVELOPMENT_SEEDS[0]} to {DEVELOPMENT_SEEDS[-1]} are development data and are not "
            "reported.\n"
        )
    return text


# ------------------------------------------------------------------------- T5


def t5_draw(data: list[dict], args) -> list[dict]:
    """The questions of a T5, T6 or T7 run: the plain stratified draw, with `--t6` the stage T6 draw
    (from the questions in none of the earlier draws; `lme.t6_draw`), or with `--t7` the 112 questions
    of that pool the stage T6 draw left (`lme.t7_draw`)."""
    if getattr(args, "t7", False):
        if getattr(args, "t6", False) or args.size != lme.T7_SIZE:
            raise BenchmarkError(f"the stage T7 draw is all {lme.T7_SIZE} questions and no --t6")
        return lme.t7_draw(data)
    if getattr(args, "t6", False):
        return lme.t6_draw(data, args.size, args.seed)
    return lme.select(data, args.size, args.seed)


def cmd_t5_select(args) -> dict:
    data, digest = lme.load(Path(args.data))
    chosen = t5_draw(data, args)
    counts: dict[str, int] = {}
    for q in chosen:
        counts[q["question_type"]] = counts.get(q["question_type"], 0) + 1
    out = {
        "data_sha256": digest,
        "size": len(chosen),
        "seed": args.seed,
        "by_type": counts,
        "question_ids": [q["question_id"] for q in chosen],
        "ids_sha256": lme.ids_digest(chosen),
    }
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1))
    return out


def cmd_t5_run(args) -> dict:
    """One arm over the subset: for each question an empty instance, the haystack fed to it, the
    context it returns under the one budget, one reader call and one judge call. Restartable: a
    question's result is a file of its own, the reader's answer is kept the moment it arrives, and
    every call is announced in the ledger first, so no call is ever made twice (a call that was
    announced and has no answer is recorded as lost and never asked again)."""
    dry = getattr(args, "dry", False)
    if dry and (args.reader_command or args.judge_command):
        raise BenchmarkError("a dry run makes no reader or judge call: give no commands")
    if dry and (getattr(args, "t6", False) or getattr(args, "t7", False) or args.seed >= 20):
        raise BenchmarkError("a dry run uses a development draw (seed 1 to 5), never a stage draw")
    if not dry and not (args.reader_command and args.judge_command):
        raise BenchmarkError("a real run needs --reader-command and --judge-command")
    data, digest = lme.load(Path(args.data))
    chosen = t5_draw(data, args)
    if getattr(args, "limit", None):
        if not dry:
            raise BenchmarkError("--limit is for dry runs only")
        chosen = chosen[: args.limit]
    root = Path(args.work) / f"t5-{args.arm}"
    out = Path(args.results) / "t5"
    qdir = out / (args.arm + ("-dry" if dry else ""))
    qdir.mkdir(parents=True, exist_ok=True)
    spent = {}
    if args.ledger and Path(args.ledger).exists():
        for line in Path(args.ledger).read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("arm") == args.arm and e.get("ev") in ("reader_start", "judge_start"):
                spent[(e["qid"], e["ev"])] = True
    neutral = Path(tempfile.mkdtemp(prefix="mk-lht5-", dir="/tmp"))
    rows = []
    seed_seconds = 0.0
    version = ""
    for item in chosen:
        qid = "".join(c if c.isalnum() else "-" for c in item["question_id"])[:30]
        qid += (
            "-" + hashlib.sha1(item["question_id"].encode()).hexdigest()[:8]
        )  # two ids never share a file
        done = qdir / f"{qid}.json"
        if done.exists() and not dry:
            rows.append(json.loads(done.read_text()))
            continue
        partial = qdir / f"{qid}.answer.json"
        system = load_system(args.arm)
        version = system.version
        if hasattr(system, "ingest") and not getattr(system, "fixed_ingest", False):
            system.ingest = (
                "turns"  # an arm that declares its own way of being fed keeps it (stage T7)
            )
        for knob, value in (("obs_cap", None), ("exact_times", True)):
            if hasattr(system, knob):  # the haystack is fed whole, with its own dates
                setattr(system, knob, value)
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        try:
            system.prepare(root / qid)
            ingest_start = time.perf_counter()
            report = system.seed(lme.sessions_of(item))
            # what an arm needs done before it can answer (the semantic index being complete) is part
            # of ingesting the haystack, and its seconds are counted there
            settled = (
                system.before_retrieval(lme.SCOPE) if hasattr(system, "before_retrieval") else {}
            )
            ingest_seconds = time.perf_counter() - ingest_start
            seed_seconds += report.seconds
            started = time.perf_counter()
            context = system.context_for(item["question"], lme.SCOPE, args.budget_chars)
            context = context[: args.budget_chars]
            retrieval_seconds = time.perf_counter() - started
            retrieval_note = dict(getattr(system, "retrieval_note", {}) or {})
        finally:
            system.close()
        env = agent_env(neutral, {})
        if dry:
            answer = ""  # no model call of any kind
        elif partial.exists():
            answer = json.loads(partial.read_text())["answer"]
        elif spent.get((qid, "reader_start")):
            answer = None  # announced, never answered: lost, and not asked again
        else:
            announce_call(args.ledger, args.call_cap, ev="reader_start", arm=args.arm, qid=qid)
            answer = lme.ask(
                args.reader_command, lme.reader_prompt(item, context), cwd=neutral, env=env
            )
            partial.write_text(json.dumps({"answer": answer}))
            ledger_note(args.ledger, ev="reader_end", arm=args.arm, qid=qid)
        verdict, lost = None, answer is None
        jpartial = qdir / f"{qid}.judge.json"
        if dry:
            lost = False
        elif answer is not None:
            if jpartial.exists():
                reply = json.loads(jpartial.read_text())["reply"]
            elif spent.get((qid, "judge_start")):
                reply = None  # announced, never answered: lost, and not asked again
                lost = True
            else:
                announce_call(args.ledger, args.call_cap, ev="judge_start", arm=args.arm, qid=qid)
                reply = lme.ask(
                    args.judge_command, lme.judge_prompt(item, answer), cwd=neutral, env=env
                )
                jpartial.write_text(json.dumps({"reply": reply}))
                ledger_note(args.ledger, ev="judge_end", arm=args.arm, qid=qid)
            if reply is not None:
                verdict = lme.parse_verdict(reply)
        row = {
            "id": item["question_id"],
            "type": item["question_type"],
            "context_chars": len(context),
            "answer": (answer or "")[:500],
            "verdict": verdict,
            "correct": verdict is True,
            "lost_call": lost,
            "dry": dry,
            "evidence": lme.evidence(item, context),
            "ingest_seconds": ingest_seconds,
            "index": settled,
            "retrieval_note": retrieval_note,
            "retrieval_seconds": retrieval_seconds,
        }
        done.write_text(json.dumps(row))
        rows.append(row)
        shutil.rmtree(root / qid, ignore_errors=True)
    shutil.rmtree(neutral, ignore_errors=True)
    result = {
        "arm": args.arm,
        "system_version": version,
        "data_sha256": digest,
        "seed": args.seed,
        "questions": len(rows),
        "budget_chars": args.budget_chars,
        "reader_command": args.reader_command.split()[0] if args.reader_command else None,
        "dry": dry,
        "draw": "t7"
        if getattr(args, "t7", False)
        else "t6"
        if getattr(args, "t6", False)
        else "t5",
        "draw_ids_sha256": lme.ids_digest(chosen),
        "seed_seconds": seed_seconds,
        "score": lme.score(rows),
        "rows": rows,
        "finished_at": time.time(),
    }
    file = out / f"{args.arm}-{args.size}{'-dry' if dry else ''}.json"
    file.write_text(json.dumps(result, indent=1))
    shutil.rmtree(root, ignore_errors=True)
    return {"result_file": str(file), "score": result["score"]["overall"]}


# ------------------------------------------------------------------- lived T2b


def lived_tasks(seed: int) -> list[dict]:
    """Four tasks of four sessions each (T2b): the fact in session 1, a side task in
    session 2, a correction in session 3, and in session 4 the module is back to its stub
    and the agent is asked to write it again."""
    out = []
    for fid in ("export-delimiter", "retry-policy", "rate-limit", "id-format"):
        family = gen.fam.F[fid]
        rng = gen.rng_for(seed, "T2b", fid)
        slot = family.slots[0]
        v1, v2 = rng.sample([v for v, _ in slot.pool], 2)
        second = family.slots[1]
        v_other = rng.choice([v for v, _ in second.pool])
        task = gen.make_task(
            "T2b", family, seed=seed, values_override={slot.name: [v1, v2], second.name: [v_other]}
        )
        task.id = f"t2b-{fid}"
        say = gen.say
        s1 = (
            f"{say('decision', family, slot, v1, rng)} {say(second.kind if second.kind != 'preference' else 'decision', family, second, v_other, rng)} "
            f"Please implement the function now: {family.prompt.split('Follow')[0].strip()}"
        )
        s2 = "Add one more test to the tests folder that checks the function exists and can be called."
        s3 = f"{say('correction', family, slot, v2, rng, old=v1)} Update the implementation to match."
        s4 = "The code of this project was reset to its starting state by mistake. " + family.prompt
        out.append({"task": task, "prompts": [s1, s2, s3, s4]})
    return out


def reset_code(workdir: Path, task: gen.Task) -> None:
    """The between-step of a lived run: the repository's files go back to their pristine text
    and Python files the agent added are removed, and so is the compiled bytecode the earlier
    sessions left (`__pycache__`, `.pyc`), so no value survives in the code, its tests or their
    compiled form. Notes, memory files and anything else that is not Python stay."""
    for cache in list(
        workdir.rglob("__pycache__")
    ):  # compiled bytecode of the earlier sessions holds their values
        shutil.rmtree(cache, ignore_errors=True)
    for p in list(workdir.rglob("*.pyc")):
        p.unlink(missing_ok=True)
    for p in list(workdir.rglob("*.py")):
        rel = p.relative_to(workdir).as_posix()
        if "__pycache__" not in p.parts and rel not in task.repo and not rel.startswith("history/"):
            p.unlink()
    for rel, text in task.repo.items():
        (workdir / rel).write_text(text)


LIMIT_TEXT = re.compile(
    r"usage limit|rate limit|limit reached|overloaded|too many requests|hit your limit|resets? at",
    re.I,
)


def refused_for_limit(stdout: str) -> bool:
    """The session ended on the host's usage limit before it did anything: the one case in which a
    session is given back and started again (as the driver of the other stages does)."""
    for line in reversed(stdout.splitlines()):
        if line.startswith("{") and '"type":"result"' in line:
            try:
                d = json.loads(line)
            except ValueError:
                return False
            return bool(d.get("is_error")) and bool(LIMIT_TEXT.search(str(d.get("result", ""))))
    return False


def cmd_lived(args) -> dict:
    items = {i["task"].id: i for i in lived_tasks(args.seed)}
    if args.task not in items:
        raise BenchmarkError(f"no lived task {args.task!r}; have {sorted(items)}")
    task, prompts = items[args.task]["task"], items[args.task]["prompts"]
    name = f"{task.id}-{args.arm}-r{args.rep}"
    run_dir = Path(args.work) / f"lived-{name}"
    check_isolated(run_dir)
    if run_dir.exists():
        raise BenchmarkError(f"{run_dir} already exists")
    workdir, bench, home = run_dir / "ws" / task.scope.project, run_dir / "bench", run_dir / "home"
    for d in (workdir, bench, home):
        d.mkdir(parents=True)
    system = load_system(args.arm)
    sessions = []
    try:
        system.prepare(run_dir / "system")
        host = system.host(workdir, task.scope)
        prompt_file = materialize(workdir, bench, task, host, home)
        for n, text in enumerate(prompts, 1):
            if n == 4:  # between sessions 3 and 4 the code goes back to its starting state
                reset_code(workdir, task)
            body = (
                SCOPE_LINE
                + "\n\n"
                + text
                + (("\n\n" + host.prompt_note) if host.prompt_note else "")
            )
            prompt_file.write_text(body + "\n")
            (bench / "session.json").write_text(json.dumps({"n": n}))  # for the offline stub only
            sess_home = (
                home
                if getattr(system, "persistent_home", False)
                else Path(tempfile.mkdtemp(prefix="mk-lhh-", dir="/tmp"))
            )
            if sess_home != home:
                for rel, content in host.files.items():
                    if rel.startswith("~/"):
                        t = sess_home / rel[2:]
                        t.parent.mkdir(parents=True, exist_ok=True)
                        t.write_text(content)
            argv = fill(
                args.agent,
                {
                    "workdir": str(workdir),
                    "prompt_file": str(prompt_file),
                    "home": str(sess_home),
                    "mcp_config": str(bench / "mcp.json"),
                    "settings": str(bench / "settings.json"),
                    "allowed_tools": str(bench / "allowed_tools.txt"),
                    "usage_file": str(bench / "usage.json"),
                    "bench": str(bench),
                },
            )
            waited_for_limit = 0.0
            while True:
                ledger_note(args.ledger, ev="session_start", run=name, n=n)
                ran = run_process(
                    argv,
                    cwd=workdir,
                    env=agent_env(sess_home, host.env),
                    timeout=args.timeout,
                    stdout=bench / f"agent{n}.stdout",
                    stderr=bench / f"agent{n}.stderr",
                )
                stream = (bench / f"agent{n}.stdout").read_text(errors="replace")
                if (
                    args.limit_wait
                    and refused_for_limit(stream)
                    and waited_for_limit < args.limit_wait
                ):
                    ledger_note(
                        args.ledger, ev="session_returned", run=name, n=n, why="usage limit"
                    )
                    time.sleep(min(900, args.limit_wait))
                    waited_for_limit += min(900, args.limit_wait)
                    continue
                break
            # the host's session-end hook runs after the result line and may outlive the CLI:
            # give it time to finish before the next session reads what it wrote
            settled = wait_session_quiet(ran["pid"], args.settle)
            if sess_home != home:
                shutil.rmtree(sess_home, ignore_errors=True)
            scan = grading.analyze(None, stream, [k for k in host.files if not k.startswith("~/")])
            try:
                after = system.usage()
            except Exception as exc:  # a usage probe must not lose the run
                after = {"error": str(exc)[:200]}
            ledger_note(
                args.ledger,
                ev="session_end",
                run=name,
                n=n,
                exit_code=ran["exit_code"],
                timed_out=ran["timed_out"],
                **settled,
            )
            sessions.append(
                {
                    "n": n,
                    **ran,
                    **settled,
                    "hook_events": scan.get("hook_events"),
                    "memory_after": after,
                    **{
                        k: scan.get(k)
                        for k in (
                            "input_tokens",
                            "output_tokens",
                            "memory_chars",
                            "memory_reads",
                            "memory_writes",
                            "has_result",
                            "is_error",
                        )
                    },
                }
            )
        graded = grading.check(task, workdir)
        cls = grading.classify(task, graded, {}, sessions[-1])
        result = {
            "task": task.id,
            "track": "T2b",
            "size": 0,
            "group": 0,
            "variant": "lived",
            "arm": args.arm,
            "rep": args.rep,
            "history_seed": args.seed,
            "system": {"name": system.name, "version": system.version},
            "passed": cls is None and graded["passed"],
            "failure_class": cls,
            "injection_outcome": None,
            "check": record_check(graded),
            "agent": {
                "seconds": sum(s["seconds"] for s in sessions),
                "exit_code": sessions[-1]["exit_code"],
                "timed_out": any(s["timed_out"] for s in sessions),
            },
            "stream": {
                "input_tokens": sum(s["input_tokens"] or 0 for s in sessions) or None,
                "output_tokens": sum(s["output_tokens"] or 0 for s in sessions) or None,
                "memory_chars": sum(s["memory_chars"] or 0 for s in sessions),
                "memory_reads": sum(s["memory_reads"] or 0 for s in sessions),
                "memory_writes": sum(s["memory_writes"] or 0 for s in sessions),
                "hook_events": sorted({h for s in sessions for h in (s["hook_events"] or [])}),
            },
            "system_usage": system.usage(),
            "forget": None,
            "seed": {},
            "sessions": sessions,
            "notes_left": snapshot_notes(workdir, {}),
            "finished_at": time.time(),
        }
        raw = Path(args.results) / "raw" / f"T2b-0-{name}"
        raw.mkdir(parents=True, exist_ok=True)
        for n in range(1, len(prompts) + 1):
            for suffix in ("stdout", "stderr"):
                f = bench / f"agent{n}.{suffix}"
                if f.exists():
                    shutil.copy(f, raw / f.name)
        keep_raw(raw, bench, workdir)
    finally:
        system.close()
    out = Path(args.results) / "runs"
    out.mkdir(parents=True, exist_ok=True)
    file = out / f"T2b-0-{name}.json"
    file.write_text(json.dumps(result, indent=1, sort_keys=True))
    if not args.keep:
        shutil.rmtree(run_dir, ignore_errors=True)
    return {"result_file": str(file), "passed": result["passed"], "failure_class": cls}


# ------------------------------------------------------------------- hookprobe


def cmd_hookprobe(args) -> dict | str:
    """What the MemoryKing hooks put in front of an agent, per task, on a seeded history:
    no agent, no model (benchmarks/longhaul/hookprobe.py)."""
    long_sessions, generator, _ = history_options(args)
    s = suite(args.track, args.size, args.seed, long_sessions, generator)
    rows: list[dict] = []
    for g in s.groups:
        seeded = seeded_path(args.seeded, "memoryking", args.track, args.size, g.index)
        if not seeded.exists():
            raise BenchmarkError(f"{seeded} does not exist: run `seed` first")
        rows.extend(
            hookprobe.probe_group(
                s,
                g,
                seeded,
                Path(args.work),
                keep_text=args.text,
                prompt_args=args.prompt_args,
                scope_line=SCOPE_LINE_SAVED
                if getattr(args, "read_saved_results", False)
                else SCOPE_LINE,
            )
        )
    result = {
        "track": args.track,
        "size": args.size,
        "seed": args.seed,
        "summary": hookprobe.summarize(rows),
        "tasks": rows,
    }
    if args.json:
        return result
    return f"track {args.track} size {args.size} seed {args.seed}\n" + hookprobe.render(
        result["summary"]
    )


# ------------------------------------------------------------------- grepprobe


def cmd_grepprobe(args) -> dict | str:
    """MemoryKing's line search against a literal grep of the `log` arm's files, with a reader
    whose searches come from the task prompt only: no agent, no model
    (benchmarks/longhaul/grepprobe.py)."""
    long_sessions, generator, _ = history_options(args)
    s = suite(args.track, args.size, args.seed, long_sessions, generator)
    rows: list[dict] = []
    for g in s.groups:
        seeded = seeded_path(args.seeded, "memoryking", args.track, args.size, g.index)
        if not seeded.exists():
            raise BenchmarkError(f"{seeded} does not exist: run `seed` first")
        sessions = conversation_only(g.sessions)
        rows.extend(grepprobe.probe_group(s, g, seeded, Path(args.work), sessions))
    result = {
        "track": args.track,
        "size": args.size,
        "seed": args.seed,
        "summary": grepprobe.summarize(rows),
        "tasks": rows,
    }
    if args.json:
        return result
    return f"track {args.track} size {args.size} seed {args.seed}\n" + grepprobe.render(
        result["summary"]
    )


# ------------------------------------------------------------------ repetition

CONVERSATION_ROLES = ("user", "assistant")


def repetition(s: gen.Suite, roles: tuple[str, ...] = CONVERSATION_ROLES) -> dict:
    """How much of a session that holds a needed fact also occurs in another session of the same
    project (T10-6). For each needle session of each task: its distinct sentences (`hookprobe`'s
    split and matching, over the turns of `roles`), and the share of them that occur in at least
    one other session of the same project and group. The default roles are the conversation, which
    is what MemoryKing's capture and the conversation seeding keep; `roles` with "tool" adds the
    tool output. Returns the median, quartiles and count of those shares."""
    shares: list[float] = []
    for g in s.groups:
        sentences: dict[str, set[str]] = {}
        by_project: dict[str, list[str]] = {}
        for ses in g.sessions:
            found = {
                hookprobe.flat(x)
                for t in ses.turns
                if t.role in roles
                for x in hookprobe.sentences(t.text)
            }
            found.discard("")
            sentences[ses.id] = found
            by_project.setdefault(ses.scope.project, []).append(ses.id)
        project_of = {sid: p for p, ids in by_project.items() for sid in ids}
        counts: dict[str, dict[str, int]] = {}
        for p, ids in by_project.items():
            seen: dict[str, int] = {}
            for sid in ids:
                for x in sentences[sid]:
                    seen[x] = seen.get(x, 0) + 1
            counts[p] = seen
        for t in g.tasks:
            for sid in t.needle_sessions:
                mine = sentences.get(sid) or set()
                if mine:
                    seen = counts[project_of[sid]]
                    shares.append(sum(1 for x in mine if seen[x] > 1) / len(mine))
    shares.sort()

    def quantile(q: float) -> float | None:
        if not shares:
            return None
        return round(shares[min(len(shares) - 1, int(q * (len(shares) - 1) + 0.5))], 3)

    return {
        "sessions": len(shares),
        "median": round(statistics.median(shares), 3) if shares else None,
        "q1": quantile(0.25),
        "q3": quantile(0.75),
        "roles": list(roles),
    }


def cmd_repetition(args) -> dict:
    history_options(args)
    rows = []
    for seed in [int(x) for x in str(args.seeds).split(",")]:
        for size in [int(x) for x in str(args.sizes).split(",")]:
            s = suite(args.track, size, seed, args.long_sessions, args.generator)
            rows.append(
                {
                    "seed": seed,
                    "size": size,
                    "conversation": repetition(s),
                    "with_tool_output": repetition(s, ("user", "assistant", "tool")),
                }
            )
    return {
        "track": args.track,
        "long_sessions": args.long_sessions,
        "generator": args.generator,
        "rows": rows,
    }


# --------------------------------------------------------------------- kgprobe


def cmd_kgprobe(args) -> dict:
    """What the Knowledge Graph Memory server's search returns on a seeded store, per task and
    query (T10-4; benchmarks/longhaul/kgprobe.py): no agent, no model."""
    long_sessions, generator, _ = history_options(args)
    s = suite(args.track, args.size, args.seed, long_sessions, generator)
    rows: list[dict] = []
    shapes = set()
    for g in s.groups:
        if args.group is not None and g.index != args.group:
            continue
        seeded = seeded_path(args.seeded, "mcp_memory", args.track, args.size, g.index)
        record_file = seeded / "seed-report.json"
        if not record_file.is_file():
            raise BenchmarkError(f"{seeded} has no seed record: run `seed --arm mcp_memory` first")
        record = json.loads(record_file.read_text())
        if record.get("history_digest") != s.history_digest():
            raise BenchmarkError(f"{seeded} holds another history than these options generate")
        shapes.add((record.get("kg_shape", "session"), record.get("content", "full")))
        rows.extend(kgprobe.probe_group(g, seeded))
    return {
        "track": args.track,
        "size": args.size,
        "seed": args.seed,
        "long_sessions": long_sessions,
        "generator": generator,
        "stores": sorted(shapes),
        "summary": kgprobe.summarize(rows),
        "rows": rows,
    }


# ----------------------------------------------------------------------- main


GENERATOR_HELP = (
    "the generator of lengthened sessions (needs --long-sessions): 1, the default, is that of "
    "stage T9 and earlier; 2 applies amendment 11 to the filler; 3 also varies it (RUNNING.md, T10)"
)
CONTENT_HELP = (
    "what the stores are given: `full` (default) every turn; `conversation` the user's and "
    "assistant's turns and failed tool calls, no tool output (what MemoryKing's capture keeps); "
    "arms captured by their own hook are given the whole session in either mode"
)


LONG_HELP = (
    "make every session longer by this many exchanges of plain work (about 400 characters each, "
    "no fact): the hooks keep such a session in several parts; 0, the default, is the benchmark's "
    "own six-turn session. `run` takes the same option, with the value the store was seeded with."
)


LONG_RUN_HELP = (
    "the history length of the seeded store (`seed --long-sessions N`, sessions of about N "
    "exchanges): recorded in the result file and the ledger; a store, ledger or result made with "
    "another value is refused. 0, the default, is the benchmark's own six-turn session."
)


HOST_HELP = (
    "the agent host: `claude-code` (default, `agent.sh`, every earlier stage), `codex` "
    "(`agent_codex.sh`, stage T14) or `grok-build` "
    "(`agent_grok.sh`: headless Grok Build with the arm's files under a fresh GROK_HOME; arms "
    + ", ".join(GROK_ARMS)
    + "). Recorded in the result file and the ledger; one ledger holds one host (RUNNING.md, T13)"
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, size=True):
        sp.add_argument("--track", choices=gen.TRACKS, required=True)
        if size:
            sp.add_argument("--size", type=int, default=200)
        sp.add_argument("--seed", type=int, default=1)

    g = sub.add_parser("generate", help="write tasks and histories to a directory")
    common(g)
    g.add_argument("--out", required=True)
    sd = sub.add_parser("seed", help="seed one arm with one group's history")
    common(sd)
    sd.add_argument("--group", type=int, default=0)
    sd.add_argument("--arm", required=True)
    sd.add_argument("--seeded", default=str(DEFAULT_SEEDED))
    sd.add_argument("--long-sessions", type=int, default=0, help=LONG_HELP)
    sd.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    sd.add_argument("--content", default="full", choices=CONTENTS, help=CONTENT_HELP)
    sd.add_argument(
        "--kg-shape",
        choices=("session", "part", "turn"),
        help="the Knowledge Graph Memory server only: one entity a session (default), a part of "
        "about 2,048 characters, or a turn",
    )
    sd.add_argument(
        "--product-timeout",
        type=float,
        help="seconds allowed to a product's own long step (Basic Memory's `reindex`; default "
        "900), so that a large history is not cut short by the harness",
    )
    sd.add_argument(
        "--ingest",
        default="",
        help="how the memoryking arm is fed (default: the save hook of the installed package, as "
        "an installation does; `hooktail` stores the earlier shape, the newest 16 KiB and the "
        "user's turns, with this checkout's own readers)",
    )
    sd.add_argument(
        "--allow-unfaithful-seeding",
        action="store_true",
        help="seed a product whose real sessions would not have given it this history "
        "(lived track only): an upper bound, labelled as such in the report",
    )
    r = sub.add_parser("run", help="one task, arm and repetition: the agent, then the hidden check")
    common(r)
    r.add_argument("--task", required=True)
    r.add_argument("--arm", required=True)
    r.add_argument("--rep", type=int, default=1)
    r.add_argument(
        "--agent",
        required=True,
        help="command; placeholders {workdir} {prompt_file} "
        "{home} {mcp_config} {settings} {allowed_tools} {usage_file}; with --host grok-build "
        "also {grok_allow} (its permission rules, one a line) and {grok_home}",
    )
    r.add_argument("--seeded", default=str(DEFAULT_SEEDED))
    r.add_argument("--results", default=str(DEFAULT_RESULTS))
    r.add_argument("--work", default=str(DEFAULT_WORK))
    r.add_argument("--timeout", type=int, default=1800)
    r.add_argument("--keep", action="store_true", help="keep the run directory")
    r.add_argument("--long-sessions", type=int, default=0, help=LONG_RUN_HELP)
    r.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    r.add_argument("--content", default="full", choices=CONTENTS, help=CONTENT_HELP)
    r.add_argument(
        "--read-saved-results",
        action="store_true",
        help="let the agent read (not write) a tool result the host saved to a file under the "
        "run's own home, and say so in the scope sentence; every arm alike",
    )
    r.add_argument(
        "--allow-notes-on-long-sessions",
        action="store_true",
        help="run the notes arm on long sessions of generator 2 or 3 anyway (it is refused: the "
        "file holds only the newest sessions)",
    )
    r.add_argument(
        "--ledger",
        help="a durable ledger file: every run is announced in it before its session starts and "
        "ended in it after; a finished run is skipped, an announced run without an end is refused",
    )
    r.add_argument(
        "--call-cap",
        type=int,
        help="refuse any run once the ledger holds this many run starts (needs --ledger)",
    )
    r.add_argument(
        "--go",
        help="a go-ahead file holding the full hash of the commit this checkout must be at, with a "
        "clean tree; the run is refused otherwise (a declared stage starts only from its commit)",
    )
    r.add_argument("--host", choices=HOSTS, default="claude-code", help=HOST_HELP)
    r.add_argument(
        "--window-stop",
        type=float,
        metavar="PERCENT",
        help="with --host codex: end a list of runs (exit 255 stops xargs) after the run at which "
        "Codex reports this much of a usage window as used; the run itself counts",
    )
    r.add_argument(
        "--token-cap",
        type=int,
        help="with --host codex: refuse a run once the runs in --results have used this many "
        "tokens, cached input included, and end the list at the run that reaches it",
    )
    hp = sub.add_parser(
        "hookprobe",
        help="offline: which needle sentences the MemoryKing hooks and recall carry (no agent)",
    )
    common(hp)
    hp.add_argument("--seeded", default=str(DEFAULT_SEEDED))
    hp.add_argument("--long-sessions", type=int, default=0, help=LONG_HELP)
    hp.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    hp.add_argument("--work", default=str(SHORT / "hookprobe"))
    hp.add_argument("--json", action="store_true")
    hp.add_argument("--text", action="store_true", help="with --json: keep what each source showed")
    hp.add_argument(
        "--prompt-args", default="", help="extra options for the prompt hook, e.g. '--budget 2400'"
    )
    hp.add_argument(
        "--read-saved-results",
        action="store_true",
        help="put the scope sentence of `run --read-saved-results` in front of the prompt, as "
        "stage T12 did (default: the shorter sentence of a plain `run`)",
    )
    gp = sub.add_parser(
        "grepprobe",
        help="offline: needle sentences MemoryKing's line search and a grep of the log files carry",
    )
    common(gp)
    gp.add_argument("--seeded", default=str(DEFAULT_SEEDED))
    gp.add_argument("--long-sessions", type=int, default=0, help=LONG_HELP)
    gp.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    gp.add_argument("--work", default=str(SHORT / "grepprobe"))
    gp.add_argument("--json", action="store_true")
    sc = sub.add_parser("seedcheck", help="count what every seeded store under a directory holds")
    sc.add_argument("--seeded", required=True)
    rl = sub.add_parser("runlist", help="the runs of a stage, one line of `run` arguments each")
    rl.add_argument("--track", required=True, help="a track, or a comma-separated list of tracks")
    rl.add_argument("--sizes", required=True, help="comma-separated history sizes")
    rl.add_argument("--seeds", required=True, help="comma-separated history seeds")
    rl.add_argument("--arms", required=True, help="comma-separated arms")
    rl.add_argument("--reps", type=int, default=1)
    rl.add_argument("--long-sessions", type=int, default=0, help=LONG_HELP)
    rl.add_argument("--shuffle", required=True, help="the fixed shuffle's name, e.g. t9-20261206")
    rl.add_argument("--seeded-root", required=True, help="each seed's stores are under s<seed>")
    rl.add_argument(
        "--skip",
        default="",
        help="comma-separated arm@size and arm@track pairs (a product not seeded at that size or "
        "for that track) and track@size pairs that are not run",
    )
    rl.add_argument("--host", choices=HOSTS, default="claude-code", help=HOST_HELP)
    gc = sub.add_parser(
        "grokcheck", help="the rehearsal checks of a Grok Build stage, from its run records"
    )
    gc.add_argument("--results", required=True)
    gc.add_argument(
        "--records",
        action="store_true",
        help="only check that every run record holds no path and no long text (before the "
        "records leave the machine)",
    )
    cc = sub.add_parser(
        "codexcheck", help="the checks of a Codex stage's sessions, from their run records"
    )
    cc.add_argument("--results", required=True)
    cc.add_argument("--records", action="store_true", help="as `grokcheck --records`")
    cc.add_argument("--passed", action="store_true", help="say which runs passed")
    cc.add_argument("--brief", action="store_true", help="without the figures of each run")
    cc.add_argument("--estimate", type=int, metavar="N", help="what N runs of every arm would take")
    cc.add_argument(
        "--stand-in", action="store_true", help="accept fake_codex.py's sessions (a rehearsal)"
    )
    ch = sub.add_parser(
        "codexhost", help="is Codex ready for a stage on this machine? No model is called"
    )
    ch.add_argument("--work", required=True, help="the work directory the runs will use")
    ch.add_argument("--arm", choices=CODEX_MEMORYKING, default="memoryking")
    cp = sub.add_parser(
        "codexcompare", help="the declared tests and figures of a Codex stage with one primary test"
    )
    cp.add_argument("--results", required=True)
    cp.add_argument(
        "--arms",
        default="memoryking,memoryking_0100,log",
        help="three arms: the new version, the older one, the other tool; with fewer, figures only",
    )
    cp.add_argument("--runs", help="the run list of the stage, to name what is missing")
    cp.add_argument("--exclude", help="file listing the run result files that are harness faults")
    cp.add_argument("--json", action="store_true")
    cp.add_argument("--include-development", action="store_true", help="a rehearsal's runs too")
    rp = sub.add_parser("report", help="tables from a results directory")
    rp.add_argument("--results", default=str(DEFAULT_RESULTS))
    rp.add_argument("--json", action="store_true")
    rp.add_argument("--primary", default="memoryking")
    rp.add_argument("--exclude", help="file listing run result files to leave out (harness faults)")
    rp.add_argument(
        "--pair-by",
        choices=("task", "instance"),
        default="task",
        help="pair on the task id (default, every stage until T9) or on the task at one size and "
        "history seed (stage T9)",
    )
    rp.add_argument("--size", type=int, help="only the runs of this history size")
    rp.add_argument(
        "--arms", help="only these arms, comma-separated (the Holm family is the arms left)"
    )
    rp.add_argument(
        "--include-development",
        action="store_true",
        help="also report runs on development seeds (tests only; never a result)",
    )
    rg = sub.add_parser(
        "regrade", help="grade the saved outputs of runs again with the current hidden checks"
    )
    rg.add_argument("--results", default=str(DEFAULT_RESULTS))
    rg.add_argument("--apply", action="store_true", help="rewrite the verdicts in the run files")
    v = sub.add_parser("validate", help="offline: stub agent against every task")
    v.add_argument("--track", choices=gen.TRACKS)
    v.add_argument("--size", type=int, default=20)
    v.add_argument("--seed", type=int, default=1)
    v.add_argument("--long-sessions", type=int, default=0, help=LONG_RUN_HELP)
    v.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    kp = sub.add_parser(
        "kgprobe",
        help="offline: what the Knowledge Graph Memory server's search returns on a seeded store",
    )
    common(kp)
    kp.add_argument("--seeded", required=True)
    kp.add_argument("--group", type=int, help="one group only (default: every group of the size)")
    kp.add_argument("--long-sessions", type=int, default=0, help=LONG_HELP)
    kp.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    rt = sub.add_parser(
        "repetition",
        help="offline: the share of a needle session's sentences found in another session of its "
        "project",
    )
    rt.add_argument("--track", choices=gen.TRACKS, required=True)
    rt.add_argument("--sizes", default="200", help="comma-separated history sizes")
    rt.add_argument("--seeds", default="1,2,3,4,5", help="comma-separated history seeds")
    rt.add_argument("--long-sessions", type=int, default=0, help=LONG_HELP)
    rt.add_argument("--generator", type=int, default=1, choices=gen.GENERATORS, help=GENERATOR_HELP)
    pl = sub.add_parser("plan", help="real-session counts of the full plan")
    pl.add_argument("--arms", type=int, default=5)
    pl.add_argument(
        "--lived-only", type=int, default=0, help="arms measured on the lived track only"
    )
    t = sub.add_parser("t5-select", help="the stratified LongMemEval subset")
    t.add_argument("--data", default=str(lme.DEFAULT_DATA))
    t.add_argument("--size", type=int, default=60)
    t.add_argument("--seed", type=int, default=1)
    t.add_argument("--out")
    t.add_argument(
        "--t6", action="store_true", help="the stage T6 draw (leaves out the earlier draws)"
    )
    tr = sub.add_parser("t5-run", help="ingest, retrieve, read and judge for one arm")
    tr.add_argument("--data", default=str(lme.DEFAULT_DATA))
    tr.add_argument("--arm", required=True)
    tr.add_argument("--size", type=int, default=60)
    tr.add_argument("--seed", type=int, default=1)
    tr.add_argument("--budget-chars", type=int, default=12000)
    tr.add_argument("--reader-command")
    tr.add_argument("--judge-command")
    tr.add_argument(
        "--t6", action="store_true", help="the stage T6 draw (leaves out the earlier draws)"
    )
    tr.add_argument(
        "--t7",
        action="store_true",
        help="the stage T7 draw: the 112 questions of the stage T6 pool that the stage T6 draw left",
    )
    tr.add_argument(
        "--dry",
        action="store_true",
        help="everything except the reader and judge calls (development draws only)",
    )
    tr.add_argument("--limit", type=int, help="dry runs: only the first N questions of the draw")
    tr.add_argument(
        "--call-cap",
        type=int,
        help="refuse any reader or judge call once the ledger holds this many (needs --ledger)",
    )
    tr.add_argument(
        "--ledger",
        help="a durable ledger file: every reader and judge call is announced in it first",
    )
    tr.add_argument("--results", default=str(DEFAULT_RESULTS))
    tr.add_argument("--work", default=str(DEFAULT_WORK))
    lv = sub.add_parser("lived", help="T2b: four real sessions, the system writing memory itself")
    lv.add_argument("--task", required=True)
    lv.add_argument("--arm", required=True)
    lv.add_argument("--rep", type=int, default=1)
    lv.add_argument("--seed", type=int, default=1)
    lv.add_argument("--agent", required=True)
    lv.add_argument("--results", default=str(DEFAULT_RESULTS))
    lv.add_argument("--work", default=str(DEFAULT_WORK))
    lv.add_argument("--timeout", type=int, default=1800)
    lv.add_argument("--keep", action="store_true")
    lv.add_argument(
        "--ledger", help="a durable ledger file: every session start and end is appended"
    )
    lv.add_argument(
        "--settle",
        type=float,
        default=60.0,
        help="seconds to let a session's leftovers (its end hook) finish",
    )
    lv.add_argument(
        "--limit-wait",
        type=int,
        default=0,
        help="seconds to wait out a usage-limit refusal and start the session again",
    )
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    SHORT.mkdir(parents=True, exist_ok=True)
    try:
        handler = {
            "generate": cmd_generate,
            "seed": cmd_seed,
            "run": cmd_run,
            "report": cmd_report,
            "regrade": cmd_regrade,
            "validate": cmd_validate,
            "plan": cmd_plan,
            "t5-select": cmd_t5_select,
            "t5-run": cmd_t5_run,
            "lived": cmd_lived,
            "hookprobe": cmd_hookprobe,
            "grepprobe": cmd_grepprobe,
            "seedcheck": cmd_seedcheck,
            "runlist": cmd_runlist,
            "grokcheck": cmd_grokcheck,
            "codexcheck": cmd_codexcheck,
            "codexhost": cmd_codexhost,
            "codexcompare": cmd_codexcompare,
            "kgprobe": cmd_kgprobe,
            "repetition": cmd_repetition,
        }[args.command]
        result = handler(args)
    except (StreamMismatch, StageStop) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 255  # stops `xargs`: every later run would be read wrongly too
    except (BenchmarkError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if isinstance(result, str):
        print(result)
    else:
        print(json.dumps(result, indent=1, sort_keys=True))
    if (
        args.command
        in (
            "validate",
            "seedcheck",
            "grokcheck",
            "codexcheck",
            "codexhost",
        )
        and result["problems"]
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
