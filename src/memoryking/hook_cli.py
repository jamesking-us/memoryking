"""`memoryking hook`, without the rest of the CLI.

A host runs a hook command on every session start, prompt, finished turn, compaction and session end,
so its start-up is paid each time. `python -m memoryking.hook_cli ARGS` accepts exactly
the arguments of `memoryking ARGS` for the `hook` command (the global options, then
`hook KIND ...`) and runs the same code, but imports only what a hook needs: not the
store, the dashboard or the other commands. `memoryking hook ...` still works and runs
this module's `run`.

The global options defined here (`--profile`, `--config`, `--relay`, `--relay-python`,
`--binding`) and the relay and autostart steps are shared with `memoryking.__main__`.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from memoryking import hook_log, hook_spool, profiles
from memoryking.adapters import local_client, platform_support
from memoryking.domain.local import LocalError
from memoryking.relay_client import connect

BINDING_HELP = (
    "Where this session works, such as environment=prod; repeatable. Also "
    "MEMORYKING_BINDINGS and the named profile's bindings"
)
KINDS = ("session-start", "pre-compact", "session-end", "prompt", "turn")


# How long a hook waits when the running service is older than this package and is restarted
# (`daemon.ensure`), within the time its host gives it. The prompt hook asks for the restart
# and goes on: the old service may still answer, and its own deadline ends a lookup that finds
# neither. A session end has too little time for a restart and is not repeated, so it uses the
# service there is and leaves the restart to the next caller.
RESTART_WAIT: dict[str, float | None] = {
    "session-start": 15.0,
    "pre-compact": 5.0,
    "prompt": 0.0,
    "session-end": None,
}


TURN_OFF = "MEMORYKING_TURN_HOOK"  # set to 0, off, false or no to save nothing after each turn


def turn_wanted(environ: dict[str, str] | None = None) -> bool:
    """False when `MEMORYKING_TURN_HOOK` turns the after-turn capture off for this session."""
    env = os.environ if environ is None else environ
    return env.get(TURN_OFF, "").strip().lower() not in {"0", "off", "false", "no"}


def light(launcher: list[str]) -> list[str]:
    """The same launcher, pointed at this module: `-m memoryking` becomes
    `-m memoryking.hook_cli`, the `memoryking` command `memoryking-hook`; anything else as is."""
    if launcher == ["memoryking"]:
        return ["memoryking-hook"]
    if launcher[-2:] == ["-m", "memoryking"]:
        return [*launcher[:-1], "memoryking.hook_cli"]
    return list(launcher)


def add_binding(parser: Any) -> None:
    parser.add_argument(
        "--binding", action="append", default=[], metavar="KEY=VALUE", help=BINDING_HELP
    )


def add_global_arguments(parser: argparse.ArgumentParser) -> None:
    """The options that come before the command, shared with `memoryking`."""
    parser.add_argument(
        "--profile",
        default=os.environ.get("MEMORYKING_PROFILE"),
        help="Named store from the profiles config; fills omitted --store, --control, "
        "--socket and --credential (MEMORYKING_PROFILE)",
    )
    parser.add_argument(
        "--config", type=Path, help="Profiles file; default ~/.memoryking/config.toml"
    )
    parser.add_argument(
        "--relay",
        default=os.environ.get("MEMORYKING_RELAY"),
        help="Reach the daemon through a relay on the store's side: wsl:DISTRO or "
        "docker:CONTAINER; --socket and --credential are then paths on that side "
        "(MEMORYKING_RELAY)",
    )
    parser.add_argument(
        "--relay-python",
        default=os.environ.get("MEMORYKING_RELAY_PYTHON"),
        help="Python with MemoryKing on the store's side; default the one `memoryking setup` "
        "installs (WSL) or the image's python (container) (MEMORYKING_RELAY_PYTHON)",
    )
    parser.add_argument(
        "--relay-profile",
        default=os.environ.get("MEMORYKING_RELAY_PROFILE"),
        help="Named profile on the store's side that gives the relay its socket and "
        "credential and starts the daemon on demand; no path then crosses to this side "
        "(MEMORYKING_RELAY_PROFILE)",
    )


def add_hook_arguments(hk: argparse.ArgumentParser) -> None:
    hk.add_argument("kind", choices=KINDS)
    hk.add_argument("--host", choices=("claude", "codex", "grok"), help="Host that is calling")
    hk.add_argument("--socket", type=Path)
    hk.add_argument("--credential", type=Path)
    hk.add_argument("--project", help="Default: MEMORYKING_PROJECT")
    hk.add_argument(
        "--per-folder",
        action="store_true",
        help="The project is the folder the session runs in (its repository), made the first "
        "time it is seen; instead of --project",
    )
    hk.add_argument(
        "--user-level",
        action="store_true",
        help="This hook is installed for the user, not for a directory: it stays silent in a "
        "directory that has hooks of its own (written by `memoryking setup --per-folder`)",
    )
    hk.add_argument("--task", help="Resume this task at start; checkpoint it before loss")
    hk.add_argument(
        "--query", help="Briefing query at session start; default: the query-free session start"
    )
    hk.add_argument(
        "--budget",
        type=int,
        help="Briefing token budget; default 6000 at session start, 2000 for the prompt hook; "
        "with --host codex less, so that Codex passes the text on whole",
    )
    hk.add_argument(
        "--limit",
        type=int,
        help="prompt hook: closest records considered (default and most 32); the budget decides how many show",
    )
    hk.add_argument(
        "--floor",
        type=int,
        help="prompt hook: lowest lexical score, in millionths, an item may have (default 300000)",
    )
    hk.add_argument(
        "--deadline",
        type=float,
        help="prompt hook: seconds before the lookup is abandoned and nothing is added (default 1.5)",
    )
    hk.add_argument(
        "--tools",
        choices=("mcp", "cli"),
        help="How the agent reaches memory; the session-start note then names the tools to "
        "save with (hooks installed by `memoryking setup` pass mcp)",
    )
    hk.add_argument(
        "--third-party",
        action="store_true",
        default=None,
        help="prompt hook: also show text a third party wrote (tool results and errors, "
        "fetched pages), fenced and labelled; default off (or MEMORYKING_HOOK_THIRD_PARTY=1)",
    )
    hk.add_argument(
        "--lines-budget",
        type=int,
        help="prompt hook: tokens for the lines below the page that hold the prompt's own "
        "words (one line search; default 1000, 0 leaves them out, as MEMORYKING_HOOK_LINES=off)",
    )
    hk.add_argument(
        "--no-user-preferences",
        action="store_true",
        help="pre-compact and session-end: do not add a standing personal preference the user "
        "stated to their own memory (or MEMORYKING_USER_PREFERENCES=off)",
    )
    hk.add_argument(
        "--background",
        action="store_true",
        help="turn: the host runs this hook without waiting for it (Claude Code `async`), so "
        "the capture may take longer than a turn's end is allowed to",
    )
    add_binding(hk)
    hk.add_argument("--spool", help=argparse.SUPPRESS)  # internal: finish a recorded session end
    hk.add_argument(
        "--strict", action="store_true", help="Exit non-zero on error instead of only logging"
    )


def attach_relay(args: argparse.Namespace) -> None:
    """Send this command's requests through a relay; the token stays on the store's side."""
    if not hasattr(args, "socket"):
        raise LocalError("relay_invalid")
    folder, seconds = relayed_folder(args)
    endpoint, credential = connect(
        args.relay,
        args.socket,
        args.credential,
        args.relay_python,
        args.relay_profile,
        folder=folder,
        folder_seconds=seconds,
    )
    atexit.register(endpoint.close)
    args.socket = endpoint
    if hasattr(args, "credential"):
        args.credential = credential


def autostart(args: Any) -> None:
    """Start the profile's daemon when a command needs its socket and the profile allows it."""
    if (
        not args.profile
        or args.command in {"doctor", "stop"}
        or getattr(args, "socket", None) is None
        or getattr(args, "store", None) is not None
    ):
        return
    profile = profiles.resolve(args.profile, args.config)
    if profile.get("autostart") and Path(args.socket) == Path(profile["socket"]):
        from memoryking import daemon

        seconds: float | None = daemon.RESTART_SECONDS
        if args.command == "hook" and not args.spool:
            seconds = RESTART_WAIT.get(args.kind, 0)
        notice = daemon.restart_notice(
            daemon.ensure(args.profile, args.config, seconds=seconds), args.profile
        )
        if notice:
            print(notice, file=sys.stderr)


