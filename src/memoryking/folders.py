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

import base64
import hashlib
import json
import ntpath
import os
import re
import sys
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


# --- A Windows session's folder --------------------------------------------------------
#
# On Windows the session runs there and the record is on the store side (WSL2 or a
# container), so the folder is resolved on Windows and crosses the relay as a key: the
# repository root as Windows spells it, made canonical so that one folder has one key however
# it was reached. The store side accepts only this form from the relay, so a Windows key can
# never be, or collide with, a folder of the store side's own (those start with `/`).

WINDOWS = sys.platform == "win32"
WINDOWS_KEY_LIMIT = 8000  # well inside Windows' 32,767-character command line once encoded
_DRIVE = re.compile(r"[a-z]:\\")
_UNC = re.compile(r"\\\\[^\\]+\\[^\\]+")


def windows_key(path: str) -> str:
    """The canonical key of a Windows folder: backslashes, no `\\\\?\\` long-path prefix (a
    `\\\\?\\UNC\\` one becomes `\\\\`), `.` and `..` resolved, no trailing separator but on a
    drive's root, and lower case, because Windows compares names case-insensitively (one
    folder reached as `C:\\Src\\App` and `c:\\src\\app` is one key). Only a drive path
    (`c:\\...`) or a share (`\\\\server\\share\\...`) is a key; anything else is refused."""
    if not isinstance(path, str) or any(ord(c) < 32 for c in path):
        raise LocalError("folder_path_unsupported")
    text = path.replace("/", "\\")
    if text[:8].upper() == "\\\\?\\UNC\\":
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    elif text.startswith("\\\\.\\"):
        raise LocalError("folder_path_unsupported")  # a device, not a folder
    text = ntpath.normpath(text)
    if len(text) > 3 and text.endswith("\\"):
        text = text.rstrip("\\")
    key = text.lower()
    if len(key) > WINDOWS_KEY_LIMIT or not (_DRIVE.match(key) or _UNC.match(key)):
        raise LocalError("folder_path_unsupported")
    if _DRIVE.match(key) is None and key.count("\\") < 3:
        raise LocalError("folder_path_unsupported")
    return key


def is_windows_key(key: str) -> bool:
    try:
        return windows_key(key) == key
    except LocalError:
        return False


def encode_key(key: str) -> str:
    """A key as it crosses a command line: base64url of its UTF-8, so no shell, `wsl.exe` or
    `docker exec` quoting, backslash or code page can change it on the way. The leading `k`
    keeps an argument parser from reading one that starts with `-` as an option."""
    return "k" + base64.urlsafe_b64encode(key.encode("utf-8")).decode("ascii").rstrip("=")


def decode_key(text: str) -> str:
    """The Windows key an encoded argument carries; anything that is not one is refused."""
    if not isinstance(text, str) or not re.fullmatch(r"k[A-Za-z0-9_-]{1,11000}", text):
        raise LocalError("folder_path_unsupported")
    try:
        body = text[1:]
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8")
    except (ValueError, UnicodeError):
        raise LocalError("folder_path_unsupported") from None
    if not is_windows_key(raw):
        raise LocalError("folder_path_unsupported")
    return raw


def spelled(path: Path) -> str:
    """A resolved path as this operating system spells it. (Tests that play the Windows side
    on POSIX replace this one function, and with it only the spelling of the path.)"""
    return str(path)


def session_key(start: Path | str, windows: bool | None = None) -> str:
    """The key of the folder a session in `start` belongs to: its repository root, found as
    `repository_root` finds it, then on Windows made canonical by `windows_key`."""
    root = repository_root(start)
    if WINDOWS if windows is None else windows:
        return windows_key(spelled(root))
    return str(root)


def _base_name(folder: Path | str) -> str:
    key = str(folder)
    if is_windows_key(key):
        return ntpath.basename(key)
    return Path(key).name


def project_name(folder: Path | str, taken: Any) -> list[str]:
    """Candidate names for `folder`, in the order to try them: its base name, then the base
    name with a short suffix derived from the path, then that with a counter."""
    name = _base_name(folder)
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-_")[:NAME_LIMIT].strip("-_")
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

    def lookup(self, folder: Path | str) -> str | None:
        """The project of a folder whose entry is complete; no lock, no request."""
        entry = self.load()["folders"].get(str(folder))
        return entry["project"] if entry and entry["granted"] else None

    def entries(self) -> list[dict[str, Any]]:
        out = []
        for path, entry in sorted(self.load()["folders"].items()):
            # A Windows folder's existence is seen on Windows (`folders` there fills it in).
            exists = None if is_windows_key(path) else Path(path).is_dir()
            out.append({"folder": path, "exists": exists, **entry})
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

    def _choose(self, folder: Path | str, data: dict[str, Any], owner: str) -> str:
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
        folder: Path | str,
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

    def for_relay(self, key: str, timeout: float = LOCK_SECONDS) -> str:
        """The project of a Windows folder, for a relay started beside this record.

        The same `project_for` a local hook runs, on this side, under this side's lock and
        with this side's owner credential: a Windows key (nothing else), never a revival, and
        only for the agent principal a per-folder setup recorded here, so a relay started
        for another credential (the owner's, say) cannot make projects for that one."""
        if not is_windows_key(key):
            raise LocalError("folder_path_unsupported")
        if self.load().get("agent", {}).get("principal") != self.principal:
            raise LocalError("folder_project_unavailable")
        return self.project_for(key, timeout=min(max(timeout, 0.1), LOCK_SECONDS))

    def forget(self, folder: Path | str) -> bool:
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


