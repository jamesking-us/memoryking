"""Arm `memoryking_0100`: MemoryKing 0.10.0 as released on PyPI, in a virtualenv of its own
(`tools/install_systems.py memoryking-0.10.0`, default `/tmp/mk-lh-memoryking-0.10.0`), as the arm
a real Codex session uses (stage T15): what that release's `memoryking setup codex` installs.

It is `memoryking_060`'s way applied to Codex: the adapter code of `memoryking.py` runs in the
worker (`_released_worker.py`, kind `agent`) under the release's own interpreter, so the seeding,
the store, the daemon, the setup code that writes `config.toml` and `hooks.json`, the hooks and
the memory server are 0.10.0's.

This checkout can report the version 0.10.0 too. So the arm is held to the release by its code:
the digest of the installed package must be the one of the PyPI wheel (`DIGEST`), it must be
imported from the virtualenv, and before each session the driver asks the interpreter named in
every hook and in the memory server's entry which copy it runs (`_package.check_codex`)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from . import _package
from .base import HostConfig, Scope
from .memoryking_060 import MemoryKingReleased060

# `_package.digest` of the wheel's `memoryking` directory (memoryking-0.10.0-py3-none-any.whl,
# whose hash is in tools/locks/memoryking-0.10.0.lock); the tag v0.10.0 gives the same.
DIGEST = "7c0ac830c0be2b386f54b67d08351a60e7ad8a44d32aad5620630aafe9d3fdc6"


class MemoryKingReleased0100(MemoryKingReleased060):
    name = "memoryking_0100"
    expected = "0.10.0"
    install = "memoryking-0.10.0"
    variable = "LONGHAUL_MEMORYKING_0100"

    def __init__(self) -> None:
        super().__init__()
        self.held(_package.probe(str(self.venv / "bin/python"), "-I"))

    def held(self, seen: dict) -> dict:
        """`seen`, or an error when it is not the released package under this virtualenv."""
        inside = self.venv.resolve() in Path(seen["file"]).parents
        if not inside or seen["digest"] != DIGEST:
            raise _package.WrongPackage(
                f"{seen['file']} is not MemoryKing 0.10.0 as released on PyPI, installed under "
                f"{self.venv}: run `python benchmarks/longhaul/tools/install_systems.py "
                f"--force {self.install}`"
            )
        return seen

    def prepare(self, root: Path) -> None:
        super().prepare(root)
        self.held(self.package())

    def package(self) -> dict:
        """The copy the worker imported."""
        return self._call(op="package")

    def host_codex(self, workdir: Path, scope: Scope) -> HostConfig:
        return HostConfig(
            **self._call(op="host_codex", workdir=str(workdir), scope=dataclasses.asdict(scope))
        )

    def settle(self, timeout: float) -> dict:
        return self._call(op="settle", timeout=timeout)

    def hook_runs(self) -> dict:
        return self._call(op="hook_runs")


def create() -> MemoryKingReleased0100:
    return MemoryKingReleased0100()
