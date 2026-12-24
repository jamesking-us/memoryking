"""What `memoryking setup` does with an installation that already exists.

A host whose MCP configuration setup reads (Codex and Grok Build: the `[mcp_servers.memoryking]`
table of a `config.toml`; Claude Code: its own JSON files, read by `setup_claude`) may already run
a MemoryKing bridge: written by an earlier setup, or by hand from an older guide (`python -m memoryking.adapters.stdio
--socket S --credential C --project P`). Setup must then go on with the store, profile, credential
and project that entry uses, or it would create a second store and leave the host's tools on the
first one: memory split in two.

`find` reads the entry and works out, from the bridge's own options and the profiles file, which
store it uses (the socket's directory, or the named profile's store), which profile owns that store
(the one with the owner credential), which profile and credential the hooks should run under (the
bridge's own) and which project. It refuses, naming what it found, rather than guess:

* `existing_store_missing` - the entry names a store that is not there any more (no database,
  no control identity), or a profile the profiles file does not have;
* `existing_entry_unresolved` - the entry is a MemoryKing bridge, but which store it uses cannot be
  told (no socket and no profile, a socket outside a store directory, a credential outside the
  store's control directory, a control directory of another store, or a path that is not absolute);
* `existing_entry_other_profile` - the store belongs to another profile than the one asked for with
  `--profile`, or the profile setup would name it is another store's, or the agent profile it
  would use runs under another credential;
* `existing_entry_differs` - `--project` (or `--data-dir`) asks for something other than what the
  entry uses.

An entry that is not a MemoryKing bridge command, or reaches the store through a relay, is left to
the caller (kept, with the command to use instead), as before. Nothing here writes a file.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memoryking import profiles
from memoryking.domain.local import LocalError

BRIDGE_MODULE = "memoryking.adapters.stdio"


@dataclass
class Existing:
    """An installation setup adopts. `create` and `agent` are profile values to save when that
    profile does not exist yet; `managed` says the entry is setup's own (its marked block, or for
    Claude Code an entry in the form setup registers).

    Claude Code has several places for an entry, so for it `place` says which one this is,
    `registers` that setup still registers an entry where its hooks go (the one found covers other
    folders only), `entry_project` which project the entry itself names, and `points` which folders
    keep the project their own entry names while every other folder gets one of its own."""

    path: Path
    managed: bool
    name: str
    agent_profile: str
    credential: Path
    project: str | None
    per_folder: bool
    store: Path
    control: Path
    create: dict[str, Any] | None = None
    agent: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    place: str = ""
    registers: bool = False
    entry_project: str | None = None
    points: list[tuple[str, str]] = field(default_factory=list)

    def line(self, dry: bool) -> str:
        """What the summary says about it."""
        verb = "would use" if dry else "uses"
        where = f"project {self.project}" if self.project else "a project per folder"
        made = (
            f"; profile {self.name} {'would be' if dry else 'was'} created for it, no new store"
            if self.create is not None
            else ""
        )
        return (
            f"found a MemoryKing MCP entry in {self.place or self.path}: setup {verb} its store {self.store} "
            f"(profile {self.name}), its credential {self.credential} and {where}, and adds only "
            f"what is missing{made}" + "".join(f". {note}" for note in self.notes)
        )


def bridge_options(command: str, args: list[str]) -> argparse.Namespace | None:
    """The bridge's options when `command` + `args` start MemoryKing's MCP bridge
    (`memoryking mcp ...`, `python -m memoryking mcp ...` or `python -m
    memoryking.adapters.stdio ...`); None for any other command."""
    words = [command, *args]
    start = None
    for number, word in enumerate(words):
        before = words[number - 1] if number else ""
        if word == BRIDGE_MODULE and before == "-m":
            start = number + 1
            break
        if (
            word == "mcp"
            and number
            and (
                (before == "memoryking" and (number < 2 or words[number - 2] == "-m"))
                or Path(before).name in ("memoryking", "memoryking.exe")
            )
        ):
            start = number + 1
            break
    if start is None:
        return None
    # Abbreviations are read here, though the bridge takes none: an entry written by hand with
    # one still says which store it means.
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    for name in ("--socket", "--credential", "--project", "--store-profile", "--relay"):
        parser.add_argument(name)
    parser.add_argument("--relay-profile")
    parser.add_argument("--per-folder", action="store_true")
    parser.add_argument("--binding", action="append", default=[])
    try:
        found, _ = parser.parse_known_args(words[start:])
    except (argparse.ArgumentError, SystemExit):
        return None
    return found


def entry(path: Path) -> dict[str, Any] | None:
    """The `[mcp_servers.memoryking]` table of a host's config.toml, or None."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return None
    table = (data.get("mcp_servers") or {}).get("memoryking")
    return table if isinstance(table, dict) else None


