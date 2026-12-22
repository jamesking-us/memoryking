"""Where Claude Code records its MCP servers, and what `memoryking setup claude-code` does with a
MemoryKing entry found there (`setup_existing` does the same for a host with one config file).

What is relied on, from Claude Code's documentation as read on 2026-12-22 (its pages "Connect
Claude Code to tools via MCP", sections on installation scopes and variable expansion, "Explore
the .claude directory" and "Environment variables"):

* *user* scope: the top-level `mcpServers` of `~/.claude.json` (`%USERPROFILE%` on Windows);
* *local* scope, where `claude mcp add` puts a server when no scope is given: `mcpServers` under
  `projects.<the project's path>` in the same file;
* *project* scope: `mcpServers` in the project's `.mcp.json`;
* for one name, local comes before project and project before user, and entries are not merged;
* `CLAUDE_CONFIG_DIR` moves `.claude.json` into that directory;
* `${VAR}` and `${VAR:-default}` are expanded in a server's command, arguments and environment.

Not documented, seen with Claude Code 2.1.356 on Linux: the path of a local entry is the root of
the repository (the main one for a linked worktree), or the directory itself outside one;
`.mcp.json` is looked for in the working directory and then in each directory above it, the
nearest that names the server winning; a `.mcp.json` server the user has not approved gives way to
a user one. `claude mcp get` and `claude mcp list` have no machine-readable output and start the
servers they report, so setup does not use them: it reads the files, never writes them, and says so
when one is not in the shape above. Servers from plugins, connectors and an organization's managed
configuration are not looked at.

On Windows the entry is there and the store is not, so reading and choosing happen on Windows and
what was found crosses to the store side (`encode`), which resolves it exactly as on POSIX.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shlex
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from memoryking import folders, profiles, setup_existing
from memoryking.domain.local import LocalError

NAME = "memoryking"
FILE_LIMIT = 64_000_000  # Claude Code keeps more than MCP servers in this file
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
SHELLS = {"sh", "bash", "dash", "zsh"}


@dataclass
class Entry:
    """One MemoryKing server Claude Code has, as the bridge options it starts with."""

    scope: str  # local, project or user
    path: str  # the file it is in
    folder: str | None  # local scope: the folder it is for, as a session key
    args: list[str]  # after the bridge's own command
    env: dict[str, str] = field(default_factory=dict)
    ours: bool = False  # in the form setup registers
    backend: str | None = None  # Windows: the store side it reaches
    command: list[str] = field(default_factory=list)  # as written, to compare; not sent on

    @property
    def place(self) -> str:
        where = f", for {self.folder}" if self.scope == "local" else ""
        return f"{self.path} ({self.scope} scope{where})"

    @property
    def options(self) -> argparse.Namespace:
        found = setup_existing.bridge_options(NAME, ["mcp", *self.args])
        if found is None:
            raise LocalError("existing_entry_unresolved", detail={"entry": self.place})
        return found


@dataclass
class Found:
    """Claude Code's MemoryKing entries: those a session in this folder could use, the user's,
    and those of other folders; and what could not be read, in words."""

    here: list[Entry] = field(default_factory=list)  # local, then project
    user: Entry | None = None
    others: list[Entry] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    folder: str | None = None  # this session's folder, as its key


def config_file(home: Path) -> Path:
    chosen = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return (Path(chosen) if chosen else home) / ".claude.json"


def _expand(text: str, environ: Mapping[str, str]) -> str:
    def value(match: re.Match[str]) -> str:
        name, default = match.groups()
        return environ.get(name, match.group(0) if default is None else default)

    return VARIABLE.sub(value, text)


def _load(path: Path, unread: list[str]) -> dict[str, Any]:
    """The file's object; {} when there is none, and a line in `unread` when it is not one."""
    if not path.exists():
        return {}
    try:
        if path.stat().st_size > FILE_LIMIT:
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        return data
    unread.append(f"{path} could not be read as JSON")
    return {}


def _server(data: Any, where: str, unread: list[str]) -> dict[str, Any] | None:
    servers = data.get("mcpServers") if isinstance(data, dict) else data
    if servers is None:
        return None
    if not isinstance(servers, dict):
        unread.append(f"the MCP servers of {where} are not in the documented form")
        return None
    table = servers.get(NAME)
    if table is None or isinstance(table, dict):
        return table
    unread.append(f"the {NAME} entry of {where} is not in the documented form")
    return None