def foreign_host(args: argparse.Namespace, raw: str, environ: dict[str, str] | None = None) -> bool:
    """True when another host runs this hook than the one it was installed for, or at a moment
    it is not for. Grok Build also reads Claude Code's hook settings and sets `GROK_HOOK_EVENT`
    for every hook it runs, so a Claude Code (or Codex) hook it runs says and saves nothing: the
    session would be stored under the wrong host, and twice when Grok Build has hooks of its own.
    Grok Build also fires a `Stop` when the session closes (`reason` `channel_closed` or
    `shutdown`, beside `SessionEnd`); only a turn that ended (`end_turn`) is a turn."""
    env = os.environ if environ is None else environ
    if args.host in ("claude", "codex") and env.get("GROK_HOOK_EVENT"):
        return True
    if args.host == "grok" and args.kind == "turn" and raw.strip():
        try:
            event = json.loads(raw)
        except ValueError:
            return False
        reason = event.get("reason") if isinstance(event, dict) else None
        return isinstance(reason, str) and reason != "end_turn"
    return False


def silent(args: argparse.Namespace, raw: str, argv: list[str]) -> bool:
    """True when this user-level hook must say and save nothing because the session's
    directory has MemoryKing hooks of its own, which then brief and save once, or because
    another host runs it (`foreign_host`). Any trouble deciding means not silent, as before."""
    try:
        from memoryking import host_hooks

        if args.host is None:
            return False
        if foreign_host(args, raw):
            return True
        event = host_hooks.read_event(raw)
        return host_hooks.defers_to_directory(
            args.host, Path(event["cwd"]), Path.home(), argv, args.user_level
        )
    except (LocalError, OSError, ValueError, KeyError):
        return False


