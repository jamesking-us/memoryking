"""Start, find, stop and, after an upgrade, restart the local daemon in the background.

A profile with `autostart = true` lets the stdio bridge and the CLI start the daemon when
nothing listens on its socket. Starting is serialised by a lock file in the store
directory, so two starters never race; the daemon logs to `daemon.log` there and writes
`daemon.pid` while it runs, and beside it `daemon.json`: its version, and whether it was
started on demand.

The same callers compare that version with their own package's (`ensure`). A service that is
older and was started on demand is restarted once, by a process of its own (`restart`), so a
hook its host stops half way never leaves a service half stopped. `daemon.restart` says that
a restart is under way, which makes clients wait for it instead of failing, or that the last
one failed, which keeps the next callers from trying again at once. A service that is newer,
that was started by hand or in a container, or that another user or another process namespace
runs, is only reported (`service`, shown by `status` and `doctor`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import signal
import socket as sockets
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from memoryking import __version__, profiles
from memoryking.adapters.local_client import RESTART, read_marker, restarting
from memoryking.adapters.local_files import atomic
from memoryking.adapters.platform_support import (
    lock_nowait,
    owned_by_current_user,
    process_alive,
    reap,
    require_local_store,
    unix_stream_socket,
)
from memoryking.domain.local import LocalError

LOG = "daemon.log"
PID = "daemon.pid"
RECORD = "daemon.json"
LOCK = "daemon.lock"
PARKED = "service.sock.parked"
LOG_LIMIT = 1_048_576
START_SECONDS = 20.0
STOP_SECONDS = 30.0
STOP_AGAIN_SECONDS = 4.0
RESTART_SECONDS = 60.0  # how long a caller without a deadline waits for a restart
RESTART_START_SECONDS = 60.0  # the new version may migrate the store before it answers
PARK_SECONDS = 10.0  # how long a restart waits for the requests an older release has in hand
RETRY_SECONDS = 600.0  # a failed restart is not tried again for this long


def alive(socket_path: Path) -> bool:
    """True when something accepts connections on the socket."""
    with unix_stream_socket() as probe:
        probe.settimeout(2)
        try:
            probe.connect(str(socket_path))
        except OSError:
            return False
    return True


def answers(socket_path: Path) -> bool:
    """True when the service replies, if only to refuse the line sent: it is still serving. One
    that is shutting down may accept a connection (the kernel queues it) but replies to none."""
    with unix_stream_socket() as probe:
        probe.settimeout(1)
        try:
            probe.connect(str(socket_path))
            probe.sendall(b"\n")
            return bool(probe.recv(1))
        except OSError:
            return False


def read_pid(store: Path) -> int | None:
    try:
        value = int((store / PID).read_text().strip())
    except (OSError, ValueError):
        return None
    return value if value > 1 else None


def _ours(pid: int) -> bool:
    """The process is alive and is a memoryking process (guards against a reused pid)."""
    if not process_alive(pid):
        return False
    return "memoryking" in _command_line(pid)


def _command_line(pid: int) -> str:
    """The command line of a process: from /proc where there is one (a slim container image
    has no `ps`), otherwise from `ps`. Empty when neither can say."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        raw = b""
    if raw:
        return raw.replace(b"\0", b" ").decode("utf-8", "replace")
    try:
        return subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def state(profile: dict[str, Any]) -> dict[str, Any]:
    """What `status` reports about the daemon, from the profile and the filesystem."""
    store = Path(profile["store"])
    pid = read_pid(store)
    running = alive(Path(profile["socket"]))
    return {
        "running": running,
        "pid": pid if running and pid is not None and _ours(pid) else None,
        "autostart": bool(profile.get("autostart")),
        "log": str(store / LOG),
    }


ON_DEMAND = "--on-demand"  # tells `serve` that nobody started it by hand


def own_python() -> list[str]:
    """This package's own interpreter, about to run one of its modules. `-P` keeps the current
    directory, often a project's, off the import path: a folder there named `memoryking` must
    never run in place of the installed package."""
    return [sys.executable, "-P", "-m"]


