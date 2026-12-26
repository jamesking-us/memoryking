"""How long each hook took and whether it failed, kept for `memoryking report`.

A host shows little of a hook that is slow or fails, and a hook never fails its host, so a
memory that quietly gets nothing looks like one that works. Each run of a hook adds one line to
`hook-log` in the profile's private control directory: when it ran, which hook and host it was,
how long it took, how many characters it gave the host, and the code it failed with, if it did.
Nothing else is written: no session, prompt, folder, project or text.

The file is cut over to `hook-log.old` at `LIMIT` bytes, so the two hold some thousands of runs.
Writing never fails the hook and never waits: a line that cannot be written is not. A hook
through a relay (Windows), or one whose profile cannot be found, has no control directory here
and leaves no line.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from memoryking.adapters import platform_support

FILE = "hook-log"
OLD = "hook-log.old"
LIMIT = 262_144
MAX_LINE = 1_000

_run: dict[str, Any] = {}


def note(args: Any = None, *, code: str | None = None, chars: int | None = None) -> None:
    """Remember what this process's hook run is and how it went; `finish` writes it."""
    if args is not None:
        _run["args"] = args
    if code is not None:
        _run["code"] = code
    if chars is not None:
        _run["chars"] = chars


def finish(started: float) -> None:
    """Write the line of the run noted since `started` (a `time.monotonic()`), if there is one."""
    run = dict(_run)
    _run.clear()
    args = run.get("args")
    credential = getattr(args, "credential", None)
    if (
        not platform_support.LOCAL_STORE_SUPPORTED
        or not isinstance(credential, Path)
        or getattr(args, "relay", None)
    ):
        return
    line = {
        "at": int(time.time() * 1000),
        "kind": getattr(args, "kind", None),
        "host": getattr(args, "host", None),
        "ms": int((time.monotonic() - started) * 1000),
        "chars": int(run.get("chars", 0)),
        "code": run.get("code"),
        "background": bool(getattr(args, "spool", None)),
    }
    try:
        append(credential.parent, json.dumps(line, sort_keys=True) + "\n")
    except (OSError, ValueError):
        pass


def append(control: Path, line: str) -> None:
    if sys.platform == "win32":  # no control directory there; this also tells the type checker
        return
    path = control / FILE
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags, 0o600)
    try:
        os.write(fd, line.encode())  # one write, so lines of hooks that run at once stay whole
        full = os.fstat(fd).st_size >= LIMIT
    finally:
        os.close(fd)
    if full:
        os.replace(path, control / OLD)


def lines(control: Path) -> Iterator[Any]:
    """Each line of the log as parsed JSON, oldest first; None for one that is not JSON."""
    for name in (OLD, FILE):
        try:
            handle = platform_support.open_directory_nofollow(control)
        except OSError:
            return
        try:
            fd = platform_support.open_regular_nofollow(name, dir_fd=handle)
        except OSError:
            continue
        finally:
            os.close(handle)
        with os.fdopen(fd, "rb") as stream:
            for raw in stream.read(2 * LIMIT + MAX_LINE).splitlines():
                try:
                    yield json.loads(raw)
                except ValueError:
                    yield None