def relayed(socket: Path, credential: Path | None, encoded: str, seconds: float) -> dict[str, Any]:
    """What a relay asked about a folder hands back in its handshake: `{"project": NAME}`, or
    `{"error": CODE}`. Run on the store side, next to the record and the owner credential,
    neither of which crosses to the Windows side; only the project's name does."""
    try:
        if credential is None:
            raise LocalError("per_folder_unsupported")
        key = decode_key(encoded)
        return {"project": Folders.for_credential(socket, credential).for_relay(key, seconds)}
    except LocalError as exc:
        return {"error": exc.code}
    except OSError:
        return {"error": "folder_project_unavailable"}


def exists_here(key: str) -> bool | None:
    """Whether a folder of the record is a directory, seen from the side that runs the
    session (a Windows key is checked on Windows, where its folder is; elsewhere unknown)."""
    if is_windows_key(key):
        return os.path.isdir(key) if WINDOWS else None
    return Path(key).is_dir()


def show(args: Any, action: str, result: dict[str, Any]) -> None:
    if action != "list":
        print(
            json.dumps(result) if args.json else "\n".join(f"{k}: {v}" for k, v in result.items())
        )
        return
    items = result["items"]
    if args.json:
        print(json.dumps({"items": items}))
        return
    for item in items:
        note = "  (folder no longer exists)" if item["exists"] is False else ""
        note += "" if item["granted"] else "  (not yet connected)"
        print(f"{item['folder']}  ->  {item['project']}  [{item['origin']}]{note}")
    if not items:
        print("No folders yet: each is added when a session first opens it.")


def valid_project(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", name) or name.startswith(USER_PREFIX):
        raise LocalError("invalid_identifier")
    return name


def command(args: Any) -> int:
    """`memoryking folders [list|point|remove]`, run with the owner's profile."""
    action = getattr(args, "folders_command", None) or "list"
    if getattr(args, "relay", None):
        show(args, action, through_relay(args, action))
        return 0
    if args.socket is None or args.credential is None:
        raise LocalError("profile_required")
    record = from_control(Path(args.credential).parent, Path(args.socket))
    if action == "list":
        show(args, action, {"items": record.entries()})
        return 0
    # A Windows folder arrives from `folders` on Windows as its encoded key (`through_relay`).
    windows = bool(getattr(args, "windows_key", False))
    folder: Path | str = decode_key(str(args.folder)) if windows else repository_root(args.folder)
    if action == "point":
        project = record.project_for(folder, project=valid_project(args.project), revive=True)
        result: dict[str, Any] = {"folder": str(folder), "project": project, "origin": "pointed"}
    else:
        if not record.forget(folder) and (
            windows or not record.forget(Path(os.path.realpath(args.folder)))
        ):
            raise LocalError("folder_unknown", detail={"folder": str(folder)})
        result = {
            "folder": str(folder),
            "removed": True,
            "note": "the project, its memory and the agent's access to it stay; the folder gets "
            "a project again, under a new name, when a session next opens it, or point it "
            "back with `memoryking folders point`",
        }
    show(args, action, result)
    return 0


def through_relay(args: Any, action: str) -> dict[str, Any]:
    """`memoryking folders` typed on Windows: the folder is resolved here, as a hook resolves
    it, and the command runs on the store side with that side's profile (the relay profile,
    by default `default`), where the record and the owner credential are. It is the command a
    person at this machine could type into WSL2 or the container; nothing crosses but the
    folder's key, the project's name and the reply."""
    from memoryking import relay_client

    words = ["-m", "memoryking", "--profile", args.relay_profile or "default", "folders", action]
    words.append("--json")
    if action != "list":
        words += ["--windows-key", encode_key(session_key(args.folder))]
        if action == "point":
            words.append(valid_project(args.project))
    reply = relay_client.run_on_store_side(
        relay_client.store_argv(args.relay, args.relay_python, *words)
    )
    if "error" in reply:
        raise LocalError(str(reply["error"]), detail={"backend": args.relay})
    if action == "list":
        for item in reply.get("items", []):
            item["exists"] = exists_here(item["folder"])
    return reply
