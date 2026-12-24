"""Bounded MCP stdio bridge for the implemented local memory tools, with no provider calls.

The default `lean` profile serves a few flat tools and returns what a model should read
(the Markdown briefing, a one-line confirmation) as the text block alone, because some
hosts show a model only `structuredContent`; `--profile full` serves the schema-heavy catalog whose
text block is the canonical JSON envelope, as before.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from time import monotonic
from typing import Any, BinaryIO, Callable

from memoryking import daemon, profiles, session_bindings
from memoryking.adapters import mcp_common
from memoryking.adapters.mcp_common import LEAN_VALIDATORS
from memoryking.command_line import Parser
from memoryking.contracts.canonical import ContractError, canonical_bytes, load_strict
from memoryking.domain.hints import hint
from memoryking.domain.local import LocalError
from memoryking.observability import failure
from memoryking.relay_client import connect
from memoryking.sdk import LocalClient

INPUT_LIMIT = 262144
__all__ = ["INPUT_LIMIT", "LEAN_VALIDATORS", "StdioBridge", "main"]


class StdioBridge:
    def __init__(
        self,
        client: LocalClient | Callable[[], LocalClient],
        profile: str = "lean",
        chat_review: bool = False,
        restart: Callable[[], bool] | None = None,
    ):
        if profile not in mcp_common.PROFILES:
            raise LocalError("invalid_request")
        # A callable builds the client on the first tool call: with one setup for every
        # folder, the project is the session's folder, and is made when first used.
        self._client = client if isinstance(client, LocalClient) else None
        self._open = None if isinstance(client, LocalClient) else client
        self.profile = profile
        self.chat_review = chat_review
        # Called when the daemon is gone; True when it started it again, so a call that
        # never reached it can be retried once.
        self.restart = restart
        self.initialized = False
        self.ready = False

    @property
    def client(self) -> LocalClient:
        if self._client is None:
            assert self._open is not None
            self._client = self._open()
        return self._client

    def tools(self) -> list[dict[str, Any]]:
        return mcp_common.catalog(self.profile, self.chat_review)

    @staticmethod
    def error(identifier: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}

    @staticmethod
    def result(identifier: Any, value: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": identifier, "result": value}

    def handle(self, value: Any) -> dict[str, Any] | None:
        if (
            not isinstance(value, dict)
            or value.get("jsonrpc") != "2.0"
            or not isinstance(value.get("method"), str)
        ):
            return self.error(None, -32600, "invalid_request")
        identifier = value.get("id")
        notification = "id" not in value
        if not notification and (
            isinstance(identifier, bool) or not isinstance(identifier, (str, int))
        ):
            return self.error(None, -32600, "invalid_request")
        method, params = value["method"], value.get("params", {})
        if not isinstance(params, dict):
            return None if notification else self.error(identifier, -32602, "invalid_params")
        if notification:
            if method == "notifications/initialized" and self.initialized:
                self.ready = True
            return None
        if method == "ping":
            return self.result(identifier, {})
        if method == "initialize":
            info = params.get("clientInfo")
            if (
                self.initialized
                or not isinstance(params.get("protocolVersion"), str)
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(info, dict)
                or not isinstance(info.get("name"), str)
                or not isinstance(info.get("version"), str)
            ):
                return self.error(identifier, -32602, "invalid_initialization")
            self.initialized = True
            return self.result(
                identifier,
                {
                    "protocolVersion": mcp_common.negotiate(params["protocolVersion"]),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": mcp_common.server_info("memoryking-local"),
                    "instructions": mcp_common.INSTRUCTIONS[self.profile],
                },
            )
        if not self.ready:
            return self.error(identifier, -32000, "not_initialized")
        if method == "tools/list":
            if params.get("cursor") is not None:
                return self.error(identifier, -32602, "invalid_cursor")
            return self.result(identifier, {"tools": self.tools()})
        if method != "tools/call":
            return self.error(identifier, -32601, "method_not_found")
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return self.error(identifier, -32602, "invalid_params")
        try:
            result = self.run(name, arguments)
        except LocalError as exc:
            return self.error(identifier, -32602, exc.code)
        return self.result(identifier, result)

    def run(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """One tool call as an MCP result; a refusal is a result marked as an error."""
        try:
            self.client  # noqa: B018 - opens the folder's project on first use
        except LocalError as exc:
            return mcp_common.refusal(exc)
        result = mcp_common.run_tool(
            self.client, self.profile, name, arguments, chat_review=self.chat_review
        )
        if (
            result["isError"]
            and result["structuredContent"]["error"] == "transport_unavailable"
            and self.restart is not None
            and self.restart()
        ):
            result = mcp_common.run_tool(
                self.client, self.profile, name, arguments, chat_review=self.chat_review
            )
        return result

    def serve(self, incoming: BinaryIO, outgoing: BinaryIO) -> None:
        response: dict[str, Any] | None
        while raw := incoming.readline(INPUT_LIMIT + 1):
            started = monotonic()
            if len(raw) > INPUT_LIMIT or not raw.endswith(b"\n"):
                # Drain one overlong frame with bounded memory, never dispatch a partial frame.
                while not raw.endswith(b"\n") and raw:
                    raw = incoming.readline(INPUT_LIMIT + 1)
                response = self.error(None, -32600, "request_too_large_or_unframed")
            else:
                try:
                    value = load_strict(raw.removesuffix(b"\n"))
                    response = self.handle(value)
                except ContractError:
                    response = self.error(None, -32700, "parse_error")
                except Exception as exc:
                    failure("stdio", exc)
                    response = self.error(None, -32603, "internal_error")
            if response is not None:
                if (
                    monotonic() - started >= 5
                    and "content" in response.get("result", {})
                    and not response["result"].get("isError")
                ):
                    response = self.result(
                        response["id"],
                        {
                            "content": [{"type": "text", "text": '{"error":"release_expired"}'}],
                            "isError": True,
                        },
                    )
                outgoing.write(canonical_bytes(response) + b"\n")
                outgoing.flush()


def relayed_client(args: argparse.Namespace) -> Callable[[], LocalClient]:
    """The client of a per-folder bridge whose store is behind a relay (Windows). The folder is
    the session's (CLAUDE_PROJECT_DIR, else this process's directory), resolved here; the
    relay, started on the first tool call as a local bridge resolves its folder then, finds or
    makes the folder's project on the store side and names it in its handshake."""
    from memoryking import folders

    def client() -> LocalClient:
        key = folders.session_key(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        if not folders.is_windows_key(key):
            raise LocalError("per_folder_unsupported")  # through a relay only from Windows
        endpoint, credential = connect(
            args.relay,
            args.socket,
            args.credential,
            args.relay_python,
            args.relay_profile,
            folder=folders.encode_key(key),
        )
        try:
            project = endpoint.folder_project()
        except LocalError:
            endpoint.close()
            raise
        bindings = session_bindings.resolve(args.binding, profile=args.store_profile)
        return LocalClient(endpoint, credential, project, bindings=bindings)

    return client


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(description=__doc__)
    parser.add_argument("--socket", type=Path, help="Default: the store profile's socket")
    parser.add_argument("--credential", type=Path, help="Default: the store profile's credential")
    parser.add_argument("--project", help="The project; with --per-folder, omit it")
    parser.add_argument(
        "--per-folder",
        action="store_true",
        help="The project is the folder the session runs in (CLAUDE_PROJECT_DIR when the host "
        "sets it, else this process's directory); `memoryking folders` lists and changes them",
    )
    parser.add_argument(
        "--relay",
        default=os.environ.get("MEMORYKING_RELAY"),
        help="Reach the daemon through a relay: wsl:DISTRO or docker:CONTAINER; --socket "
        "and --credential are then paths on that side (MEMORYKING_RELAY)",
    )
    parser.add_argument(
        "--relay-python",
        default=os.environ.get("MEMORYKING_RELAY_PYTHON"),
        help="Python with MemoryKing on the relay's side (MEMORYKING_RELAY_PYTHON)",
    )
    parser.add_argument(
        "--relay-profile",
        default=os.environ.get("MEMORYKING_RELAY_PROFILE"),
        help="Named profile on the relay's side: its socket, credential and on-demand "
        "daemon start (MEMORYKING_RELAY_PROFILE)",
    )
    parser.add_argument(
        "--profile",
        choices=("full", "lean"),
        default="lean",
        help="Tool set. lean (default): flat tools for a model (remember, recall, "
        "save_progress, resume, hand_off, propose, correct, forget, fetch, feedback, "
        "recent, and confirm with --allow-chat-review). full: the schema-heavy catalog "
        "for programs",
    )
    parser.add_argument(
        "--allow-chat-review",
        action="store_true",
        help="Let the lean `confirm` tool record the user's accept or reject of a proposal "
        "through this agent. Off by default; the credential must also hold the review "
        "capability. Decisions are recorded as confirmed in chat, naming the proposer.",
    )
    parser.add_argument(
        "--binding",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Where this session works, such as environment=prod; repeatable. Also "
        "MEMORYKING_BINDINGS and a named store profile (--store-profile)",
    )
    parser.add_argument(
        "--store-profile",
        help="Named store profile whose `bindings` apply (default MEMORYKING_PROFILE)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        name = args.store_profile or os.environ.get("MEMORYKING_PROFILE")
        if args.per_folder == bool(args.project):
            raise LocalError("project_required" if not args.per_folder else "invalid_request")
        if args.relay and args.per_folder:
            # Windows, one project per folder: the relay starts on the first tool call, asked
            # for this session's folder, and the store side finds or makes its project there.
            StdioBridge(relayed_client(args), args.profile, args.allow_chat_review).serve(
                sys.stdin.buffer, sys.stdout.buffer
            )
            return 0
        if args.relay:
            # One relay for the bridge's lifetime: its start-up is paid once. With
            # --relay-profile the store side finds its socket and credential itself.
            name = None
            args.socket, args.credential = connect(
                args.relay, args.socket, args.credential, args.relay_python, args.relay_profile
            )
        if name and (args.socket is None or args.credential is None):
            resolved = profiles.resolve(name)
            args.socket = args.socket or Path(resolved["socket"])
            args.credential = args.credential or Path(resolved["credential"])
        if args.socket is None or args.credential is None:
            raise LocalError("socket_required" if args.socket is None else "credential_required")
        bindings = session_bindings.resolve(args.binding, profile=args.store_profile)
        restart = None
        if not args.relay and name and profiles.resolve(name).get("autostart"):
            # The profile lets the bridge start the daemon, and restart an older one. The wait
            # ends before a host gives up on a tool server that does not answer.
            notice = daemon.restart_notice(daemon.ensure(name, seconds=15.0), name)
            if notice:
                print(notice, file=sys.stderr, flush=True)

            def restart() -> bool:
                # Whoever started it: the request never reached a service, so it is sent again.
                daemon.ensure(name, seconds=15.0)
                return True

        client: Any
        if args.per_folder:
            from memoryking import folders

            record = folders.Folders.for_credential(args.socket, args.credential)

            def client() -> LocalClient:
                folder = folders.repository_root(
                    os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
                )
                project = record.project_for(folder)
                return LocalClient(args.socket, args.credential, project, bindings=bindings)

        else:
            client = LocalClient(args.socket, args.credential, args.project, bindings=bindings)
        StdioBridge(client, args.profile, args.allow_chat_review, restart).serve(
            sys.stdin.buffer, sys.stdout.buffer
        )
    except (LocalError, OSError, ContractError) as exc:
        code = exc.code if isinstance(exc, LocalError) else "transport_unavailable"
        detail = dict(exc.detail) if isinstance(exc, LocalError) else {}
        print(json.dumps({"error": code, "hint": hint(code), **detail}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
