"""The argument parser of MemoryKing's commands."""

from __future__ import annotations

import argparse
from typing import Any


class Parser(argparse.ArgumentParser):
    """An `ArgumentParser` that takes options by their whole name only, in every subcommand too
    (subparsers are made of their parent's class). With abbreviations, `--proj` is `--project`
    until a later release adds `--projection`, and then a script that worked is refused."""

    def __init__(self, *args: Any, **options: Any):
        options.setdefault("allow_abbrev", False)
        super().__init__(*args, **options)
