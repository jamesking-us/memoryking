"""Each folder is its own project: which folder is which project, and how a new one is made.

`memoryking setup <host>` without `--project` files memory by folder. A session's folder is
the repository it runs in (every worktree and subdirectory of one repository is the same
folder; outside a repository, the directory itself), and the folder's project is looked up
in a small record that lives on the control side of the local profile, next to the
credentials, never in the content store.

The record maps a folder's resolved path to a project name. The first time a folder is seen
(by a session-start or prompt hook, a save hook, or the MCP bridge) the project is made: the
name is the folder's base name, made to satisfy the project-name rules, and the agent
principal is granted on it by the **owner credential of this profile**, through the ordinary
`grant` request and with exactly the capabilities setup gives the agent (`NEEDED`), for the
owner's user scope as setup does (`@self`), and the expiry setup recorded. The agent's own
credential is never used to grant and gains no capability it did not have.

A folder never joins an existing project by name. A name is taken when another folder of the
record uses it, when any principal holds a grant on it, or when it already holds records; the
new project then gets the name plus a short suffix derived from the folder's path (and a
counter when even that is taken). Only `memoryking folders point`, a command typed by the
person, points a folder at a named project that exists.

Every step that changes the record or grants runs under an exclusive lock on one file in the
control directory, so two hooks (or a hook and the bridge) that meet the same new folder make
one project. The entry is written, not yet marked granted, before the grant is asked for, so
a process that is stopped half-way leaves an entry the next one finishes instead of a
second project.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from memoryking.adapters import platform_support
from memoryking.adapters.local_client import request
from memoryking.adapters.local_files import atomic, private_dir, private_file
from memoryking.domain.local import LocalError

# What the lean tools need, and why. `review` is not here: it is only for chat review.
NEEDED = {
    "capture": "remember, correct, propose, forget and feedback write memory",
    "read": "recall, resume, fetch and recent read it",
    "checkpoint": "save_progress writes task progress",
    "handoff": "hand_off passes a task to another principal",
}
RECORD = "folders.json"
LOCK = "folders.lock"
OWNER_CREDENTIAL = "owner.credential"
LOCK_SECONDS = 10.0
ORIGINS = ("created", "pointed")
NAME_LIMIT = 64
USER_PREFIX = "_user_"
GIT_FILE_LIMIT = 4096
MAX_FOLDERS = 1000  # a session in many generated directories cannot make projects without end


# --- Which folder ---------------------------------------------------------------------


def _read_small(path: Path) -> str | None:
    try:
        with path.open("rb") as source:
            return source.read(GIT_FILE_LIMIT + 1).decode("utf-8", "replace")
    except OSError:
        return None


def _worktree_root(checkout: Path, gitfile: Path) -> Path | None:
    """The main repository of a linked worktree whose `.git` file is `gitfile`, or None when
    this is not a linked worktree (a submodule, or a file that does not check out).

    Git writes the link in both directions: the worktree's `.git` file names its private
    directory, and that directory's `gitdir` file names the worktree's `.git` file. Both must
    agree, so a `.git` file that arrived in a copied or unpacked tree cannot make its folder
    the project of a repository it was never a worktree of."""
    text = _read_small(gitfile)
    if text is None or len(text) > GIT_FILE_LIMIT or not text.startswith("gitdir:"):
        return None
    private = Path(os.path.realpath(checkout / text[len("gitdir:") :].strip()))
    common_text = _read_small(private / "commondir")
    back = _read_small(private / "gitdir")
    if common_text is None or back is None:
        return None
    common = Path(os.path.realpath(private / common_text.strip()))
    if private.parent != common / "worktrees" and private.parent.parent != common:
        return None
    if Path(os.path.realpath(back.strip())) != Path(os.path.realpath(gitfile)):
        return None
    return common.parent if common.name == ".git" else common


def repository_root(directory: Path | str, home: Path | None = None) -> Path:
    """The folder a session in `directory` belongs to; never raises and never runs `git`.

    A `.git` directory marks a repository, and so does a `.git` file that is a verified linked
    worktree (it resolves to the main repository). A repository at the home directory counts
    only for a session in the home directory itself: a repository of dotfiles must not make
    every unversioned folder under it one project."""
    try:
        start = Path(os.path.realpath(directory))
        base = Path(os.path.realpath(home or Path.home()))
        for candidate in (start, *start.parents):
            if candidate == base and start != base:
                break
            git = candidate / ".git"
            if git.is_dir():
                return candidate
            if git.is_file():
                return _worktree_root(candidate, git) or candidate
        return start
    except (OSError, ValueError, RuntimeError):
        return Path(os.path.realpath(directory)) if directory else Path(".")


def project_name(folder: Path, taken: Any) -> list[str]:
    """Candidate names for `folder`, in the order to try them: its base name, then the base
    name with a short suffix derived from the path, then that with a counter."""
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", folder.name).strip("-_")[:NAME_LIMIT].strip("-_")
    base = base or "folder"
    digest = hashlib.sha256(str(folder).encode("utf-8", "replace")).hexdigest()[:6]
    names = [base, f"{base}-{digest}"]
    names += [f"{base}-{digest}-{n}" for n in range(2, 50)]
    return [n for n in names if n not in taken and not n.startswith(USER_PREFIX)]


# --- The record -----------------------------------------------------------------------


def _blank() -> dict[str, Any]:
    return {"version": 1, "agent": {}, "folders": {}}


def _valid(data: Any) -> dict[str, Any]:
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("folders"), dict)
        or not isinstance(data.get("agent", {}), dict)
    ):
        raise LocalError("folder_record_invalid")
    for path, entry in data["folders"].items():
        if (
            not isinstance(path, str)
            or not isinstance(entry, dict)
            or not isinstance(entry.get("project"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", entry["project"])
            or entry["project"].startswith(USER_PREFIX)
            or entry.get("origin") not in ORIGINS
            or not isinstance(entry.get("granted"), bool)
        ):
            raise LocalError("folder_record_invalid")
    return data


class _Lock:
    """An exclusive advisory lock on `path`, waited for at most `seconds`."""

    def __init__(self, path: Path, seconds: float):
        self.path, self.seconds, self.fd = path, seconds, -1

    def __enter__(self) -> _Lock:
        platform_support.require_local_store()
        self.fd = platform_support.open_nofollow(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        stop = time.monotonic() + self.seconds
        while True:
            try:
                platform_support.lock_nowait(self.fd)
                return self
            except BlockingIOError:
                if time.monotonic() >= stop:
                    os.close(self.fd)
                    raise LocalError("deadline_exceeded") from None
                time.sleep(0.02)

    def __exit__(self, *exc: object) -> None:
        os.close(self.fd)  # closing the descriptor releases the lock


class Folders:
    """The folder-to-project record of one profile and the means to grow it."""

    def __init__(self, control: Path, socket: Path, principal: str):
        self.control, self.socket, self.principal = Path(control), Path(socket), principal
        self.path = self.control / RECORD
        self.token = ""  # the agent credential a grant returned, for setup to save

    @classmethod
    def for_credential(cls, socket: Path, credential: Path | str) -> Folders:
        """The record next to an agent credential file `<control>/<principal>.credential`."""
        path = Path(credential)
        if path.suffix != ".credential":
            raise LocalError("folder_record_invalid")
        return cls(path.parent, Path(socket), path.stem)

    # reading

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return _blank()
        private_file(self.path)
        try:
            return _valid(json.loads(self.path.read_text(encoding="utf-8")))
        except (ValueError, UnicodeError) as exc:
            raise LocalError("folder_record_invalid") from exc

    def lookup(self, folder: Path) -> str | None:
        """The project of a folder whose entry is complete; no lock, no request."""
        entry = self.load()["folders"].get(str(folder))
        return entry["project"] if entry and entry["granted"] else None

    def entries(self) -> list[dict[str, Any]]:
        out = []
        for path, entry in sorted(self.load()["folders"].items()):
            out.append({"folder": path, "exists": Path(path).is_dir(), **entry})
        return out

    # writing

    def _save(self, data: dict[str, Any]) -> None:
        private_dir(self.control)
        atomic(self.path, json.dumps(data, indent=2, sort_keys=True).encode())

    def _owner(self) -> str:
        path = self.control / OWNER_CREDENTIAL
        private_file(path)
        return path.read_text(encoding="utf-8").strip()

    def configure(self, expires: int | None) -> None:
        """Setup records the one thing a later grant must repeat: when the agent's access ends."""
        with _Lock(self.control / LOCK, LOCK_SECONDS):
            data = self.load()
            data["agent"] = {"principal": self.principal, "expires": expires}
            self._save(data)

    def _live(self, owner: str) -> bool:
        """The agent still holds a current grant and its credential still works. A principal
        that was revoked or whose credential was replaced is not brought back by a folder."""
        for item in request(self.socket, owner, "grants", {})["items"]:
            if item["principal"] != self.principal or not item["valid_now"]:
                continue
            if item["project"] in {"*"} or item["project"].startswith(USER_PREFIX):
                continue
            try:
                token = (self.control / f"{self.principal}.credential").read_text().strip()
                request(self.socket, token, "context", {"project": item["project"]})
            except (LocalError, OSError):
                return False
            return True
        return False

    def _choose(self, folder: Path, data: dict[str, Any], owner: str) -> str:
        if len(data["folders"]) >= MAX_FOLDERS:
            raise LocalError("folder_project_unavailable")
        used = {entry["project"] for entry in data["folders"].values()}
        used |= {i["project"] for i in request(self.socket, owner, "grants", {})["items"]}
        for name in project_name(folder, used):
            try:
                found = request(self.socket, owner, "read", {"project": name})
            except LocalError:
                continue  # not readable even by the owner: leave the name alone
            if not found.get("items") and not found.get("next_cursor") and not found.get("cursor"):
                return name
        raise LocalError("folder_project_unavailable")

    def _grant(self, project: str, data: dict[str, Any], owner: str) -> None:
        expires = data.get("agent", {}).get("expires")
        if expires is not None and int(time.time() * 1000) >= int(expires):
            raise LocalError("folder_project_unavailable")
        body: dict[str, Any] = {
            "principal": self.principal,
            "project": project,
            "capabilities": sorted(NEEDED),
            "for_user": "@self",
        }
        if expires is not None:
            body["expires"] = int(expires)
        self.token = request(self.socket, owner, "grant", body)["credential"]
        self._semantic(project, owner)

    def _semantic(self, project: str, owner: str) -> None:
        """Semantic search on for the new project when the daemon has the model loaded, as
        setup does; never a reason to fail."""
        try:
            status = request(self.socket, owner, "status", {"project": project})
            if status.get("semantic", {}).get("model"):
                from memoryking import semantic

                semantic.configure(self.socket, owner, project, "experimental")
        except Exception:  # search stays on keywords; `memoryking semantic enable` retries
            return

    def project_for(
        self,
        folder: Path,
        *,
        timeout: float = LOCK_SECONDS,
        project: str | None = None,
        revive: bool = False,
    ) -> str:
        """The project of `folder`, made and granted when it has none.

        `project` points the folder at that named project (the person's own command), and
        `revive` lets a person-run command grant even when the agent's credential is gone;
        a hook or the bridge never revives."""
        key = str(folder)
        if project is None and not revive:
            known = self.lookup(folder)
            if known:
                return known
        with _Lock(self.control / LOCK, timeout):
            data = self.load()
            entry = data["folders"].get(key)
            if entry is not None and project is not None and entry["project"] != project:
                entry = None
            if entry is not None and entry["granted"] and not revive:
                return str(entry["project"])
            owner = self._owner()
            if not revive and not self._live(owner):
                raise LocalError("folder_project_unavailable")
            if entry is None:
                if project is None:
                    chosen = self._choose(folder, data, owner)
                    origin = "created"
                else:
                    chosen, origin = project, "pointed"
                entry = {
                    "project": chosen,
                    "origin": origin,
                    "granted": False,
                    "since": int(time.time() * 1000),
                }
                data["folders"][key] = entry
                self._save(data)
            self._grant(entry["project"], data, owner)
            entry["granted"] = True
            self._save(data)
            return str(entry["project"])

    def forget(self, folder: Path) -> bool:
        """Drop the folder's entry. The project, its memory and the agent's grant stay."""
        with _Lock(self.control / LOCK, LOCK_SECONDS):
            data = self.load()
            if data["folders"].pop(str(folder), None) is None:
                return False
            self._save(data)
            return True


