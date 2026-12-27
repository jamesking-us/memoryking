"""Arm `memoryking`: what `memoryking setup claude-code` installs, with the history seeded
through the path a real hook-captured session takes.

Installed for the agent (see `host`): the three session hooks and the lean MCP bridge with
`alwaysLoad`, built by the same code as the setup command (`host_hooks.install`,
`setup_host.mcp_entry`), under one principal per agent with a grant per project and a link to
the owner's user scope, as setup issues it (`_credential`), and since the protocol was amended the prompt-time recall hook that setup installs by default (the pilot ran
before that hook existed). `prompts=False` (the named variant `memoryking_nohook`) leaves it
out. The arm calls the code setup calls, with setup's defaults, so it cannot drift from the
product. The agent is told
nothing about memory; the start note, the server's instructions and the hooks are the only
mention.

Seeding (`ingest = "hook"`, the default): each session becomes a Claude Code transcript
(JSONL) and the real `session-end` hook code (`host_hooks.save`) captures it through the
daemon's socket under the session's own project and agent principal: the transcript tail as
one observation (user turns, assistant text and tool errors; successful tool results and tool
inputs are never read) and the user's own turns as a second one. Nothing is held: a real
installation has no source-trust rules unless an operator writes them, and setup writes none,
so text from tool errors reaches memory exactly as it would in a real session. The store
runs on a clock that is moved to each session's start while seeding, so every record carries
the session's date; the daemon an agent talks to afterwards runs on the real clock. The
observed time of each capture is the session's start (the hooks use the day).

`ingest = "turns"` (track T5) records each chat turn as one observation, `role: text`, as the
repository's `tools/evidence_recall.py` does, and `context_for` asks for a briefing.

`ingest = "sessions"` records each session as one observation, its turns as `role: text`
paragraphs in order (the way the hooks store a session: one long record, not one per turn), at
most the hooks' text limit; `tools/context_coverage.py --unit session` uses it.

`ingest = "hooks"` records what the save hooks record of a session: the whole session as one
observation (source `claude-session`, as `sessions` stores it) and the user's own turns as one
observation of their own (source `user-claude`, the turns as `User: text` paragraphs, newest
kept within the hooks' limit). `ingest = "hookturns"` records the user's turns one observation
each instead; `tools/context_coverage.py --unit hooks` and `--unit hookturns` use them.

`ingest = "hooksave"` (stage T7) runs the installed version's own session-end hook on a transcript of
each session (`_capture_hooks`): `host_hooks.save` with the session's date as observed time. What
that stores is whatever that version's hook stores: parts of about 2,048 characters and the user's
turns in the checkout, the newest 16,384 characters and the user's turns in 0.4.0. No shape is
written by the harness.

The source-trust rules, held captures and the review queue are left as setup leaves them.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from memoryking import (
    __version__,
    hook_log,
    hook_spool,
    hooks,
    host_hooks,
    reviewing,
    setup_host,
)
from memoryking.adapters import mcp_common
from memoryking.adapters.local_ipc import Server, request
from memoryking.adapters.local_store import LocalStore
from memoryking.domain.local import LocalError

from .. import gen
from . import _package
from .base import HostConfig, Scope, SeedReport, Session

# The memory tools the Claude Code arm may call (`--allowed-tools`), as every earlier stage ran it.
TOOLS = ("remember", "recall", "grep", "save_progress", "resume", "hand_off", "fetch")


def bridge_tools(command: list[str]) -> list[str]:
    """The tools the MCP bridge started by `command` lists: the catalog the bridge serves
    (`mcp_common.catalog`, what its `tools/list` answers) for the command's `--profile` (lean
    unless named) and `--allow-chat-review` (`confirm` only with it)."""
    profile = command[command.index("--profile") + 1] if "--profile" in command else "lean"
    return [t["name"] for t in mcp_common.catalog(profile, "--allow-chat-review" in command)]


SOCKET_LIMIT = 100


def rfc3339_ms(stamp: str) -> int:
    text = stamp.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


class StampClock:
    """The store's clock, moved by hand to each session's time while seeding. Wall time only
    moves forward (the store refuses a step back); the monotonic clock is the real one."""

    def __init__(self, utc_ms: int):
        self.offset = utc_ms - time.time_ns() // 1_000_000

    def utc_ms(self) -> int:
        return time.time_ns() // 1_000_000 + self.offset

    def monotonic_ms(self) -> int:
        return time.monotonic_ns() // 1_000_000

    def advance_to(self, utc_ms: int) -> None:
        self.offset = max(self.offset, utc_ms - time.time_ns() // 1_000_000)


class _TimeShim:
    """Stands in for `time` inside `memoryking.hooks` so the hook's observed time is the
    session's. Everything but `time()` is the real module."""

    def __init__(self) -> None:
        self.now = 0.0

    def time(self) -> float:
        return self.now

    def __getattr__(self, name: str):
        return getattr(time, name)


