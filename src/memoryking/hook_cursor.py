"""Where a save hook stopped in a session's transcript, so the next run takes up from there.

The save hooks capture everything a session said since their last capture of it. Their last
capture is a small file per (host, session), the cursor: how many bytes of the transcript are
done, a fingerprint of the bytes just before that point, and a fingerprint of the last few
turns. A hook that finds the file shorter than the cursor, or other bytes before it, knows the
transcript was rewritten (a compaction that rewrote the file, a replaced file) and finds its place
again by the turns it last captured, so a rewrite does not store a session twice.

The cursor is an optimisation, never the truth. Every part a hook stores has a key made of the
session, the byte where the part starts and its text, so storing a part twice (a hook run again
by the host, two hooks racing after the lock timed out, a cursor lost) is a replay in the store,
not a second record. Without a cursor (an unwritable directory) the hook captures the newest
window of the transcript, as the hooks did before, and says so.

It also holds where the user's turns not yet in a record of their own begin (`users`): the
after-turn hook stores the conversation and leaves that record to the next hook that ends a
stretch of the session. A cursor without it (written before the after-turn hook) reads as one
whose user's turns are recorded up to its offset.

The file holds offsets and hashes, never transcript text. It lives next to the profile's
credential when there is one (the same private directory the daemon uses), and otherwise in the
user's state directory; the Windows hooks, whose store is behind a relay, keep theirs on the
machine that has the transcript.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

DIRECTORY = "hook-cursors"
ANCHOR_BYTES = 256  # the bytes before the cursor that must still be the same
TAIL_TURNS = 4  # turns whose fingerprints find the place again after a rewrite
LOCK_WAIT = 3.0  # seconds a hook waits for another hook of the same session
LOCK_STALE = 120.0  # seconds after which a lock left behind is ignored
KEEP_DAYS = 90  # cursors not touched for this long are removed
VERSION = 1


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def session_key(host: str, session: str, transcript: str | None) -> str | None:
    """The name of a session's cursor, or None when nothing identifies it."""
    ident = session.strip() or (str(Path(transcript).resolve()) if transcript else "")
    if not ident:
        return None
    return hashlib.sha256(f"{host}\n{ident}".encode()).hexdigest()[:32]


def directory(credential: Any = None, environ: dict[str, str] | None = None) -> Path | None:
    """Where cursors are kept: beside the credential file, else the user's state directory."""
    env = os.environ if environ is None else environ
    try:
        if isinstance(credential, Path) and credential.parent.is_dir():
            return credential.parent / DIRECTORY
        base = env.get("LOCALAPPDATA")
        if base:
            return Path(base) / "MemoryKing" / DIRECTORY
        state = env.get("XDG_STATE_HOME")
        return (
            (Path(state) if state else Path.home() / ".local" / "state") / "memoryking" / DIRECTORY
        )
    except (OSError, RuntimeError):
        return None


def anchor_of(path: Path, offset: int) -> str | None:
    """A fingerprint of the bytes just before `offset`, or None when the file cannot be read
    that far."""
    if offset <= 0:
        return ""
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, offset - ANCHOR_BYTES))
            data = handle.read(min(ANCHOR_BYTES, offset))
    except OSError:
        return None
    if len(data) != min(ANCHOR_BYTES, offset):
        return None
    return hashlib.sha256(data).hexdigest()[:16]