def start_command(name: str | None, config: Path | None) -> list[str]:
    command = [*own_python(), "memoryking"]
    if config is not None:
        command += ["--config", str(config)]
    if name:
        command += ["--profile", name]
    return command + ["serve", "--log-level", "info", ON_DEMAND]


def ensure(
    name: str, config: Path | None = None, *, seconds: float | None = RESTART_SECONDS
) -> dict[str, Any]:
    """Make sure the daemon of profile `name` is listening; start it when the profile allows.

    A daemon of an older release that was started on demand is restarted on this one (see
    `renew`), and the caller waits up to `seconds` for it: 0 asks for the restart and goes on
    at once, None leaves the daemon as it is.

    Raises `transport_unavailable` when it is down and the profile does not allow starting."""
    profile = profiles.resolve(name, config)
    path = Path(profile["socket"])
    store = Path(profile["store"])
    outcome: dict[str, Any] = {}
    if profile.get("autostart"):
        if alive(path):
            if seconds is not None:
                outcome = renew(name, profile, config, seconds)
        elif restarting(store):
            await_restart(store, 5.0 if seconds is None else seconds)
    if alive(path) or restarting(store):  # a request made during a restart waits for it
        return {"started": False, "socket": str(path), **outcome}
    if not profile.get("autostart"):
        raise LocalError("transport_unavailable", detail={"start": start_hint(name)})
    return {**start(name, profile, config), **outcome}


def start_hint(name: str | None) -> str:
    return f"memoryking --profile {name} serve" if name else "memoryking serve"