# --- The commands of `memoryking folders` -----------------------------------------------


def from_control(control: Path, socket: Path) -> Folders:
    """The record of a control directory, for the agent principal setup recorded in it."""
    probe = Folders(control, socket, "agent")
    principal = probe.load().get("agent", {}).get("principal") or "agent"
    return Folders(control, socket, str(principal))


def command(args: Any) -> int:
    """`memoryking folders [list|point|remove]`, run with the owner's profile."""
    if args.socket is None or args.credential is None:
        raise LocalError("profile_required")
    record = from_control(Path(args.credential).parent, Path(args.socket))
    action = getattr(args, "folders_command", None) or "list"
    if action == "list":
        items = record.entries()
        if args.json:
            print(json.dumps({"items": items}))
        for item in [] if args.json else items:
            note = "" if item["exists"] else "  (folder no longer exists)"
            note += "" if item["granted"] else "  (not yet connected)"
            print(f"{item['folder']}  ->  {item['project']}  [{item['origin']}]{note}")
        if not items and not args.json:
            print("No folders yet: each is added when a session first opens it.")
        return 0
    folder = repository_root(args.folder)
    if action == "point":
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", args.project) or args.project.startswith(
            USER_PREFIX
        ):
            raise LocalError("invalid_identifier")
        project = record.project_for(folder, project=args.project, revive=True)
        result: dict[str, Any] = {"folder": str(folder), "project": project, "origin": "pointed"}
    else:
        if not record.forget(folder) and not record.forget(Path(os.path.realpath(args.folder))):
            raise LocalError("folder_unknown", detail={"folder": str(folder)})
        result = {
            "folder": str(folder),
            "removed": True,
            "note": "the project, its memory and the agent's access to it stay; the folder gets "
            "a project again, under a new name, when a session next opens it, or point it "
            "back with `memoryking folders point`",
        }
    print(json.dumps(result) if args.json else "\n".join(f"{k}: {v}" for k, v in result.items()))
    return 0