def transcript_lines(session: Session) -> str:
    """The session as Claude Code writes a transcript: user turns, assistant text, and a tool
    call with its result for each tool turn (an `ERROR: ` result is marked as an error)."""
    lines: list[dict] = []
    for n, turn in enumerate(session.turns):
        if turn.role == "user":
            lines.append({"type": "user", "message": {"role": "user", "content": turn.text}})
        elif turn.role == "assistant":
            lines.append(
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": turn.text}],
                    },
                }
            )
        else:
            call = f"toolu_{n:04d}"
            lines.append(
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": call,
                                "name": "Bash",
                                "input": {"command": "run"},
                            }
                        ],
                    },
                }
            )
            result = {"type": "tool_result", "tool_use_id": call, "content": turn.text}
            if turn.text.startswith("ERROR: "):
                result["is_error"] = True
            lines.append({"type": "user", "message": {"role": "user", "content": [result]}})
    return "".join(json.dumps(line) + "\n" for line in lines)


# What marks a standing personal preference, stated for every project: `gen.CROSS_PROJECT`. The
# start briefing tells an agent: "save a standing personal preference of theirs using `remember`
# with `scope: "user"`", and the hooks capture project scope only, so a seeded history would
# never reach the user scope unless this save is made. The rule is on the wording of the
# statement (a cross-project quantifier), blind to which facts a task needs.


def user_scope_saves(session: Session) -> list[str]:
    """The sentences of a session's user and assistant turns that state a preference for every
    project: what an agent following the start briefing saves to the user scope."""
    saved = []
    for turn in session.turns:
        if turn.role not in ("user", "assistant") or not gen.CROSS_PROJECT.search(turn.text):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", turn.text):
            if gen.CROSS_PROJECT.search(sentence):
                saved.append(sentence.strip())
    return saved


