"""Which copy of MemoryKing a command runs.

A checkout and a release can report the same version (this repository says `0.10.0` until the next
one is cut), so a version cannot tell two arms apart. What can: where Python imports `memoryking`
from, and a digest of the files there. `run --host codex` asks every command an arm writes into
Codex's settings for both, in the session's own environment and directory, before the session.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import tomllib
from pathlib import Path

PROBE = (
    "import json, sqlite3, sys, memoryking; print(json.dumps({'file': memoryking.__file__, "
    "'version': memoryking.__version__, 'python': sys.version.split()[0], "
    "'sqlite': sqlite3.sqlite_version}))"
)


class WrongPackage(RuntimeError):
    """A command of an arm would run another copy of MemoryKing than the arm is named for."""


def digest(directory: Path) -> str:
    """SHA-256 over the names and contents of a package's files, without what Python compiles."""
    total = hashlib.sha256()
    for path in sorted(Path(directory).rglob("*"), key=lambda p: p.relative_to(directory).parts):
        if path.is_file() and "__pycache__" not in path.parts:
            name = path.relative_to(directory).as_posix().encode()
            body = hashlib.sha256(path.read_bytes()).hexdigest().encode()
            total.update(name + b"\0" + body + b"\n")
    return total.hexdigest()


def here() -> dict:
    """The copy this process imported."""
    import memoryking

    file = Path(memoryking.__file__).resolve()
    return {"version": memoryking.__version__, "file": str(file), "digest": digest(file.parent)}


def probe(python: str, *options: str, env: dict | None = None, cwd: Path | None = None) -> dict:
    """The copy that `python -m memoryking` runs with this environment and directory. `-c` puts
    the directory first on the import path, as `-m` does."""
    done = subprocess.run(
        [python, *options, "-c", PROBE],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=cwd,
    )
    if done.returncode != 0:
        raise WrongPackage(f"{python} imports no memoryking: {done.stderr.strip()[-200:]}")
    seen = json.loads(done.stdout)
    seen["file"] = str(Path(seen["file"]).resolve())
    return {**seen, "digest": digest(Path(seen["file"]).parent)}


def codex_commands(files: dict[str, str]) -> list[tuple[str, list[str]]]:
    """(name, command) of every program the arm's Codex settings start: the memory server in
    `config.toml` and each hook in `hooks.json`."""
    found = []
    config = tomllib.loads(files.get("~/.codex/config.toml", ""))
    for name, entry in config.get("mcp_servers", {}).items():
        found.append((f"server {name}", [entry["command"], *entry.get("args", [])]))
    for event, groups in (
        json.loads(files.get("~/.codex/hooks.json", "{}")).get("hooks", {}).items()
    ):
        for group in groups:
            found += [(f"hook {event}", shlex.split(hook["command"])) for hook in group["hooks"]]
    return found


def check_codex(files: dict[str, str], want: dict, env: dict, cwd: Path) -> dict:
    """Refuse the run unless every command in the arm's settings starts MemoryKing with one
    interpreter, and that interpreter imports the copy `want` names (`file` and `digest`). Returns
    what the record keeps: no path."""
    commands = codex_commands(files)
    kinds = {name.split()[0] for name, _ in commands}
    if kinds != {"server", "hook"}:
        raise WrongPackage(f"the arm's Codex settings hold {sorted(kinds) or 'no command'}")
    for name, words in commands:
        if len(words) < 3 or words[1] != "-m" or words[2].split(".")[0] != "memoryking":
            raise WrongPackage(f"{name} does not start `python -m memoryking`: {words[:3]}")
    seen = {}
    for python in {words[0] for _, words in commands}:
        seen = probe(python, env=env, cwd=cwd)
        for key in ("file", "digest"):
            if seen[key] != want[key]:
                raise WrongPackage(
                    f"{python} would run MemoryKing from {seen['file']}, not the arm's copy at "
                    f"{want['file']}"
                )
    return {
        "version": seen["version"],
        "digest": seen["digest"],
        "python": seen["python"],
        "sqlite": seen["sqlite"],
        "commands": len(commands),
    }