def session_directory(args: argparse.Namespace, event: dict[str, Any]) -> str:
    """The directory the host started the session in, when it says so, as the bridge uses: a
    command that moves to another repository mid-session must not move the hooks to that
    repository's project while the memory tools stay with this one."""
    started_in = os.environ.get("CLAUDE_PROJECT_DIR") if args.host == "claude" else None
    return str(started_in or event["cwd"])


def relayed_folder(args: argparse.Namespace) -> tuple[str | None, float | None]:
    """For a per-folder hook through a relay (Windows): the session's folder, resolved here
    and encoded, for the relay to find or make its project on the store side; and how long
    that may take (a prompt hook's deadline). (None, None) for any other hook."""
    if not getattr(args, "per_folder", False):
        return None, None
    from memoryking import folders, host_hooks

    raw = getattr(args, "stdin_text", None)
    if raw is None:  # `memoryking hook` reaches here before it read the event: read it now
        raw = "" if sys.stdin.isatty() else platform_support.read_stdin_text()
        args.stdin_text = raw
    event = host_hooks.read_event(raw)
    key = folders.session_key(session_directory(args, event))
    if not folders.is_windows_key(key):
        raise LocalError("per_folder_unsupported")  # through a relay only from Windows
    seconds = None
    if args.kind == "prompt":
        seconds = args.deadline if args.deadline is not None else host_hooks.PROMPT_DEADLINE
    return folders.encode_key(key), seconds


def folder_project(args: argparse.Namespace, event: dict[str, Any], timeout: float = 10.0) -> str:
    """The project of the folder the session runs in, made when it is new."""
    from memoryking import folders
    from memoryking.relay_client import RelayEndpoint

    if args.relay:
        # The relay found or made it on the store side, before it served (`relayed_folder`).
        if not isinstance(args.socket, RelayEndpoint):
            raise LocalError("per_folder_unsupported")
        return args.socket.folder_project()
    if args.socket is None or not isinstance(args.credential, Path):
        raise LocalError("per_folder_unsupported")
    record = folders.Folders.for_credential(args.socket, args.credential)
    folder = folders.repository_root(session_directory(args, event))
    return record.project_for(folder, timeout=timeout)