class MemoryKing:
    name = "memoryking"
    prompts = True  # the prompt-time recall hook, which setup installs by default
    version = __version__
    needs_llm = False
    reseed_per_run = False
    persistent_home = False
    ingest = "hook"  # or "turns", or "sessions"
    #: Besides the hook capture, save a preference stated for every project to the user scope,
    #: as the start briefing tells an agent to (`user_scope_saves`). Off by default since the save
    #: hooks recognise what the user states for every project themselves (`domain/preference.py`);
    #: stages S2 and S2b were declared with it on (see RUNNING.md). Track T3b is labelled by it.
    user_scope = False
    #: Retrieve through the daemon instead of the in-process store the seeding used (the in-process
    #: store keeps the seeding clock; the daemon runs on the real one, as an installed MemoryKing does).
    via_daemon = False
    #: ask the briefing for its section of dates and counts (off in the product; the tools that
    #: measure the section set it)
    dates_and_counts = False
    #: What `memoryking setup` leaves once the embeddings libraries and the model are present: the
    #: daemon loads the installed, verified model by itself and enables each project that has memory;
    #: the arm waits for the index, and fails loudly if a briefing did not use the semantic channel.
    semantic = False

    def __init__(self) -> None:
        self.root: Path | None = None
        self.server: Server | None = None
        self.store: LocalStore | None = None
        self.thread: threading.Thread | None = None
        self.daemon: subprocess.Popen | None = None
        self.baseline: dict | None = None
        self._scope: Scope | None = None
        self._granted: set[tuple[str, str]] = set()
        self.retrieval_note: dict = {}
        self.hook_path = ""
        self._hook_lines = 0  # lines of the hook log before the session

    # ------------------------------------------------------------------ paths

    @property
    def data(self) -> Path:
        assert self.root is not None
        return self.root / "data"

    @property
    def control(self) -> Path:
        assert self.root is not None
        return self.root / "control"

    @property
    def socket(self) -> Path:
        return self.data / "service.sock"

    @property
    def owner(self) -> Path:
        return self.control / "owner.credential"

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
        if self.semantic:
            # where `memoryking semantic enable` installed the model: the daemon finds an installed,
            # verified model there without a flag
            env["MEMORYKING_MODELS"] = os.environ.get(
                "LONGHAUL_MEMORYKING_MODELS", "/tmp/mk-models"
            )
        else:
            # A model in the user's own directory would be loaded without a flag, and this arm
            # would turn semantic part way through a run: it looks where there is none.
            env["MEMORYKING_MODELS"] = str((self.root or Path("/nonexistent")) / "no-models")
        return env

    def package(self) -> dict:
        """The copy of MemoryKing this arm runs: version, file and digest."""
        return _package.here()

    # -------------------------------------------------------------- lifecycle

    def prepare(self, root: Path) -> None:
        """An empty store under `root`, or the seeded one when `root` already holds it. The
        daemon is started when something needs it, not here."""
        self.root = Path(root).resolve()
        if len(os.fsencode(self.socket)) > SOCKET_LIMIT:
            raise RuntimeError(
                f"{self.socket} is longer than {SOCKET_LIMIT} bytes, too long for a Unix socket; "
                "use a shorter root such as /tmp/mk-lh/<name>"
            )
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        (self.root / "agents").mkdir(exist_ok=True)
        os.chmod(self.root / "agents", 0o700)
        if not self.control.exists():
            LocalStore.initialize(self.data, self.control)
        # Pids recorded by an earlier life of this root are not ours; nothing to stop.
        (self.root / "daemon.pid").unlink(missing_ok=True)

    def _start_daemon(self) -> None:
        self._stop_inprocess()
        if self.daemon is not None and self.daemon.poll() is None:
            return
        assert self.root is not None
        log_path = self.root / "serve.log"
        with log_path.open("wb") as log:
            self.daemon = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "memoryking",
                    "serve",
                    "--store",
                    str(self.data),
                    "--control",
                    str(self.control),
                ],
                stdout=log,
                stderr=log,
                env=self._env(),
                start_new_session=True,
            )
        (self.root / "daemon.pid").write_text(str(self.daemon.pid))
        deadline = time.time() + 60
        while time.time() < deadline:
            if self.daemon.poll() is not None:
                raise RuntimeError("the daemon exited: " + log_path.read_text()[-300:])
            if b'"ready": true' in log_path.read_bytes():
                return
            time.sleep(0.05)
        raise RuntimeError("the daemon did not become ready")

    def _stop_daemon(self) -> None:
        proc, self.daemon = self.daemon, None
        if proc is None:
            return
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
            if proc.poll() is not None:
                break
            try:
                os.kill(proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                pass
        if self.root is not None:
            (self.root / "daemon.pid").unlink(missing_ok=True)

    def _start_inprocess(self, first_ms: int) -> StampClock:
        self._stop_daemon()
        clock = StampClock(first_ms - 1)
        self.store = LocalStore(self.data, self.control, clock=clock)
        self.server = Server(self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return clock

    def _stop_inprocess(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            if self.thread is not None:
                self.thread.join(timeout=10)
            self.server.server_close()
            self.server = None
        if self.store is not None:
            self.store.close()
            self.store = None

    def close(self) -> None:
        self._stop_inprocess()
        self._stop_daemon()

    # ------------------------------------------------------------ credentials

    def _credential(self, scope: Scope) -> Path:
        """The agent's credential, issued as `memoryking setup` issues it: one principal per
        agent holding one grant per project it works in (the capabilities the lean tools need,
        no expiry), linked to the owner's user scope. It is `setup_host.ensure_credential`, the
        code setup runs, so the grants cannot drift from it; the first call for a project
        restates the principal's grant for it and returns the principal's one credential,
        kept in one file per agent."""
        assert self.root is not None
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", scope.agent)
        path = self.root / "agents" / f"{safe}.credential"
        if (scope.agent, scope.project) not in self._granted:
            profile = {"socket": str(self.socket), "credential": str(self.owner)}
            args = SimpleNamespace(principal=scope.agent, project=scope.project, expires=None)
            setup_host.ensure_credential(profile, args, path, False, {})
            self._granted.add((scope.agent, scope.project))
        return path

    # ---------------------------------------------------------------- seeding

    def seed(self, sessions: Iterable[Session]) -> SeedReport:
        ordered = sorted(sessions, key=lambda s: (s.started, s.id))
        if not ordered:
            return SeedReport(0, 0.0, 0, 0, "empty history")
        assert self.root is not None
        started = time.perf_counter()
        clock = self._start_inprocess(rfc3339_ms(ordered[0].started))
        shim = _TimeShim()
        real_time = hooks.time
        hooks.time = shim
        scratch = self.root / "scratch"
        scratch.mkdir(exist_ok=True)
        os.chmod(scratch, 0o700)
        try:
            for n, s in enumerate(ordered):
                ms = rfc3339_ms(s.started)
                clock.advance_to(ms)
                shim.now = ms / 1000
                cred = self._credential(s.scope)
                if self.ingest == "turns":
                    self._capture_turns(s, cred, ms)
                elif self.ingest == "sessions":
                    self._capture_whole(s, cred, ms)
                elif self.ingest.startswith("parts"):
                    size, with_user = self._parts_shape()
                    self._capture_parts(s, cred, ms, size)
                    if with_user:
                        self._capture_user(s, cred, ms, joined=True)
                elif self.ingest in {"hooks", "hookturns"}:
                    self._capture_whole(s, cred, ms, source="claude-session")
                    self._capture_user(s, cred, ms, joined=self.ingest == "hooks")
                elif self.ingest == "hooktail":
                    self._capture_tail(s, cred, scratch, ms)
                elif self.ingest == "hooksave":
                    self._capture_hooks(s, cred, scratch, ms)
                else:
                    self._capture_session(s, cred, scratch)
                    if self.user_scope:
                        for sentence in user_scope_saves(s):
                            hooks.capture(
                                sentence,
                                source="remember",
                                scope="user",
                                socket=self.socket,
                                credential=cred,
                                project=s.scope.project,
                            )
                if n % 200 == 199:
                    while self.store.drain():  # the daemon drains audit jobs between requests
                        pass
            while self.store.drain():
                pass
        finally:
            hooks.time = real_time
            shutil.rmtree(scratch, ignore_errors=True)
        if self.ingest not in {
            "turns",
            "sessions",
            "hooks",
            "hookturns",
            "hooksave",
        } and not self.ingest.startswith("parts"):
            # Keep the clock honest for the agent's daemon: close the fake-clock store first.
            self._stop_inprocess()
        seconds = time.perf_counter() - started
        return SeedReport(
            len(ordered),
            seconds,
            0,
            0,
            f"ingest={self.ingest}"
            + (f" ({self.hook_path})" if self.ingest == "hooksave" else "")
            + f"; no model; store {self.size_bytes()} bytes on disk",
        )

    def _capture_session(self, s: Session, cred: Path, scratch: Path) -> None:
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)
        transcript = scratch / f"{safe}.jsonl"
        transcript.write_text(transcript_lines(s))
        # What Claude Code sends the SessionEnd hook: the session id and the transcript path.
        event = {
            "host": "claude",
            "session": s.id,
            "transcript": str(transcript),
            "cwd": f"/work/{s.scope.project}",
        }
        # A long session may not be stored within the session end's own time budget; the result
        # then says `remaining` and, in a real installation, the worker the hook starts continues
        # from the cursor. Seeding continues the same way, after draining the store's queue, so a
        # loaded machine cannot leave a session half stored (a hook without parts never says it).
        for _ in range(100):
            result = host_hooks.save(
                event,
                "session-end",
                host="claude",
                socket=self.socket,
                credential=cred,
                project=s.scope.project,
            )
            if not (isinstance(result, dict) and result.get("remaining")):
                return
            assert self.store is not None
            while self.store.drain():
                pass
        raise RuntimeError(f"session {s.id}: the hook did not finish after 100 runs")

    def _hook_path(self) -> str:
        """Which save hook the installed package has, found by what it offers, never by its
        version string: `parts` (it captures everything since the last capture, in parts, and
        takes a time budget) or `tail` (it captures the newest `TAIL_CHARS` and the user's turns).
        Both must take `observed_ms`, or the session's date could not be given; if the package
        has neither shape the arm stops."""
        if not hasattr(host_hooks, "save"):
            raise RuntimeError("the installed memoryking has no session-end hook (host_hooks.save)")
        params = inspect.signature(host_hooks.save).parameters
        if "observed_ms" not in params:
            raise RuntimeError("host_hooks.save takes no observed_ms: cannot date a capture")
        if hasattr(host_hooks, "capture_new") and "budget" in params:
            return "parts"
        if hasattr(host_hooks, "_tail") and hasattr(host_hooks, "user_turns"):
            return "tail"
        raise RuntimeError("the installed memoryking has neither the parts hook nor the tail hook")

    def _capture_hooks(self, s: Session, cred: Path, scratch: Path, ms: int) -> None:
        """The installed version's own session-end hook on a transcript of the session: the same
        call `_capture_session` makes, with the session's date as observed time, the user-preference
        recognition off (as in stages T6 and T7) and, for the parts hook, the time budget of the
        background worker that finishes a session end (`WORKER_SECONDS`). A run the store asked to
        wait (its job queue full) is continued after draining it, as that worker continues."""
        self.hook_path = self.hook_path or self._hook_path()
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)[:80]
        transcript = scratch / f"{safe}.jsonl"
        transcript.write_text(transcript_lines(s))
        event = {
            "host": "claude",
            "session": s.id,
            "transcript": str(transcript),
            "cwd": f"/work/{s.scope.project}",
        }
        extra: dict[str, Any] = {}
        if self.hook_path == "parts":
            extra["budget"] = host_hooks.WORKER_SECONDS
        for _ in range(100):
            try:
                result = host_hooks.save(
                    event,
                    "session-end",
                    host="claude",
                    socket=self.socket,
                    credential=cred,
                    project=s.scope.project,
                    observed_ms=ms,
                    user_preferences=False,
                    **extra,
                )
            except LocalError as exc:  # the same session twice in a haystack, on another day
                if exc.code != "idempotency_conflict":
                    raise
                return
            if "remaining" not in result:
                return
            assert self.store is not None
            while self.store.drain():
                pass
        raise RuntimeError(f"session {s.id}: the hook did not finish after 100 runs")

    def _capture_tail(self, s: Session, cred: Path, scratch: Path, ms: int) -> None:
        """What the save hooks stored of a session before they kept it in parts: the newest
        `TAIL_CHARS` characters of the conversation as one observation and the user's own turns
        as another. The product's own readers do the work (`_tail`, `user_turns`, with the
        index of tool results the hook builds); only the final capture calls are written here,
        the old `save` having been replaced by the hook that keeps the whole session."""
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)
        transcript = scratch / f"{safe}.jsonl"
        transcript.write_text(transcript_lines(s))
        quotes = (host_hooks.third_party_index(transcript), [])
        text, _ = host_hooks._tail(transcript, part="conversation", quotes=quotes)
        turns, _ = host_hooks.user_turns(transcript, quotes=quotes)
        for body, source, event in (
            (text, "claude-session", hooks.event_id("claude-session", text, s.id)),
            (turns, "user-claude", hooks.event_id("user-claude", turns, s.id)),
        ):
            if not body.strip():
                continue
            try:
                hooks.capture(
                    body,
                    source=source,
                    event=event,
                    socket=self.socket,
                    credential=cred,
                    project=s.scope.project,
                    observed_ms=ms,
                )
            except LocalError as exc:  # the same session twice in a haystack, on another day
                if exc.code != "idempotency_conflict":
                    raise

    def _parts_shape(self) -> tuple[int, bool]:
        """`parts4k` is parts of about 4 KiB; `parts4ku` the same plus the user's turns as an
        observation of their own, the way the save hooks record them."""
        found = re.fullmatch(r"parts(\d+)k(u?)", self.ingest)
        if not found:
            raise ValueError(f"unknown ingest {self.ingest}")
        return int(found.group(1)) * 1024, bool(found.group(2))

    def _capture_parts(self, s: Session, cred: Path, ms: int, size: int) -> None:
        """The whole conversation of a session in parts split at turn boundaries
        (`host_hooks.split_parts`): the turns are read from a transcript with the product's own
        reader and scrubbed as the hook does, each part is an observation, in order."""
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)[:80]
        pieces, _ = host_hooks._pieces(transcript_lines(s))
        turns = [
            host_hooks.scrub(p)[0] for p in pieces if not p.startswith(host_hooks.TOOL_ERROR_PREFIX)
        ]
        for i, part in enumerate(host_hooks.split_parts(turns, size)):
            hooks.capture(
                part,
                source="claude-session",
                event=f"{safe}-{ms}-p{i}",
                observed_ms=ms + i,
                socket=self.socket,
                credential=cred,
                project=s.scope.project,
            )

    def _capture_turns(self, s: Session, cred: Path, ms: int) -> None:
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)[:80]
        for i, t in enumerate(s.turns):
            text = f"{t.role}: {t.text}"
            if not text.strip():
                continue
            hooks.capture(
                text,
                source="longmemeval",
                event=f"{safe}-{ms}-{i}",  # a haystack can repeat a session id with another date
                observed_ms=ms + i,
                socket=self.socket,
                credential=cred,
                project=s.scope.project,
            )

    def _capture_user(self, s: Session, cred: Path, ms: int, joined: bool) -> None:
        """The user's own turns, as the save hooks record them (`host_hooks.user_turns`): one
        observation of `User: text` paragraphs, a turn cut to `USER_TURN_EACH` characters and the
        newest kept within `USER_TURN_CHARS`; or, when not `joined`, one observation per turn."""
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)[:80]
        turns = [
            f"User: {t.text[: host_hooks.USER_TURN_EACH]}"
            for t in s.turns
            if t.role == "user" and t.text.strip()
        ]
        if not joined:
            for i, turn in enumerate(turns):
                hooks.capture(
                    turn,
                    source="user-claude",
                    event=f"{safe}-{ms}-u{i}",
                    observed_ms=ms + i,
                    socket=self.socket,
                    credential=cred,
                    project=s.scope.project,
                )
            return
        kept: list[str] = []
        used = 0
        for turn in reversed(turns):
            if used + len(turn) > host_hooks.USER_TURN_CHARS and kept:
                break
            kept.append(turn)
            used += len(turn) + 2
        if kept:
            hooks.capture(
                "\n\n".join(reversed(kept)).strip(),
                source="user-claude",
                event=f"{safe}-{ms}-user",
                observed_ms=ms,
                socket=self.socket,
                credential=cred,
                project=s.scope.project,
            )

    def _capture_whole(self, s: Session, cred: Path, ms: int, source: str = "longmemeval") -> None:
        """The session as one observation: `role: text` paragraphs, as long as the hooks allow."""
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)[:80]
        text = "\n\n".join(f"{t.role}: {t.text}" for t in s.turns if t.text.strip())
        raw = text.encode()
        if len(raw) > hooks.TEXT_LIMIT:
            text = raw[: hooks.TEXT_LIMIT].decode("utf-8", errors="ignore")
        if not text.strip():
            return
        hooks.capture(
            text,
            source=source,
            event=f"{safe}-{ms}",
            observed_ms=ms,
            socket=self.socket,
            credential=cred,
            project=s.scope.project,
        )

    def size_bytes(self) -> int:
        assert self.root is not None
        total = 0
        for base in (self.data, self.control):
            for p in base.rglob("*"):
                if p.is_file() and not p.is_socket():
                    total += p.stat().st_size
        return total

    # --------------------------------------------------------------- the host

    def host(self, workdir: Path, scope: Scope) -> HostConfig:
        self._start_daemon()
        cred = self._credential(scope)
        installed = host_hooks.install(
            host="claude",
            scope="user",
            project=scope.project,
            cwd=Path(workdir),
            home=Path(workdir) / ".unused-home",
            socket=self.socket,
            credential=cred,
            tools="mcp",
            write=False,
            prompts=self.prompts,
        )
        bridge = [
            sys.executable,
            "-m",
            "memoryking",
            "mcp",
            "--socket",
            str(self.socket),
            "--credential",
            str(cred),
            "--project",
            scope.project,
            "--profile",
            "lean",
        ]
        mcp = {"mcpServers": {"memoryking": setup_host.mcp_entry(bridge)}}
        allowed = [f"mcp__memoryking__{t}" for t in TOOLS]
        self._scope = scope
        self.baseline = self.baseline or self._counts(scope)
        return HostConfig(mcp, installed["config"], {}, allowed, {}, "")

    def host_grok(self, workdir: Path, scope: Scope) -> HostConfig:
        """What `memoryking setup grok-build` installs, for a session whose `GROK_HOME` is the
        fresh home's `.grok` (the driver sets it): the bridge as setup's marked block in
        `config.toml` (into an empty file, the lean profile, the same bridge command and
        credential as for Claude Code), the save hooks in `hooks/memoryking.json` (Grok Build's
        shape: no prompt hook, a session-start hook that prints nothing) and the rule
        `rules/memoryking.md`, each built by the code setup calls. The tools are listed to the
        model as `memoryking__<tool>`; `allowed` is every tool the bridge lists (a call no rule
        allows ends a headless Grok Build session), in Claude Code's names, which the driver
        turns into Grok Build's permission rules."""
        self._start_daemon()
        cred = self._credential(scope)
        installed = host_hooks.install(
            host="grok",
            scope="user",
            project=scope.project,
            cwd=Path(workdir),
            home=Path(workdir) / ".unused-home",
            socket=self.socket,
            credential=cred,
            tools="mcp",
            write=False,
            prompts=self.prompts,
        )
        bridge = [
            sys.executable,
            "-m",
            "memoryking",
            "mcp",
            "--socket",
            str(self.socket),
            "--credential",
            str(cred),
            "--project",
            scope.project,
            "--profile",
            "lean",
        ]
        begin, end = setup_host.GROK_BEGIN, setup_host.GROK_END
        config = setup_host.codex_with("", setup_host.codex_block(bridge, begin, end), begin, end)
        files = {
            "~/.grok/config.toml": config,
            "~/.grok/hooks/memoryking.json": json.dumps(installed["config"], indent=2) + "\n",
            "~/.grok/rules/memoryking.md": setup_host.grok_rule(),
        }
        allowed = [f"mcp__memoryking__{t}" for t in bridge_tools(bridge)]
        self._scope = scope
        self.baseline = self.baseline or self._counts(scope)
        return HostConfig({}, {}, files, allowed, {}, "")

    def host_codex(self, workdir: Path, scope: Scope) -> HostConfig:
        """What `memoryking setup codex` installs, for a session whose `CODEX_HOME` is the fresh
        home's `.codex` (the driver sets it): the bridge as setup's marked block in `config.toml`
        (the lean profile) and the hooks in `hooks.json` (the start briefing, the prompt-time
        recall, the save after each turn, before compaction and at the end), each built by the
        code setup calls. As for the other hosts the bridge and the hooks name the run's socket
        and credential where setup names a store profile. Setup writes no instruction file."""
        self._start_daemon()
        cred = self._credential(scope)
        # `install` merges with a hooks file already at Codex's place: the driver's own
        # CODEX_HOME is never read, so nothing of the machine's own Codex reaches a run.
        own = os.environ.pop("CODEX_HOME", None)
        try:
            installed = host_hooks.install(
                host="codex",
                scope="user",
                project=scope.project,
                cwd=Path(workdir),
                home=Path(workdir) / ".unused-home",
                socket=self.socket,
                credential=cred,
                tools="mcp",
                write=False,
                prompts=self.prompts,
            )
        finally:
            if own is not None:
                os.environ["CODEX_HOME"] = own
        bridge = [sys.executable, "-m", "memoryking", "mcp", "--socket", str(self.socket)]
        bridge += ["--credential", str(cred), "--project", scope.project, "--profile", "lean"]
        files = {
            "~/.codex/config.toml": setup_host.codex_with("", setup_host.codex_block(bridge)),
            "~/.codex/hooks.json": json.dumps(installed["config"], indent=2) + "\n",
        }
        allowed = [f"mcp__memoryking__{t}" for t in bridge_tools(bridge)]
        self._scope = scope
        self.baseline = self.baseline or self._counts(scope)
        self._hook_lines = len(list(hook_log.lines(cred.parent)))
        return HostConfig({}, {}, files, allowed, {}, "")

    def settle(self, timeout: float) -> dict:
        """Wait, for at most `timeout` seconds, until the background workers that the
        after-turn and session-end hooks hand the transcript to have stored it: on Codex they
        outlive the session. Says how long that took, how many hand-overs are left, and whether
        the daemon has a semantic model loaded (it must not: `_env`)."""
        assert self.root is not None
        spool, started = self.root / "agents" / hook_spool.DIRECTORY, time.monotonic()

        def waiting() -> int:
            return sum(1 for _ in spool.glob("*.json")) if spool.is_dir() else 0

        left = waiting()
        while left and time.monotonic() - started < timeout:
            time.sleep(0.1)
            left = waiting()
        return {
            "settle_seconds": round(time.monotonic() - started, 2),
            "not_stored": left,
            "semantic_loaded": self._semantic_loaded(),
        }

    def _semantic_loaded(self) -> bool | None:
        assert self._scope is not None
        where = {"socket": self.socket, "credential": self.owner, "project": self._scope.project}
        try:
            _, token, project = hooks.connection(**where)
            status = request(self.socket, token, "status", {"project": project})
        except Exception:  # an unread state is reported; it must not lose the run
            return None
        return bool((status.get("semantic") or {}).get("loaded"))

    def hook_runs(self) -> dict:
        """The hook runs since `host_codex`, from MemoryKing's own hook log: for each hook how
        often it ran, the longest run, the characters it gave the host, and the codes of those
        that failed. The host's own output is not needed for it."""
        assert self.root is not None
        runs: dict[str, dict] = {}
        lines = list(hook_log.lines(self.root / "agents"))[self._hook_lines :]
        for line in lines:
            if not isinstance(line, dict):
                continue
            name = str(line.get("kind")) + (" (background)" if line.get("background") else "")
            seen = runs.setdefault(name, {"runs": 0, "longest_ms": 0, "chars": 0, "failed": {}})
            seen["runs"] += 1
            seen["longest_ms"] = max(seen["longest_ms"], int(line.get("ms") or 0))
            seen["chars"] += int(line.get("chars") or 0)
            if line.get("code"):
                seen["failed"][line["code"]] = seen["failed"].get(line["code"], 0) + 1
        return runs

    # ------------------------------------------------------------ T5 retrieval

    def before_retrieval(self, scope: Scope) -> dict:
        """With `via_daemon` or `semantic`: the seeding store is closed and the daemon takes over (on the
        real clock). With `semantic` the daemon loads the installed model and enables the project by
        itself; this waits until the project's index is complete and says how long it took."""
        if not (self.via_daemon or self.semantic):
            return {}
        self._stop_inprocess()
        self._start_daemon()
        if not self.semantic:
            return {}
        return self._wait_indexed(scope.project)

    def _wait_indexed(self, project: str, timeout: float = 3600.0) -> dict:
        started = time.monotonic()
        _, token, _ = hooks.connection(socket=self.socket, credential=self.owner, project=project)
        last: dict = {}
        while time.monotonic() - started < timeout:
            status = request(self.socket, token, "status", {"project": project}).get("semantic", {})
            if not status.get("loaded"):
                raise RuntimeError(
                    "the semantic channel is not available: the daemon loaded no model "
                    "(is the embeddings runtime installed and the model verified under "
                    "MEMORYKING_MODELS?)"
                )
            mine = [
                p
                for p in status.get("partitions", [])
                if p["project"] == project and p["current_model"] and p["state"] != "disabled"
            ]
            if mine:
                last = mine[0]
                if (
                    # Records the indexer may not read are withheld, not left: the index
                    # is complete when nothing is left, even below 100 percent.
                    (last["percent_indexed"] >= 100 or not last.get("records_left"))
                    and last["vectors"] > 0
                    and not last.get("passage_records_left")
                ):
                    return {
                        "index_seconds": round(time.monotonic() - started, 2),
                        "vectors": last["vectors"],
                        "model": status.get("model"),
                    }
            time.sleep(1.0)
        raise RuntimeError(
            f"the semantic index of {project} was not complete after {timeout:.0f}s: {last}"
        )

    def context_for(self, query: str, scope: Scope, budget_chars: int) -> str:
        if self.server is None:
            self._start_daemon()
        cred = self._credential(scope)
        packet = hooks.recall(
            query[:2048],
            budget=max(1, budget_chars // 3),
            text=True,
            dates=self.dates_and_counts,
            socket=self.socket,
            credential=cred,
            project=scope.project,
        )
        self.retrieval_note = (
            self._dense_note(self._receipt_diagnostics(packet, scope, cred))
            if (self.semantic or self.via_daemon)
            else {}
        )
        if self.semantic and not self.retrieval_note.get("semantic_contributed"):
            raise RuntimeError(
                "the semantic channel was not used for this briefing: "
                + json.dumps(self.retrieval_note)
            )
        return str(packet.get("text", ""))[:budget_chars]

    def _receipt_diagnostics(self, packet: dict, scope: Scope, cred: Path) -> dict:
        """The briefing's own receipt (its diagnostics hold the retrieval trace), read back through the
        socket by the credential that asked."""
        _, token, project = hooks.connection(
            socket=self.socket, credential=cred, project=scope.project
        )
        context = request(self.socket, token, "context", {"project": project})
        answer = request(
            self.socket,
            token,
            "retrieval",
            {
                "command": {
                    "version": 1,
                    "incarnation": context["incarnation"],
                    "action": "receipt",
                    "args": {"project": project, "receipt": packet["receipt"]},
                }
            },
        )
        return answer.get("diagnostics", {})

    @staticmethod
    def _dense_note(diagnostics: dict) -> dict:
        """Whether the receipt's trace shows the semantic channel and what it contributed: the stage
        `dense` with its availability (and the fusion of the two channels), or the reason it was left
        out (`no_model_loaded`, `project_not_enabled`, `query_embedding_failed`)."""
        fusion = next(
            (
                t["fusion"]
                for t in diagnostics.get("trace") or []
                if t.get("stage") == "rank" and "fusion" in t
            ),
            None,
        )
        for stage in diagnostics.get("trace") or []:
            if stage.get("stage") == "dense":
                if stage.get("availability") == "unavailable":
                    return {"semantic_contributed": False, "reason": stage.get("reason")}
                return {
                    "semantic_contributed": int(stage.get("visible_candidates") or 0) > 0
                    and bool(diagnostics.get("model_fingerprints")),
                    "availability": stage.get("availability"),
                    "visible_candidates": stage.get("visible_candidates"),
                    "eligible_vectors": stage.get("eligible_vectors"),
                    "fusion": fusion,
                }
        return {"semantic_contributed": False, "reason": "no_dense_stage_in_trace"}

    # ---------------------------------------------------------------- forget

    def forget(self, text_marker: str, scope: Scope) -> bool | None:
        """The documented path: an agent asks for a memory to be retired (`forget`), an admin
        approves it, which purges the record with its dependencies. The records are found by a
        recall and by the line search for the text, as an agent with both tools would look. Each
        search keeps a receipt whose title and request name the text it searched for; that receipt
        is the only place the store still holds it afterwards (`forget_residue` records it)."""
        self._start_daemon()
        cred = self._credential(scope)
        where = {"socket": self.socket, "credential": cred, "project": scope.project}
        removed = 0
        for _ in range(8):
            packet = hooks.recall(text_marker, budget=6000, text=True, **where)
            lines = hooks.grep([text_marker], **where)
            text = str(packet.get("text", "")) + "\n" + str(lines.get("text", ""))
            ids = sorted(set(re.findall(r"obs_[0-9a-f]{32}", text)))
            hits = [i for i in ids if self._contains(i, text_marker, scope, cred)]
            if not hits:
                break
            asker = reviewing.Reviewer(scope.project, socket=self.socket, credential=cred)
            admin = reviewing.Reviewer(scope.project, socket=self.socket, credential=self.owner)
            for obs in hits:
                asked = asker.call(
                    "retire", {"observation": obs, "note": "forget this"}, "forget-" + obs
                )
                admin.call(
                    "retire_decide",
                    {
                        "request": asked["request"],
                        "decision": "approve",
                        "reason": "approved_in_cli",
                    },
                    "approve-" + asked["request"],
                )
                removed += 1
        return removed > 0

    def _contains(self, observation: str, marker: str, scope: Scope, cred: Path) -> bool:
        _, token, project = hooks.connection(
            socket=self.socket, credential=cred, project=scope.project
        )
        context = request(self.socket, token, "context", {"project": project})
        found = request(
            self.socket,
            token,
            "inspection",
            {
                "command": {
                    "version": 1,
                    "incarnation": context["incarnation"],
                    "action": "catalog",
                    "args": {"project": project, "id": observation, "limit": 1},
                }
            },
        )["items"]
        return bool(found) and marker in json.dumps(found[0])

    # ----------------------------------------------------------------- usage

    def _counts(self, scope: Scope) -> dict:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "memoryking",
                "health",
                "--socket",
                str(self.socket),
                "--credential",
                str(self.owner),
                "--project",
                scope.project,
                "--json",
            ],
            capture_output=True,
            text=True,
            env=self._env(),
            timeout=60,
        )
        if proc.returncode != 0:
            return {}
        data = json.loads(proc.stdout)
        return {
            "observations": data["observations"]["total"],
            "briefings": data["briefings"]["total"],
            "deliveries": data["briefings"]["deliveries"],
        }

    def usage(self) -> dict:
        """Reads and writes since `host` was called: observations added (the hooks and the
        agent's own `remember`), briefings served (the start hook and `recall`) and
        deliveries."""
        if self.baseline is None or self._scope is None:
            return {}
        now = self._counts(self._scope)
        if not now:
            # The count could not be read after the session (the server busy or gone): say so,
            # rather than give every count as the baseline taken away from nothing.
            return {"unread": True}
        return {
            k: now.get(k, 0) - self.baseline.get(k, 0)
            for k in ("observations", "briefings", "deliveries")
        }


def create() -> MemoryKing:
    return MemoryKing()


def create_nohook() -> MemoryKing:
    """The variant without the prompt-time hook (what the pilot ran)."""
    system = MemoryKing()
    system.name = "memoryking-nohook"
    system.prompts = False
    return system


def create_semantic() -> MemoryKing:
    """The arm `memoryking_semantic`: as `memoryking`, retrieving through the daemon with the
    semantic channel on, as `memoryking setup` leaves a store once the model is installed."""
    system = MemoryKing()
    system.name = "memoryking_semantic"
    system.via_daemon = True
    system.semantic = True
    return system