def store_id(store: Path, control: Path) -> tuple[str | None, str | None]:
    """The store's id from its database and from its control identity (read only)."""
    found_db = found_control = None
    try:
        with sqlite3.connect(f"file:{store / 'store.sqlite'}?mode=ro", uri=True) as db:
            row = db.execute("SELECT value FROM meta WHERE key='store'").fetchone()
            found_db = str(row[0]) if row else None
    except sqlite3.Error:
        pass
    try:
        found_control = str(
            json.loads((control / "identity.json").read_text(encoding="utf-8"))["store"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return found_db, found_control


def _same(a: Any, b: Any) -> bool:
    return Path(a).resolve() == Path(b).resolve()


def same_credential(a: Any, b: Any) -> bool:
    """One credential: the same file, or two files that hold the same one."""
    if _same(a, b):
        return True
    try:
        held = Path(a).read_text(encoding="utf-8").strip()
        return bool(held) and held == Path(b).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return False


def _owner(values: dict[str, Any]) -> bool:
    """A profile that runs as the store's owner (setup issues grants with it)."""
    owner = Path(values["control"]) / "owner.credential"
    return "credential" not in values or _same(values["credential"], owner)


@dataclass
class Located:
    """Where an entry's bridge finds its memory; `named` is the profile it names, if any."""

    store: Path
    control: Path
    credential: Path
    named: str | None


def locate(options: argparse.Namespace, env: Any, config: Path, where: dict[str, Any]) -> Located:
    """The store an entry's bridge options reach, checked to be there and to be one store.
    Raises `existing_store_missing` or `existing_entry_unresolved` with `where` in the detail."""
    known = profiles.load(config)
    env = env if isinstance(env, dict) else {}
    named = options.store_profile or env.get("MEMORYKING_PROFILE")
    other = env.get("MEMORYKING_CONFIG")
    if other and not _same(other, config):  # its profiles are not the ones setup reads
        raise LocalError("existing_entry_unresolved", detail={**where, "config": str(other)})
    for given in (options.socket, options.credential):
        if given and not Path(given).is_absolute():  # it depends on where the host starts it
            raise LocalError("existing_entry_unresolved", detail={**where, "path": given})
    if named:
        if named not in known:
            raise LocalError("existing_store_missing", detail={**where, "profile": named})
        values = profiles.resolve(named, config)
        store, control = Path(values["store"]), Path(values["control"])
        credential = Path(options.credential or values["credential"])
    else:
        if not options.socket or not options.credential:
            raise LocalError("existing_entry_unresolved", detail=where)
        socket, credential = Path(options.socket), Path(options.credential)
        matching = [
            values
            for name in sorted(known)
            if _same((values := profiles.resolve(name, config))["socket"], socket)
        ]
        if matching:
            store, control = Path(matching[0]["store"]), Path(matching[0]["control"])
        elif socket.name == "service.sock":
            store, control = socket.parent, credential.parent
        else:
            raise LocalError("existing_entry_unresolved", detail={**where, "socket": str(socket)})
    detail = {**where, "store": str(store)}
    if not (store / "store.sqlite").is_file() or not (control / "identity.json").is_file():
        raise LocalError("existing_store_missing", detail=detail)
    in_db, in_control = store_id(store, control)
    if in_db is None or in_db != in_control or not (control / "owner.credential").is_file():
        raise LocalError("existing_entry_unresolved", detail={**detail, "control": str(control)})
    if options.per_folder == bool(options.project):
        raise LocalError("existing_entry_unresolved", detail={**detail, "project": "none"})
    if not credential.is_file():
        raise LocalError("existing_store_missing", detail={**detail, "credential": str(credential)})
    if not _same(credential.parent, control) and not named:
        raise LocalError(
            "existing_entry_unresolved", detail={**detail, "credential": str(credential)}
        )
    return Located(store, control, credential, named)


def find(
    args: Any, path: Path, begin: str, config: Path, *, explicit_profile: bool
) -> Existing | None:
    """The installation the MemoryKing entry in `path` uses, or None when there is no entry
    setup can read as one (no file, no `[mcp_servers.memoryking]`, another command, a relay).
    Raises the refusals the module describes."""
    table = entry(path)
    if table is None:
        return None
    command = table.get("command")
    argv = table.get("args", [])
    if not isinstance(command, str) or not isinstance(argv, list):
        return None
    options = bridge_options(command, [str(word) for word in argv])
    if options is None or options.relay or options.relay_profile:
        return None
    managed = begin in path.read_text(encoding="utf-8")
    where = {"entry": str(path)}
    found = locate(options, table.get("env"), config, where)
    return adopt(
        args,
        options,
        found,
        path,
        where,
        config,
        managed=managed,
        explicit_profile=explicit_profile,
    )


def adopt(
    args: Any,
    options: argparse.Namespace,
    found: Located,
    path: Path,
    where: dict[str, Any],
    config: Path,
    *,
    managed: bool,
    explicit_profile: bool,
    follow: bool = True,
    own_agent: bool = False,
) -> Existing:
    """The profiles, credential and project setup goes on with for a located entry.

    `follow` refuses a `--project` other than the entry's. `own_agent` is for a setup that also
    registers an entry of its own: when the one found runs as the store's owner, setup's runs as
    an agent of its own (`args.principal`) instead, because an owner is not given a project per
    folder."""
    known = profiles.load(config)
    store, control, credential, named = found.store, found.control, found.credential, found.named
    detail = {**where, "store": str(store)}
    owners = [
        name for name in sorted(known) if _same(known[name]["store"], store) and _owner(known[name])
    ]
    asked = args.profile if explicit_profile else None
    create: dict[str, Any] | None = None
    if asked is not None and asked in owners:
        name = asked
    elif owners:
        if asked is not None:
            raise LocalError(
                "existing_entry_other_profile",
                detail={**detail, "profile": owners[0], "asked": asked},
            )
        base = named.removesuffix("-agent") if named else None
        name = base if base in owners else ("default" if "default" in owners else owners[0])
    else:
        name = asked or "default"
        if name in known:
            raise LocalError(
                "existing_entry_other_profile",
                detail={**detail, "profile_store": known[name]["store"], "asked": name},
            )
        create = {"store": str(store), "control": str(control)}
        socket_path = Path(options.socket) if options.socket else store / "service.sock"
        if not _same(socket_path, store / "service.sock"):
            create["socket"] = str(socket_path)
    agent: dict[str, Any] | None = None
    if own_agent and same_credential(credential, control / "owner.credential"):
        named, credential = None, control / f"{args.principal}.credential"
        had = known.get(name + "-agent")
        if had is not None and _same(had["store"], store) and not _owner(had):
            credential = Path(had["credential"])
    if named:
        agent_profile = named
        if options.credential and not same_credential(
            options.credential, profiles.resolve(named, config)["credential"]
        ):
            # The hooks run under the profile; the bridge under another credential.
            raise LocalError(
                "existing_entry_other_profile",
                detail={**detail, "agent_profile": named, "credential": str(credential)},
            )
    else:
        agent_profile = name + "-agent"
        had = known.get(agent_profile)
        if had is None:
            agent = {"store": str(store), "control": str(control), "credential": str(credential)}
        elif not _same(had["store"], store) or not same_credential(
            had.get("credential", Path(had["control"]) / "owner.credential"), credential
        ):
            raise LocalError(
                "existing_entry_other_profile",
                detail={**detail, "agent_profile": agent_profile, "credential": str(credential)},
            )
    project = options.project
    if follow and args.project is not None and (options.per_folder or args.project != project):
        raise LocalError(
            "existing_entry_differs",
            detail={**detail, "project": project or "per folder", "asked": args.project},
        )
    if getattr(args, "data_dir", None) is not None and not _same(args.data_dir, store.parent):
        raise LocalError(
            "existing_entry_differs", detail={**detail, "asked_data_dir": str(args.data_dir)}
        )
    return Existing(
        path=path,
        managed=managed,
        name=name,
        agent_profile=agent_profile,
        credential=credential,
        project=None if options.per_folder else project,
        per_folder=bool(options.per_folder),
        store=store,
        control=control,
        create=create,
        agent=agent,
        entry_project=None if options.per_folder else project,
    )
