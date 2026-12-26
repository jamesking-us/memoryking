"""Collect the command lines each release's setup writes into a host's files.

A host file keeps the hook and MCP bridge commands the release that wrote it used, until
setup is run again, so later releases must accept them. This runs each tagged release's own
`setup` (as a dry run: nothing is stored, started or written) and `hooks install --print`,
and records every command line with its tag in
`tests/fixtures/compatibility/host_commands.json`, which `tests/test_compatibility.py`
parses with the current code.

    python tools/host_commands.py v0.10.0    # add (or renew) one release, after tagging it
    python tools/host_commands.py            # every release from 0.1.0a1 on (minutes)
    python tools/host_commands.py --check    # compare with the committed file

Needs the repository's tags.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/compatibility/host_commands.json"
PYTHON = "/opt/memoryking/bin/python"
WINDOWS_PYTHON = "C:/Python312/python.exe"

# Releases before 0.2.0 had no `setup`: their guide told the reader to write these bridge
# lines by hand (docs/agent-guide.md of each tag; paths filled in).
BY_HAND = ("v0.1.0a1", "v0.1.0a2", "v0.1.0a3", "v0.1.0")
HAND_WRITTEN = [
    PYTHON,
    "-m",
    "memoryking.adapters.stdio",
    "--socket",
    "/srv/store/service.sock",
    "--credential",
    "/srv/control/agent.credential",
    "--project",
    "demo",
]

PROJECT = ["--project", "demo"]
EXTRAS = [*PROJECT, "--task", "retry-fix", "--binding", "environment=prod"]
SETUPS: tuple[list[str], ...] = (
    PROJECT,
    [],
    EXTRAS,
    [*PROJECT, "--no-user-preferences"],
    [*PROJECT, "--no-prompt-hook"],
    [*PROJECT, "--no-turn-hook"],
    [*PROJECT, "--scope", "project"],
    ["--scope", "project"],
)
INSTALL = ["--host", "claude", *PROJECT]
CONNECTION = ["--socket", "/srv/store/service.sock", "--credential", "/srv/control/a.credential"]
INSTALLS: tuple[list[str], ...] = (
    [*INSTALL, *CONNECTION, "--task", "retry-fix", "--query", "open work on retries"],
    [*INSTALL, *CONNECTION, "--tools", "cli", "--binding", "environment=prod"],
    ["--host", "codex", *PROJECT, *CONNECTION],
    ["--host", "grok", *PROJECT, *CONNECTION],
)

# Runs inside a release's own code. Prints one JSON object: the bridge and hook commands of
# one run, or the options that release does not have.
PROBE = r"""
import contextlib, io, json, sys
from unittest import mock
mode, words = sys.argv[1], sys.argv[2:]
bridge, hooks = [], []

def collect(config):
    for groups in (config.get("hooks") or {}).values():
        for group in groups:
            for hook in group["hooks"]:
                args = hook.get("args")
                hooks.append([hook["command"], *args] if args else hook["command"])

out, err = io.StringIO(), io.StringIO()
from memoryking import __main__ as cli
patches = []
if mode != "install":
    from memoryking import setup_host
    register, write = setup_host.register, setup_host.Files.write
    def seen(args, files, home, command, *rest):
        bridge.append(list(command))
        return register(args, files, home, command, *rest)
    def wrote(self, path, text):
        if str(path).endswith(".json") and '"hooks"' in text:
            collect(json.loads(text))
        return write(self, path, text)
    patches += [mock.patch.object(setup_host, "register", seen),
                mock.patch.object(setup_host.Files, "write", wrote)]
if mode.startswith("windows"):
    from memoryking import setup_windows
    from memoryking.adapters import platform_support
    def installed(kind, name, args, say):
        say["install"] = "installed"
    def stored(kind, name, args, say, *key):
        say["store"] = "created"
        if len(key) > 1:  # since 0.10.0: also what this side has, and the reply as it came
            return {"agent_profile": "default-agent", "project": args.project}
        if key:
            return "default-agent", args.project
        return "default-agent"
    version = (99, 0, 0) if mode == "windows-exec" else None
    patches += [
        mock.patch.object(platform_support, "LOCAL_STORE_SUPPORTED", False),
        mock.patch.object(platform_support, "shell_program_path", lambda path: path),
        mock.patch.object(setup_windows, "choose", lambda wanted: ("wsl", "Ubuntu", [])),
        mock.patch.object(setup_windows, "install", installed),
        mock.patch.object(setup_windows, "store", stored),
        mock.patch.object(setup_host, "summary", lambda *args: None),
        mock.patch.object(setup_windows, "claude_version", lambda: version),
        mock.patch.object(sys, "executable", "C:/Python312/python.exe"),
    ]
    if hasattr(setup_windows, "folders"):
        patches.append(mock.patch.object(
            setup_windows.folders, "session_key", lambda cwd: "c:\\src\\app"))
command = ["hooks", "install"] if mode == "install" else ["setup"]
sys.argv = ["memoryking", *command, *words, "--print" if mode == "install" else "--dry-run"]
code = 0
with contextlib.ExitStack() as stack:
    for patch in patches:
        stack.enter_context(patch)
    stack.enter_context(contextlib.redirect_stdout(out))
    stack.enter_context(contextlib.redirect_stderr(err))
    try:
        code = cli.main()
    except SystemExit as exc:
        code = exc.code
