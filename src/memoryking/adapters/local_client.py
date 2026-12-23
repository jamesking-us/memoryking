"""The client end of the local daemon's socket, with nothing of the store imported.

A hook, the relay and the SDK send requests through `request`; importing the daemon's
module (`local_ipc`) would load every store adapter first, which a short-lived hook pays
for on every call. `local_ipc` re-exports these names unchanged.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from memoryking.adapters.platform_support import (
    owned_by_current_user,
    process_alive,
    unix_stream_socket,
)
from memoryking.contracts.canonical import canonical_bytes, load_strict
from memoryking.domain.local import LocalError
from memoryking.relay_client import RelayEndpoint

WIRE_LIMIT = 262144
# Public fields a refusal may carry beside `error` and `hint`.
REPLY_DETAIL = ("required_capability", "path", "problem", "expected", "missing")


# Where a client sends requests: the daemon's socket, or a relay to it (relay_client).
Socket = Path | RelayEndpoint


def own_socket(path: Path) -> bool:
    """Whether the socket belongs to this user (the administrator may use anyone's)."""
    owner = path.stat().st_uid
    return owned_by_current_user(owner) or owned_by_current_user(0)


# Beside the socket while an older service is being restarted on a newer version (`daemon`).
RESTART = "daemon.restart"
RESTART_LIMIT = 180.0  # seconds after which a restart that never ended is ignored
# How long a request that found no service waits for a restart under way. The service itself
# and hooks with little time set it lower.
restart_wait = 20.0


def read_marker(store: Path) -> dict[str, Any] | None:
    try:
        value = json.loads((store / RESTART).read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or not isinstance(value.get("at"), (int, float)):
        return None
    return value


def restarting(store: Path) -> bool:
    """Whether a restart of the store's service is under way."""
    marker = read_marker(store)
    if marker is None or marker.get("state") != "running":
        return False
    age = abs(time.time() - marker["at"])
    pid = marker.get("pid")
    # The process that asked may be gone before the one that restarts has written its own pid.
    return age < 10 or (age < RESTART_LIMIT and isinstance(pid, int) and process_alive(pid))


def request(
    socket_path: Socket, credential: str, operation: str, args: dict[str, Any]
) -> dict[str, Any]:
    if isinstance(socket_path, RelayEndpoint):
        return socket_path.request(credential, operation, args)
    payload = canonical_bytes(
        {"version": 1, "credential": credential, "operation": operation, "args": args}
    )
    if len(payload) + 1 > WIRE_LIMIT:
        raise LocalError("invalid_request")
    deadline = time.monotonic() + restart_wait
    while True:
        try:
            return _exchange(socket_path, payload)
        except LocalError as exc:
            # It never left this process: once the restart is over, send it.
            if (
                exc.code != "transport_unavailable"
                or time.monotonic() >= deadline
                or not restarting(socket_path.parent)
            ):
                raise
        time.sleep(0.05)


def _exchange(socket_path: Path, payload: bytes) -> dict[str, Any]:
    with unix_stream_socket() as stream:
        stream.settimeout(10)
        try:
            # The request carries the credential: never send it to a socket another user made.
            if not own_socket(socket_path):
                raise LocalError("unsafe_socket")
            stream.connect(str(socket_path))
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            # Nothing is listening: the request never left this process, so it is safe to retry.
            raise LocalError("transport_unavailable") from exc
        stream.sendall(payload + b"\n")
        with stream.makefile("rb") as response:
            raw = response.readline(1048577)
        value = load_strict(raw)
        if not isinstance(value, dict):
            raise LocalError("invalid_response")
        if "error" in value:
            raise LocalError(
                value["error"],
                value.get("hint"),
                {k: v for k, v in value.items() if k in REPLY_DETAIL},
            )
        return value