def far_side(command: str, args: list[str]) -> tuple[str, list[str]] | None:
    """(back end, the command run there) of a server registered on Windows as `wsl.exe ...` or
    `docker exec ...`; None for any other command, or one that names another user."""
    program = PureWindowsPath(command).name.lower().removesuffix(".exe")
    rest = list(args)
    if program == "wsl":
        distro = ""
        while rest and rest[0].startswith("-"):
            word = rest.pop(0)
            if word in ("--", "--exec", "-e"):
                break
            if word in ("-d", "--distribution") and rest:
                distro = rest.pop(0)
            elif word == "--cd" and rest:
                rest.pop(0)
            else:
                return None
        return (f"wsl:{distro}" if distro else "wsl"), rest
    if program == "docker" and rest[:1] == ["exec"]:
        rest.pop(0)
        while rest and rest[0].startswith("-"):
            if rest.pop(0) not in ("-i", "-t", "-it", "-ti", "--interactive", "--tty"):
                return None
        return (f"docker:{rest[0]}", rest[1:]) if rest else None
    return None


def _bridge(words: list[str]) -> argparse.Namespace | None:
    """The bridge options in a command, also when a shell is given it as one string."""
    if not words:
        return None
    found = setup_existing.bridge_options(words[0], words[1:])
    if (
        found is None
        and Path(words[0]).name in SHELLS
        and len(words) == 3
        and re.fullmatch(r"-[a-z]*c", words[1])
    ):
        try:
            inner = shlex.split(words[2])
        except ValueError:
            return None
        inner = inner[1:] if inner[:1] == ["exec"] else inner
        found = setup_existing.bridge_options(inner[0], inner[1:]) if inner else None
    return found


def _words(options: argparse.Namespace, profile: str | None) -> list[str]:
    """The options that say which store, credential and project, as arguments again."""
    words: list[str] = []
    for flag, value in (
        ("--store-profile", profile),
        ("--socket", options.socket),
        ("--credential", options.credential),
        ("--project", options.project),
    ):
        if value is not None:
            words += [flag, value]
    return [*words, *(["--per-folder"] if options.per_folder else [])]


def _entry(
    scope: str,
    path: Path,
    folder: str | None,
    table: dict[str, Any],
    windows: bool,
    unread: list[str],
) -> Entry | None:
    """The table as an `Entry`; None, with the reason in `unread`, when setup cannot follow it."""
    command, args, env = table.get("command"), table.get("args", []), table.get("env") or {}
    blank = Entry(scope, str(path), folder, [])
    if not isinstance(command, str) or not isinstance(args, list) or not isinstance(env, dict):
        unread.append(f"the {NAME} entry in {blank.place} does not start a local command")
        return None
    words = [_expand(str(word), os.environ) for word in (command, *args)]
    env = {str(k): _expand(str(v), os.environ) for k, v in env.items()}
    kept = {k: v for k, v in env.items() if k in ("MEMORYKING_PROFILE", "MEMORYKING_CONFIG")}
    backend: str | None = None
    if windows and (there := far_side(words[0], words[1:])) is not None:
        backend, inner = there
        options, kept = _bridge(inner), {}  # its environment does not cross
    else:
        inner, options = words, _bridge(words)
    if options is None:
        unread.append(f"the {NAME} entry in {blank.place} is not a command setup knows")
        return None
    profile = options.store_profile
    relay = options.relay or env.get("MEMORYKING_RELAY")
    if windows and backend is None:
        if not relay:
            unread.append(f"the {NAME} entry in {blank.place} names no store side")
            return None
        backend = relay
        profile, kept = options.relay_profile or env.get("MEMORYKING_RELAY_PROFILE"), {}
    elif relay or options.relay_profile:
        unread.append(f"the {NAME} entry in {blank.place} reaches its store through a relay")
        return None
    after = _words(options, profile)
    if any("${" in word for word in after):
        raise LocalError(
            "existing_entry_unresolved", detail={"entry": blank.place, "variable": "not set"}
        )
    ours = profile is not None and not options.socket and not options.credential and "mcp" in inner
    return Entry(scope, str(path), folder, after, kept, ours, backend, words)


def _key(path: str) -> str | None:
    """A folder as Claude Code names it in its file, as a session key (`folders.session_key`)."""
    try:
        return folders.windows_key(path) if folders.WINDOWS else os.path.realpath(path)
    except (LocalError, ValueError):
        return None