def run(args: argparse.Namespace) -> int:
    """The `hook` command once its connection is resolved; never fails unless --strict."""
    from memoryking import host_hooks

    hook_log.note(args)
    try:
        raw = getattr(args, "stdin_text", None)
        if raw is None:
            raw = "" if sys.stdin.isatty() else platform_support.read_stdin_text()
        payload = host_hooks.read_event(raw)
        project = args.project
        remaining = args.deadline if args.deadline is not None else host_hooks.PROMPT_DEADLINE
        if args.per_folder:
            if args.kind == "prompt":
                # The prompt hook has a hard deadline, grant included: what is not done by
                # then is left for the next hook, and this prompt gets nothing added.
                started = time.monotonic()
                found: dict[str, Any] = {}

                def make() -> None:
                    try:
                        found["project"] = folder_project(args, payload, remaining)
                    except Exception as exc:
                        found["error"] = exc

                worker = threading.Thread(target=make, daemon=True)
                worker.start()
                worker.join(remaining)
                if worker.is_alive():
                    raise LocalError("deadline_exceeded")
                if "error" in found:
                    raise found["error"]
                project = found["project"]
                remaining = max(0.1, remaining - (time.monotonic() - started))
            else:
                project = folder_project(args, payload)
        where = {
            "socket": args.socket,
            "credential": args.credential,
            "project": project,
            "profile": args.profile,
            "config": args.config,
        }
        # What the host passes on whole of a hook's text, unless the command names a budget.
        whole = host_hooks.HOST_BYTES.get(str(args.host or payload.get("host") or ""))
        if args.budget is not None or args.lines_budget is not None:
            whole = None
        if args.kind == "prompt":
            chosen: dict[str, Any] = {
                key: value
                for key, value in (
                    ("budget", args.budget),
                    ("limit", args.limit),
                    ("floor", args.floor),
                    ("deadline", remaining if args.per_folder else args.deadline),
                    ("third_party", args.third_party),
                    ("lines", args.lines_budget),
                )
                if value is not None
            }
            text = host_hooks.prompt(
                payload,
                binding=args.binding,
                host=args.host,
                tools=args.tools,
                max_bytes=whole,
                **chosen,
                **where,
            )
            hook_log.note(chars=len(text))
            sys.stdout.write(text)
        elif args.kind == "session-start" and args.host == "grok":
            # Grok Build does not give this output to its model: the hook only restarts the
            # captures a killed hook left behind (after `run`, as for every host).
            pass
        elif args.kind == "session-start":
            text = host_hooks.session_start(
                payload,
                query=args.query,
                task=args.task,
                budget=args.budget or 6000,
                binding=args.binding,
                tools=args.tools,
                host=args.host,
                max_bytes=whole,
                **where,
            )
            hook_log.note(chars=len(text))
            sys.stdout.write(text)
        else:
            timing: dict[str, Any] = {}
            if args.kind == "turn" and args.background:
                # Nobody waits for this hook: let the host finish writing the turn first.
                timing = {
                    "budget": host_hooks.TURN_BACKGROUND_SECONDS,
                    "limit": host_hooks.turn_end(payload, host_hooks.TURN_SETTLE_SECONDS),
                }
            summary = host_hooks.save(
                payload,
                args.kind,
                host=args.host,
                task=args.task,
                user_preferences=False if args.no_user_preferences else None,
                **timing,
                **where,
            )
            print(json.dumps(summary), file=sys.stderr)
            words = getattr(args, "words", None)
            if (
                summary.get("remaining")
                and words
                and not args.relay
                and hook_spool.eligible(args, remainder=True)
            ):
                # Time ran out before the whole transcript was stored: a worker, which the
                # host does not stop, stores the rest from where this run ended.
                hook_spool.hand_off(args, words)
    except (LocalError, OSError, ValueError, KeyError) as exc:
        code = exc.code if isinstance(exc, LocalError) else type(exc).__name__
        hook_log.note(code=code)
        print(f"memoryking hook {args.kind}: {code}", file=sys.stderr)
        if args.strict:
            return 1
    return 0


