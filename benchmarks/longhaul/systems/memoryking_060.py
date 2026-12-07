"""Arm `memoryking_060`: MemoryKing 0.6.0 as released on PyPI, in a virtualenv of its own
(`tools/install_systems.py memoryking-0.6.0`, default `/tmp/mk-lh-memoryking-0.6.0`), as the arm a
real agent session uses (stage T9): what that release's `memoryking setup claude-code` installs.

It is the `memoryking` arm run by the released package instead of this checkout: the adapter code of
`memoryking.py` runs in the worker of the 0.2.0 arm (`_released_worker.py`, kind `agent`) under the
release's own interpreter, which refuses to go on unless it imports 0.6.0 from that virtualenv. So
the seeding (the release's own session-end hook on a transcript of each session, `ingest = "hook"`),
the store, the daemon the agent talks to, the hooks and the lean MCP bridge that the host runs (their
commands name that interpreter) and the credential are 0.6.0's; the harness gives both arms the same
transcripts, dates, projects, agents and options. Keyword search, as in every agent stage. The version
is checked by `--version` when the arm is created, by the worker before it imports anything of the
harness, and by the version the library reports in the worker."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from .base import HostConfig, Scope
from .memoryking_020 import MemoryKingReleased

EXPECTED = "0.6.0"


class MemoryKingReleased060(MemoryKingReleased):
    name = "memoryking_060"
    ingest = "hook"
    kind = "agent"
    expected = EXPECTED
    install = "memoryking-0.6.0"
    variable = "LONGHAUL_MEMORYKING_060"

    def host(self, workdir: Path, scope: Scope) -> HostConfig:
        return HostConfig(
            **self._call(op="host", workdir=str(workdir), scope=dataclasses.asdict(scope))
        )

    def usage(self) -> dict:
        return self._call(op="usage")

    def forget(self, text_marker: str, scope: Scope) -> bool | None:
        done = self._call(op="forget", marker=text_marker, scope=dataclasses.asdict(scope))
        return done["removed"]


def create() -> MemoryKingReleased060:
    return MemoryKingReleased060()
