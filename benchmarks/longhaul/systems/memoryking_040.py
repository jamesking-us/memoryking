"""Arm `memoryking_040`: MemoryKing 0.4.0 as released on PyPI, in a virtualenv of its own
(`tools/install_systems.py memoryking-0.4.0`, default `/tmp/mk-lh-memoryking-0.4.0`), fed by its own save
hook (`ingest = "hooksave"`: 0.4.0's `host_hooks.save` on a transcript of each session) and asked exactly as `memoryking_hooks` is.

It is the arm of `memoryking_020.py` with another release: the same worker, the same checks (the
version is checked by `--version` when the arm is created, by the worker before it imports anything
of the harness, and by the version the library reports in the worker; another one stops the arm),
the same adapter code behind it. It runs none of this checkout's product code."""

from __future__ import annotations

from .memoryking_020 import MemoryKingReleased

EXPECTED = "0.4.0"


class MemoryKingReleased040(MemoryKingReleased):
    name = "memoryking_040"
    ingest = "hooksave"
    fixed_ingest = (
        True  # `t5-run` leaves the way of feeding as declared (it sets "turns" otherwise)
    )
    expected = EXPECTED
    install = "memoryking-0.4.0"
    variable = "LONGHAUL_MEMORYKING_040"


def create() -> MemoryKingReleased040:
    return MemoryKingReleased040()