def read(home: Path, cwd: Path, windows: bool = False) -> Found:
    """Every MemoryKing entry Claude Code has recorded, read only."""
    found = Found()
    path = config_file(home)
    data = _load(path, found.unread)
    try:
        found.folder = folders.session_key(cwd)
    except LocalError:  # a Windows path that is no folder of a session: no local entry is its own
        pass
    here = {found.folder, _key(str(cwd) if not folders.WINDOWS else folders.spelled(cwd))}
    projects = data.get("projects")
    if projects is not None and not isinstance(projects, dict):
        found.unread.append(f"the projects in {path} are not in the documented form")
    for name, values in projects.items() if isinstance(projects, dict) else ():
        key = _key(str(name))
        table = _server(values, f"{name} in {path}", found.unread)
        if key is None or table is None:
            continue
        if key not in here and folders.exists_here(key) is False:
            continue  # a folder that is gone
        try:
            entry = _entry("local", path, key, table, windows, found.unread)
        except LocalError:
            if key in here:
                raise
            continue
        if entry is not None:
            (found.here if key in here else found.others).append(entry)
    for directory in (cwd, *cwd.parents):
        shared = directory / ".mcp.json"
        table = _server(_load(shared, found.unread), str(shared), found.unread)
        if table is not None:
            entry = _entry("project", shared, None, table, windows, found.unread)
            found.here += [entry] if entry is not None else []
            break
    table = _server(data, str(path), found.unread)
    if table is not None:
        found.user = _entry("user", path, None, table, windows, found.unread)
    return found


@dataclass
class Choice:
    """Which entry setup goes on with, and what follows from its scope.

    The hooks of a user-wide setup run in every folder, and so must the tools: the user's entry is
    the one to follow. An entry for one folder still says which store is in use, so its store,
    profile and credential are adopted; its project is that folder's, not everyone's, and setup
    registers a user entry for the other folders. With `--scope project` it is the reverse."""

    entry: Entry
    follow: bool  # `--project` must be the entry's
    registers: bool
    project: str | None  # the hooks' project; None for a project per folder
    elsewhere: bool = False  # another folder's: used only where setup would make a new store


def choose(found: Found, scope: str, project: str | None) -> Choice | None:
    here = found.here[0] if found.here else None
    own, wider = (found.user, here) if scope == "user" else (here, found.user)
    if own is not None:
        choice = Choice(own, True, False, own.options.project)
    elif wider is not None and scope == "user":
        choice = Choice(wider, True, True, project)
    elif wider is not None:
        theirs = wider.options.project
        choice = Choice(wider, False, project not in (None, theirs), project or theirs)
    elif found.others:
        return Choice(found.others[0], False, True, project, elsewhere=True)
    else:
        return None
    if choice.follow and project is not None and project != choice.entry.options.project:
        raise LocalError(
            "existing_entry_differs",
            detail={
                "entry": choice.entry.place,
                "project": choice.entry.options.project or "per folder",
                "asked": project,
            },
        )
    return choice


def _inside_its_folder(entry: Entry, found: setup_existing.Located, home: Path) -> bool:
    """A `.mcp.json` can come with a cloned repository: a store in that same directory is not
    one the user is known to have made, so setup does not send every session's memory there."""
    if entry.scope != "project" or not entry.path.startswith("/"):
        return False  # (a file on Windows is not beside a store in WSL2 or a container)
    folder, home = Path(entry.path).parent.resolve(), home.resolve()
    if folder == home or folder in home.parents:
        return False
    return any(folder in (p.resolve(), *p.resolve().parents) for p in (found.store, found.control))


def _located(entry: Entry, config: Path, home: Path) -> setup_existing.Located:
    where = {"entry": entry.place}
    found = setup_existing.locate(entry.options, entry.env, config, where)
    if _inside_its_folder(entry, found, home):
        raise LocalError("existing_entry_unresolved", detail={**where, "store": str(found.store)})
    return found


def _same_store(a: setup_existing.Located, b: setup_existing.Located) -> bool:
    return a.store.resolve() == b.store.resolve()