class Cursor:
    """One session's cursor: `load` it, `advance` it, `release` the lock when done."""

    def __init__(self, where: Path | None, key: str | None) -> None:
        self.where = where
        self.key = key
        self.state: dict[str, Any] = {}
        # Where the user's turns not yet in a record of the user's own turns begin: the
        # after-turn hook stores the conversation and leaves that record to the next save hook
        # that ends a stretch (before a compaction, at the session end).
        self.users: int | None = None
        self.usable = where is not None and key is not None
        if self.usable:
            try:
                assert where is not None
                where.mkdir(mode=0o700, parents=True, exist_ok=True)
            except OSError:
                self.usable = False

    @property
    def file(self) -> Path:
        assert self.where is not None
        return self.where / f"{self.key}.json"

    @property
    def lock_file(self) -> Path:
        assert self.where is not None
        return self.where / f"{self.key}.lock"

    @contextlib.contextmanager
    def lock(self, wait: float | None = None) -> Iterator[bool]:
        """Hold the session's lock (yields True), or yield False after `wait` seconds of
        another hook holding it: the caller then goes on, trusting the store's replay of the
        same parts, rather than lose what the session said."""
        if not self.usable:
            yield False
            return
        deadline = time.monotonic() + (LOCK_WAIT if wait is None else wait)
        held = False
        while True:
            try:
                fd = os.open(self.lock_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                held = True
                break
            except FileExistsError:
                try:
                    if time.time() - self.lock_file.stat().st_mtime > LOCK_STALE:
                        self.lock_file.unlink(missing_ok=True)
                        continue
                except OSError:
                    continue
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            except OSError:
                break
        try:
            yield held
        finally:
            if held:
                with contextlib.suppress(OSError):
                    self.lock_file.unlink()

    def load(self) -> dict[str, Any]:
        """The saved state, or an empty one when there is none or it cannot be read."""
        self.state, self.users = {}, None
        if not self.usable:
            return self.state
        try:
            body = json.loads(self.file.read_text("utf-8"))
        except (OSError, ValueError):
            return self.state
        if (
            isinstance(body, dict)
            and body.get("v") == VERSION
            and isinstance(body.get("offset"), int)
            and not isinstance(body["offset"], bool)
            and body["offset"] >= 0
            and isinstance(body.get("anchor"), str)
            and isinstance(body.get("tail"), list)
            and all(isinstance(t, str) for t in body["tail"])
        ):
            self.state = body
            users = body.get("users")
            if isinstance(users, int) and not isinstance(users, bool) and 0 <= users:
                self.users = users
        return self.state

    def advance(self, path: Path, offset: int, tail: list[str], parts: int) -> bool:
        """Record that the transcript is done up to `offset`; False when it could not be
        written (the next run then starts from the newest window)."""
        if not self.usable:
            return False
        anchor = anchor_of(path, offset)
        if anchor is None:
            return False
        body = {
            "v": VERSION,
            "offset": offset,
            "anchor": anchor,
            "tail": tail[-TAIL_TURNS:],
            "parts": int(self.state.get("parts", 0)) + parts,
            "at": int(time.time()),
        }
        if self.users is not None:
            body["users"] = min(self.users, offset)
        if not self._write(body):
            return False
        self.state = body
        return True

    def _write(self, body: dict[str, Any]) -> bool:
        temporary = self.file.with_name(f".{self.key}.{os.getpid()}.tmp")
        try:
            temporary.write_text(json.dumps(body), "utf-8")
            os.replace(temporary, self.file)
        except OSError:
            with contextlib.suppress(OSError):
                temporary.unlink()
            return False
        return True

    def mark_users(self, offset: int) -> bool:
        """Record that the user's turns up to `offset` are in a record of their own. Called
        after that record is stored, under the session's lock; never moves the mark back."""
        if not self.usable:
            return False
        with self.lock() as held:
            if not held:
                return False
            state = dict(self.load())
            if not state:
                return False
            state["users"] = min(max(self.users or 0, offset), int(state["offset"]))
            if not self._write(state):
                return False
            self.state, self.users = state, state["users"]
        return True

    def prune(self) -> None:
        """Remove cursors (and locks) of sessions untouched for `KEEP_DAYS`."""
        if not self.usable:
            return
        assert self.where is not None
        cutoff = time.time() - KEEP_DAYS * 86_400
        try:
            for entry in os.scandir(self.where):
                if (
                    entry.name.endswith((".json", ".lock", ".tmp"))
                    and entry.stat().st_mtime < cutoff
                ):
                    with contextlib.suppress(OSError):
                        os.unlink(entry.path)
        except OSError:
            return