class QuietParser(argparse.ArgumentParser):
    """A parser that raises `ValueError` on a bad command line instead of exiting."""

    def error(self, message: str) -> Any:
        raise ValueError(message)


def build_parser(parser_class: type[argparse.ArgumentParser] = argparse.ArgumentParser) -> Any:
    parser = parser_class(prog="memoryking", description=__doc__.split("\n")[0])
    add_global_arguments(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    add_hook_arguments(
        commands.add_parser(
            "hook", help="Run as a host hook: read the host's event JSON on stdin, never fail"
        )
    )
    return parser


def command_word(words: list[str]) -> str | None:
    """The command of a `memoryking` command line: its first word after the options that come
    before the command, each of which takes a value."""
    at = 0
    while at < len(words):
        word = words[at]
        if not word.startswith("-"):
            return word
        at += 1 if "=" in word or word in ("-h", "--help", "--version") else 2
    return None


def never_two(run_it: Callable[[], int], words: list[str]) -> int:
    """Run a hook and never return exit code 2, whatever went wrong.

    A host reads exit code 2 from a hook as "stop, do not do this", with the hook's stderr as
    the reason: Claude Code's hooks reference says it blocks the user's prompt
    (`UserPromptSubmit`), blocks a compaction (`PreCompact`) and keeps a turn going (`Stop`).
    A memory hook never decides any of that. A store that is gone, an unknown profile or a
    command line it cannot parse is reported on stderr, and the hook exits 0, or 1 with
    `--strict`. How long the run took and the code it failed with go into the hooks' log
    (`hook_log`)."""
    started = time.monotonic()
    try:
        status = run_it()
    except SystemExit as exc:
        status = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        hook_log.finish(started)
    if status == 2:
        return 1 if "--strict" in words else 0
    return status


def main(argv: list[str] | None = None) -> int:
    words = list(sys.argv[1:] if argv is None else argv)
    return never_two(lambda: _main(argv), words)


def _main(argv: list[str] | None = None) -> int:
    platform_support.utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        profiles.apply(args, args.profile, args.config)
        words = list(sys.argv[1:] if argv is None else argv)
        if args.per_folder and args.project:
            raise LocalError("invalid_request")
        if args.kind == "turn" and not turn_wanted():
            return 0  # MEMORYKING_TURN_HOOK=off: nothing is saved after each turn
        if not args.spool:
            args.stdin_text = "" if sys.stdin.isatty() else platform_support.read_stdin_text()
            if silent(args, args.stdin_text, words):
                return 0
        hook_log.note(args)
        if args.relay:
            attach_relay(args)
        else:
            if hook_spool.eligible(args) and hook_spool.hand_off(args, words):
                return 0  # a worker does the capture; see `hook_spool`
            if args.kind == "turn" and not args.spool:
                # Nor for a restart: a request then finds no service, and the text is stored by
                # the next save hook.
                local_client.restart_wait = 5.0 if args.background else 0.0
            if args.kind != "turn" or args.spool:
                # A turn's capture done here has a second at most: it does not wait for a
                # daemon to start, and leaves what it could not store to the next save hook.
                autostart(args)
    except LocalError as exc:
        # Exactly what `memoryking hook` reports when the connection cannot be resolved.
        hook_log.note(code=exc.code)
        from memoryking import daemon
        from memoryking.domain.hints import hint

        extra = dict(exc.detail)
        if exc.code == "transport_unavailable" and "start" not in extra:
            extra["start"] = daemon.start_hint(args.profile)
        print(json.dumps({"error": exc.code, "hint": hint(exc.code), **extra}), file=sys.stderr)
        return 2
    except (OSError, ValueError):
        from memoryking.domain.hints import hint

        code = "local_io_or_configuration_error"
        hook_log.note(code=code)
        print(json.dumps({"error": code, "hint": hint(code)}), file=sys.stderr)
        return 2
    if args.spool:
        return hook_spool.finish(
            args, Path(args.spool), list(sys.argv[1:] if argv is None else argv)
        )
    args.words = words
    status = run(args)
    if args.kind == "session-start":
        hook_spool.replay(args)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