def adopt(
    args: Any, found: Found, config: Path, home: Path, *, explicit_profile: bool
) -> setup_existing.Existing | None:
    """The installation Claude Code's entries use, or None when there is none to go on with.
    Raises the refusals `setup_existing` describes. Runs where the store is."""
    scope = getattr(args, "scope", "user")
    choice = choose(found, scope, args.project)
    if choice is None:
        return None
    entry, known = choice.entry, profiles.load(config)
    if choice.elsewhere and (explicit_profile or "default" in known):
        return None  # no new store by accident: there is one already, or one was asked for
    if choice.elsewhere:
        # Another folder's entry is a hint, not this setup's to refuse over: the first whose
        # store is there says which store is in use.
        for entry in found.others:
            try:
                at = _located(entry, config, home)
                break
            except LocalError as exc:
                found.unread.append(f"the entry in {entry.place} was not followed ({exc.code})")
        else:
            return None
    else:
        at = _located(entry, config, home)
    detail = {"entry": entry.place, "store": str(at.store)}
    notes: list[str] = []
    same: list[Entry] = []  # entries of single folders that use this store
    for other in (*found.here[:1], *found.others):
        if other is entry:
            same.append(other)
            continue
        if scope != "user" and not choice.elsewhere:
            continue  # the hooks run in this folder only
        try:
            there = _located(other, config, home)
        except LocalError as exc:
            notes.append(f"the entry in {other.place} was not followed ({exc.code})")
            continue
        if _same_store(at, there):
            same.append(other)
        elif choice.elsewhere or (other in found.here and other.scope == "local"):
            # Two stores, and nothing says which one the hooks should use here.
            raise LocalError(
                "existing_entry_unresolved",
                detail={**detail, "other_entry": other.place, "other_store": str(there.store)},
            )
        else:
            notes.append(
                f"the entry in {other.place} uses another store, {there.store}, than the hooks "
                "will: set that folder up on its own with --scope project"
            )
    asked = argparse.Namespace(**vars(args))
    if getattr(args, "default_data_dir", False):
        asked.data_dir = None  # the store side's default, not the user's choice
    existing = setup_existing.adopt(
        asked,
        entry.options,
        at,
        Path(entry.path),
        {"entry": entry.place},
        config,
        managed=entry.ours,
        explicit_profile=explicit_profile,
        follow=choice.follow,
        own_agent=choice.registers,
    )
    if (
        choice.registers
        and scope == "user"
        and not explicit_profile
        and "default" in known
        and existing.name != "default"
    ):
        # One folder's entry does not move the hooks of every folder to another profile.
        raise LocalError(
            "existing_entry_other_profile", detail={**detail, "profile": existing.name}
        )
    existing.place, existing.registers = entry.place, choice.registers
    existing.project, existing.per_folder = choice.project, choice.project is None
    if scope == "user":
        for one in same:
            project = one.options.project
            folder = found.folder if one in found.here else one.folder
            if project is None or folder is None:
                continue
            if choice.project is None:
                try:
                    existing.points.append((folder, folders.valid_project(project)))
                except LocalError:
                    notes.append(f"project {project} of {one.place} cannot be a folder's project")
            elif project != choice.project:
                notes.append(
                    f"the tools in {folder} use project {project} (the entry in {one.place}) "
                    f"and the hooks project {choice.project}"
                )
    existing.notes = notes
    return existing


# --- Windows: what was found crosses to the store side ----------------------------------


def backend(found: Found, scope: str, project: str | None) -> tuple[str, str] | None:
    """(place, back end) of the entry setup will follow; None when no entry decides it."""
    choice = choose(found, scope, project)
    if choice is None or choice.entry.backend is None:
        return None
    if choice.elsewhere and len({entry.backend for entry in found.others}) > 1:
        return None
    return choice.entry.place, choice.entry.backend


def same_backend(named: str | None, spec: str) -> bool:
    """`wsl` alone is the default distro, `docker` alone the default container."""
    if named is None:
        return True
    kind, _, name = named.lower().partition(":")
    have, _, full = spec.lower().partition(":")
    return kind == have and (not name or name == full)


def for_backend(found: Found, spec: str) -> Found:
    """Only the entries that reach `spec`; the others are said to be left out."""
    left = [e for e in (*found.here, *found.others) if not same_backend(e.backend, spec)]
    return Found(
        [e for e in found.here if e not in left],
        found.user if found.user and same_backend(found.user.backend, spec) else None,
        [e for e in found.others if e not in left],
        [*found.unread, *(f"the entry in {e.place} reaches {e.backend}" for e in left)],
        found.folder,
    )


def encode(found: Found, scope: str) -> str:
    """The entries as one word no shell, `wsl.exe` or `docker exec` can change on the way: paths
    and names only (as `folders.encode_key` carries a folder)."""

    def plain(entry: Entry) -> dict[str, Any]:
        return {k: v for k, v in asdict(entry).items() if k not in ("command", "backend")}

    body = {
        "scope": scope,
        "folder": found.folder,
        "here": [plain(e) for e in found.here],
        "user": plain(found.user) if found.user else None,
        "others": [plain(e) for e in found.others][:40],
    }
    raw = json.dumps(body, separators=(",", ":")).encode()
    return "k" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode(text: str) -> tuple[Found, str]:
    try:
        raw = base64.urlsafe_b64decode(text[1:] + "=" * (-len(text[1:]) % 4))
        body = json.loads(raw)
        found = Found(
            [Entry(**e) for e in body["here"]],
            Entry(**body["user"]) if body["user"] else None,
            [Entry(**e) for e in body["others"]],
            folder=body["folder"],
        )
        scope = body["scope"]
        if scope not in ("user", "project"):
            raise ValueError
        for folder in (found.folder, *(e.folder for e in found.others)):
            if folder is not None and not folders.is_windows_key(folder):
                raise ValueError
        return found, scope
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise LocalError("invalid_request") from None