def start(name: str, profile: dict[str, Any], config: Path | None = None) -> dict[str, Any]:
    require_local_store()
    store = Path(profile["store"])
    path = Path(profile["socket"])
    if len(os.fsencode(path)) > 100:
        raise LocalError("socket_path_too_long")
    lock = os.open(store / LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        deadline = time.monotonic() + START_SECONDS
        while True:
            try:
                lock_nowait(lock)
                break
            except OSError:
                if alive(path):  # another starter finished while we waited
                    return {"started": False, "socket": str(path)}
                if time.monotonic() > deadline:
                    raise LocalError("daemon_start_failed") from None
                time.sleep(0.1)
        _unpark(store, path)
        if alive(path):
            return {"started": False, "socket": str(path)}
        return _launch(name, profile, config, START_SECONDS)
    finally:
        os.close(lock)  # releases the lock


def _launch(
    name: str, profile: dict[str, Any], config: Path | None, seconds: float
) -> dict[str, Any]:
    """Start the daemon and wait until it answers; the caller holds the lock."""
    store, path = Path(profile["store"]), Path(profile["socket"])
    log = store / LOG
    if log.exists() and log.stat().st_size > LOG_LIMIT:
        log.write_bytes(b"")
    out = os.open(log, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
    try:
        process = subprocess.Popen(
            start_command(name, config),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        os.close(out)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        # Both: the pid file alone is written before the socket answers.
        if alive(path) and read_pid(store) == process.pid:
            return {"started": True, "socket": str(path), "log": str(log)}
        if process.poll() is not None:
            break
        time.sleep(0.05)
    raise LocalError("daemon_start_failed", detail={"log": str(log)})


def stop(profile: dict[str, Any]) -> dict[str, Any]:
    """Ask the daemon to shut down cleanly (SIGTERM) and wait for its process to end.

    A service of 0.2.0 or earlier loses the signal when it arrives just as a connection does,
    and goes on serving. One that still answers after a while is therefore asked again; one that
    is busy shutting down answers nothing and is left to finish."""
    require_local_store()
    store, path = Path(profile["store"]), Path(profile["socket"])
    if not alive(path):
        return {"running": False, "stopped": False}
    pid = read_pid(store)
    if pid is None or not _ours(pid):
        raise LocalError("daemon_stop_failed")
    _terminate(pid, path)
    if not restarting(store):
        (store / RESTART).unlink(missing_ok=True)  # a failed restart is settled by this
    return {"running": False, "stopped": True}


def _terminate(pid: int, path: Path | None = None) -> None:
    """SIGTERM, then wait for the process to end. With `path`, a service that still answers
    there after a while is asked again: one of 0.2.0 or earlier can lose the signal."""
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + STOP_SECONDS
    again = time.monotonic() + STOP_AGAIN_SECONDS
    while time.monotonic() < deadline:
        reap(pid)  # a daemon this process started is its child: reap it, or it lingers as a zombie
        if not process_alive(pid):
            return
        if path is not None and time.monotonic() > again:
            again = time.monotonic() + STOP_AGAIN_SECONDS
            if answers(path) and _ours(pid):
                os.kill(pid, signal.SIGTERM)
        time.sleep(0.05)
    raise LocalError("daemon_stop_failed")


# The running service's version, and how it was started


def write_record(store: Path, on_demand: bool, name: str | None, config: Path | None) -> None:
    """What the daemon says about itself, before its socket answers: `daemon.pid`, as every
    release wrote it, and `daemon.json`. No request and no reply carries the version, so that
    a hook can compare it without a round trip."""
    body = {
        "pid": os.getpid(),
        "version": __version__,
        "on_demand": on_demand,
        "profile": name,
        "config": str(config.resolve()) if config is not None else None,
    }
    atomic(store / RECORD, json.dumps(body, sort_keys=True).encode() + b"\n")
    atomic(store / PID, (str(os.getpid()) + "\n").encode())


def clear_record(store: Path) -> None:
    (store / PID).unlink(missing_ok=True)
    (store / RECORD).unlink(missing_ok=True)


def version_key(text: Any) -> tuple[int, ...] | None:
    """`0.10.0` or `0.1.0a2` as something to compare; None for anything else."""
    found = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?", str(text))
    if found is None:
        return None
    major, minor, patch, stage, number = found.groups()
    return (int(major), int(minor), int(patch), "a b rc".split().index(stage) if stage else 3,
            int(number or 0))  # fmt: skip


def _listener(path: Path) -> tuple[int, int] | None:
    """(pid, uid) of the process that listens on the socket, from the kernel (Linux). The pid is
    this process's view of it: 0 when it is in a container that this process is not in."""
    option = getattr(sockets, "SO_PEERCRED", None)
    if option is None:
        return None
    with unix_stream_socket() as probe:
        probe.settimeout(2)
        try:
            probe.connect(str(path))
            raw = probe.getsockopt(sockets.SOL_SOCKET, option, struct.calcsize("3i"))
        except OSError:
            return (0, -1)
    pid, uid, _ = struct.unpack("3i", raw)
    return pid, uid


def _started_by_earlier_release(pid: int, store: Path) -> dict[str, Any] | None:
    """How a service without a record was started. Releases before 0.10 wrote only the pid, but
    their on-demand start always had the same form: `python -m memoryking [--config FILE]
    --profile NAME serve --log-level info`, leading its own session, with its output in this
    store's daemon.log. All of it must hold; None when it does not, or where the system does
    not tell (no /proc: macOS), and the service then counts as started by hand."""
    if sys.platform == "win32":  # no service there; this also tells the type checker
        return None
    try:
        words = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")[1:-1]
        output = Path(f"/proc/{pid}/fd/1").resolve(strict=True)
        if os.getsid(pid) != pid or output != (store / LOG).resolve(strict=True):
            return None
    except (OSError, UnicodeError):
        return None
    found: dict[str, Any] = {"on_demand": True, "config": None}
    if words[:2] != ["-m", "memoryking"] or words[-3:] != ["serve", "--log-level", "info"]:
        return None
    options = words[2:-3]
    if options[:1] == ["--config"]:
        found["config"], options = options[1], options[2:]
    if len(options) != 2 or options[0] != "--profile":
        return None
    return {**found, "profile": options[1]}


def service(store: Path, path: Path | None = None) -> dict[str, Any]:
    """The service that answers on the store's socket, beside this package.

    `version` is None for one of a release before 0.10, which did not say. `on_demand` is
    True when MemoryKing started it, False when somebody else did (by hand, a container's
    entry point, a supervisor), None when that cannot be told. `state` is `current`,
    `older`, `newer`, `unknown`, or `stopped`."""
    path = path or store / "service.sock"
    found: dict[str, Any] = {
        "state": "stopped",
        "version": None,
        "installed": __version__,
        "on_demand": None,
        "pid": None,
    }
    if not alive(path):
        return found
    pid = read_pid(store)
    record: Any = None
    try:
        record = json.loads((store / RECORD).read_bytes())
    except (OSError, ValueError):
        pass
    if pid is None:
        return {**found, "state": "unknown"}  # just starting, or not a service of this store
    if not isinstance(record, dict) or record.get("pid") != pid:
        # No record, or one a crashed service left behind: this one is of an earlier release.
        earlier = _started_by_earlier_release(pid, store) or {}
        return {**found, "state": "older", "pid": pid, **earlier}
    theirs, ours = version_key(record.get("version")), version_key(__version__)
    state = "unknown"
    if theirs is not None and ours is not None:
        state = "older" if theirs < ours else "newer" if theirs > ours else "current"
    return {
        **found,
        "state": state,
        "version": str(record.get("version")),
        "on_demand": record.get("on_demand") is True,
        "pid": pid,
        "profile": record.get("profile"),
        "config": record.get("config"),
    }


def _restartable(found: dict[str, Any], store: Path, path: Path) -> bool:
    """Whether the service `found` is one to restart: older, started on demand, and run by
    this user in this process namespace, on a store of this user."""
    if found["state"] != "older" or found["on_demand"] is not True or not _ours(found["pid"]):
        return False
    try:
        # The administrator may use anyone's store, but a restart as another user would leave
        # the owner locked out of it.
        if not (
            owned_by_current_user(store.stat().st_uid) and owned_by_current_user(path.stat().st_uid)
        ):
            return False
    except OSError:
        return False
    listener = _listener(path)
    return listener is None or (listener[0] == found["pid"] and owned_by_current_user(listener[1]))


def describe(store: Path, path: Path | None = None, name: str | None = None) -> dict[str, Any]:
    """`service`, with the last failed restart and what to do about it, for `status` and
    `doctor`."""
    path = path or store / "service.sock"
    found = service(store, path)
    due = _restartable(found, store, path)
    for field in ("profile", "config"):
        found.pop(field, None)
    failed = failed_restart(store) if found["state"] == "older" else None
    found["restart_failed"] = failed["error"] if failed else None
    halt = f"`memoryking --profile {name or 'NAME'} stop`"
    advice = None
    if failed:
        advice = (
            f"it could not be restarted on this version ({failed['error']}; see "
            f"{store / LOG}); run {halt}, and the next use starts it"
        )
    elif due:
        advice = "the next hook, memory tool session or command that uses the profile restarts it"
    elif found["state"] == "older" and found["on_demand"] is None:
        advice = (
            "it does not say how it was started, so it is left running: if MemoryKing started "
            f"it, run {halt} once and the next use starts this version; otherwise restart it "
            "the way it was started"
        )
    elif found["state"] == "older":
        advice = (
            "MemoryKing did not start it, so it is left running: restart it the way it was "
            "started (`memoryking serve` by hand, its supervisor, or a container from the new "
            "image)"
        )
    elif found["state"] == "newer":
        advice = (
            f"it is left running; upgrade the package of this command ({sys.prefix}) to "
            "the same version"
        )
    found["advice"] = advice
    return found


def service_line(found: dict[str, Any]) -> str:
    """What `status` and `doctor` print about the service `describe` found."""
    version = found["version"] or (
        "of a release before 0.10" if found["state"] == "older" else "unknown"
    )
    how = {True: "started on demand", False: "started by hand or by a supervisor"}.get(
        found["on_demand"], "start unknown"
    )
    line = f"version {version} running, {how}; {found['installed']} installed"
    return f"{line}; {found['advice']}" if found["advice"] else line


# Restarting an older service, once


def failed_restart(store: Path) -> dict[str, Any] | None:
    """The restart that failed a short while ago, to this version."""
    marker = read_marker(store)
    if (
        marker is None
        or marker.get("state") != "failed"
        or marker.get("to") != __version__
        or abs(time.time() - marker["at"]) > RETRY_SECONDS
    ):
        return None
    return {**marker, "error": str(marker.get("error"))}


def _mark(store: Path, state: str, **fields: Any) -> None:
    body = {"state": state, "to": __version__, "at": time.time(), "pid": os.getpid(), **fields}
    atomic(store / RESTART, json.dumps(body, sort_keys=True).encode() + b"\n")


def _claim(store: Path) -> bool:
    """Say that a restart is under way, unless another caller just did, or just failed."""
    marker = store / RESTART
    if read_marker(store) is None or (not restarting(store) and failed_restart(store) is None):
        marker.unlink(missing_ok=True)  # left by an earlier attempt that is over
    body = {"state": "running", "to": __version__, "at": time.time(), "pid": os.getpid()}
    mine = store / f"{RESTART}.{secrets.token_hex(8)}"
    atomic(mine, json.dumps(body, sort_keys=True).encode() + b"\n")
    try:
        os.link(mine, marker)
    except FileExistsError:
        return False
    finally:
        mine.unlink(missing_ok=True)
    return True


def await_restart(store: Path, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while restarting(store) and time.monotonic() < deadline:
        time.sleep(0.05)


def renew(
    name: str, profile: dict[str, Any], config: Path | None, seconds: float
) -> dict[str, Any]:
    """Have an older service that was started on demand restarted, and wait up to `seconds`.

    The restart runs in a process of its own, which this one's end does not stop. Callers that
    come at once may each start one; the lock lets one of them do it and the others find it
    done. Never raises: whatever goes wrong, the caller goes on with the service there is."""
    store, path = Path(profile["store"]), Path(profile["socket"])
    try:
        if not _restartable(service(store, path), store, path):
            return {}
        failed = failed_restart(store)
        if failed is not None:
            return {"restart_failed": failed["error"]}
        if not restarting(store) and _claim(store):
            command = [*own_python(), "memoryking.daemon", "--profile", name]
            if config is not None:
                command += ["--config", str(config)]
            out = os.open(store / LOG, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            try:
                subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=out,
                    start_new_session=True,
                    close_fds=True,
                )
            finally:
                os.close(out)
        await_restart(store, seconds)
        if restarting(store):
            return {"restarting": True}
        failed = failed_restart(store)
        if failed is not None:
            return {"restart_failed": failed["error"]}
        return {"restarted": True}
    except (OSError, LocalError):
        return {}


def restart_notice(outcome: dict[str, Any], name: str) -> str | None:
    """The line for stderr when an older service could not be restarted."""
    if not outcome.get("restart_failed"):
        return None
    return (
        f"memoryking: the running service is older than this version ({__version__}) and could "
        f"not be restarted ({outcome['restart_failed']}); run `memoryking --profile {name} doctor`"
    )


def restart(name: str, config: Path | None = None) -> bool:
    """Replace the older service with this version: what the process `renew` starts does.

    Under the lock every start takes, it looks again whether a restart is due, checks that
    this version runs at all before it stops anything, stops the service (which finishes the
    requests it has) and starts the new one. True when it restarted it."""
    require_local_store()
    profile = profiles.resolve(name, config)
    store, path = Path(profile["store"]), Path(profile["socket"])
    lock = os.open(store / LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        deadline = time.monotonic() + RESTART_SECONDS
        while True:
            try:
                lock_nowait(lock)
                break
            except OSError:
                if time.monotonic() > deadline:
                    return False  # whoever holds the lock settles the marker
                time.sleep(0.05)
        _unpark(store, path)
        found = service(store, path)
        if not _restartable(found, store, path) or failed_restart(store) is not None:
            if restarting(store):
                (store / RESTART).unlink(missing_ok=True)
            return False
        _mark(store, "running")
        try:
            _runs(found)
            try:
                if found["version"] is None:
                    _finish_requests(store, path)
                # One of an earlier release answers on the socket moved aside, if it still does.
                _terminate(found["pid"], store / PARKED if found["version"] is None else path)
            except (LocalError, OSError):
                _unpark(store, path)
                raise
            (store / PARKED).unlink(missing_ok=True)
            profile_name, profile_config = _as_started(found, name, config, store)
            _launch(
                profile_name,
                profiles.resolve(profile_name, profile_config),
                profile_config,
                RESTART_START_SECONDS,
            )
            if service(store, path)["state"] == "older":
                raise LocalError("daemon_start_failed")
        except (LocalError, OSError) as exc:
            code = exc.code if isinstance(exc, LocalError) else type(exc).__name__
            _mark(store, "failed", error=code)
            print(f"memoryking: restart on {__version__} failed: {code}", flush=True)
            return False
        print(
            f"memoryking: restarted on {__version__} (was {found['version'] or 'before 0.10'})",
            flush=True,
        )
        (store / RESTART).unlink(missing_ok=True)  # last: the callers that wait go on now
        return True
    finally:
        os.close(lock)


def _runs(found: dict[str, Any]) -> None:
    """Refuse to stop a working service for a package that cannot start: an install under way
    or missing a dependency, or one that is not newer after all."""
    try:
        done = subprocess.run(
            [*own_python(), "memoryking", "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        raise LocalError("daemon_start_failed") from None
    ours = version_key(done.stdout.strip().rpartition(" ")[2])
    theirs = version_key(found["version"])
    if done.returncode != 0 or ours is None or (theirs is not None and ours <= theirs):
        raise LocalError("daemon_start_failed")


def _as_started(
    found: dict[str, Any], name: str, config: Path | None, store: Path
) -> tuple[str, Path | None]:
    """The profile the service ran with, when it still names this store and allows starting:
    several profiles share a store, and another one may lack its dashboard port."""
    try:
        was = str(found.get("profile"))
        where = Path(found["config"]) if found.get("config") else None
        if where is None or where.is_absolute():
            profile = profiles.resolve(was, where)
            if Path(profile["store"]).resolve() == store.resolve() and profile.get("autostart"):
                return was, where
    except (LocalError, OSError):
        pass
    return name, config


def _finish_requests(store: Path, path: Path) -> None:
    """Let a service of a release before 0.10 finish what it has in hand: those cut requests
    off when they stopped. Its socket is moved aside, so that new clients wait for the new
    service, until the kernel lists no connection to it (Linux, the only system on which such
    a service is recognised)."""
    where = path.parent.resolve()
    os.replace(path, store / PARKED)
    deadline = time.monotonic() + PARK_SECONDS
    idle = 0
    while time.monotonic() < deadline and idle < 2:
        rows = Path("/proc/net/unix").read_text(errors="replace").splitlines()[1:]
        # Num RefCount Protocol Flags Type St Inode Path; the listening socket has the
        # accept flag, each connection to it the same path and no such flag.
        open_ones = [
            fields
            for fields in (row.split(None, 7) for row in rows)
            if len(fields) == 8
            and fields[3] == "00000000"
            and fields[7].endswith("/" + path.name)
            and Path(fields[7]).parent.resolve() == where
        ]
        idle = 0 if open_ones else idle + 1
        time.sleep(0.05)


def _unpark(store: Path, path: Path) -> None:
    """Put back the socket of a service whose restart ended before it was stopped."""
    parked = store / PARKED
    if parked.exists() and not path.exists():
        if alive(parked):
            os.replace(parked, path)
        else:
            parked.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restart an older service (internal).")
    parser.add_argument("--profile", required=True)
    parser.add_argument("--config", type=Path)
    args = parser.parse_args(argv)
    return 0 if restart(args.profile, args.config) else 1


if __name__ == "__main__":
    raise SystemExit(main())