if mode == "install" and code == 0:
    collect(json.loads(out.getvalue()))
print(json.dumps({"code": code, "error": err.getvalue(), "bridge": bridge, "hook": hooks}))
"""


def releases() -> list[str]:
    listed = subprocess.run(
        ["git", "tag", "--list", "v*", "--sort=creatordate"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return sorted(listed.stdout.split(), key=order)


def order(tag: str) -> tuple[Any, ...]:
    found = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?", tag)
    if found is None:
        raise SystemExit(f"not a release tag: {tag}")
    major, minor, patch, stage, number = found.groups()
    return int(major), int(minor), int(patch), stage or "z", int(number or 0)


def runs(source: Path) -> list[tuple[str, list[str]]]:
    planned = []
    if (source / "memoryking/setup_host.py").exists():
        for host in ("claude-code", "codex", "grok-build", "generic"):
            planned += [("setup", [host, *words]) for words in SETUPS]
            planned += [("setup-off-path", [host, *words]) for words in (PROJECT, EXTRAS)]
        for mode in ("windows", "windows-exec"):
            planned += [(mode, ["claude-code", *words]) for words in SETUPS]
    if (source / "memoryking/host_hooks.py").exists():
        planned += [("install", words) for words in INSTALLS]
    return planned


# How a release refuses a run it does not support yet; anything else is a failure here.
NOT_YET = (
    "invalid choice",
    "unrecognized arguments",
    "the following arguments are required: --project",
    "per_folder_unsupported",
    "project_required",
)


def probe(source: Path, home: Path, mode: str, words: list[str]) -> dict[str, Any]:
    """One run of the code in `source`: its exit code, error, bridge and hook commands."""
    # The launcher is the bare `memoryking` where that is on PATH, else this Python.
    on_path = [] if mode == "setup-off-path" else [str(Path(sys.executable).parent)]
    done = subprocess.run(
        [sys.executable, "-c", PROBE, mode, *words, *(["--no-semantic"] * (mode != "install"))],
        cwd=home,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            "PATH": os.pathsep.join([*on_path, "/usr/bin", "/bin"]),
            "HOME": str(home),
            "PYTHONPATH": str(source),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )
    if done.returncode:
        raise SystemExit(f"{mode} {words}: {done.stderr[-2000:]}")
    return json.loads(done.stdout.splitlines()[-1])


def collect(tag: str, work: Path) -> dict[str, Any]:
    archive = subprocess.run(
        ["git", "archive", tag, "src"], cwd=ROOT, capture_output=True, check=True
    )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(work, filter="data")
    source = work / "src"
    home = work / "home"
    home.mkdir()
    found: dict[str, list[Any]] = {"bridge": [], "hook": []}
    if tag in BY_HAND:
        found["bridge"] += [HAND_WRITTEN, [*HAND_WRITTEN, "--profile", "lean"]]
    for mode, words in runs(source):
        reply = probe(source, home, mode, words)
        if reply["code"]:
            if not any(reason in reply["error"] for reason in NOT_YET):
                raise SystemExit(f"{tag} {mode} {words}: {reply['error'][-2000:]}")
            continue
        for kind in ("bridge", "hook"):
            for line in reply[kind]:
                line = json.loads(json.dumps(line).replace(sys.executable, PYTHON))
                if line not in found[kind]:
                    found[kind].append(line)
    return found


def load() -> dict[tuple[str, str], list[str]]:
    """Each committed command (its kind and its JSON) with the releases that wrote it."""
    if not FIXTURE.exists():
        return {}
    items = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return {(item["kind"], json.dumps(item["command"])): item["releases"] for item in items}


def render(known: dict[tuple[str, str], list[str]]) -> str:
    """One command a line: a string as a host's shell reads it, or a list of words."""
    lines = [
        f'{{"kind": "{kind}", "command": {command}, "releases": {json.dumps(tags)}}}'
        for (kind, command), tags in known.items()
    ]
    return "[\n" + ",\n".join(lines) + "\n]\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("tags", nargs="*", help="Only these releases, such as v0.9.0; default all")
    parser.add_argument("--check", action="store_true", help="Compare; write nothing")
    args = parser.parse_args()
    tags = sorted(args.tags, key=order) or releases()
    known = {key: [t for t in was if t not in tags] for key, was in load().items()}
    for tag in tags:
        with tempfile.TemporaryDirectory(prefix="mk-host-") as work:
            found = collect(tag, Path(work))
        for kind, lines in found.items():
            for line in lines:
                was = known.setdefault((kind, json.dumps(line)), [])
                was[:] = sorted([*was, tag], key=order)
        print(f"{tag}: {len(found['bridge'])} bridge, {len(found['hook'])} hook", flush=True)
    text = render({key: was for key, was in known.items() if was})
    if args.check:
        same = FIXTURE.exists() and FIXTURE.read_text(encoding="utf-8") == text
        print("host commands match" if same else "host commands drift; run tools/host_commands.py")
        return 0 if same else 1
    FIXTURE.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
