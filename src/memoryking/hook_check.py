"""Evidence that the hooks setup wrote work as Claude Code runs them, without a model.

`memoryking doctor --replay-hooks` reads the hook commands from Claude Code's settings file
and runs each one the way Claude Code does on Windows: the command string through Git Bash,
and through PowerShell (which Claude Code uses when Git Bash is absent), with the event JSON
on stdin; hooks in the shell-free form (`command` plus `args`) run with no shell, as Claude
Code runs them. It replays two sessions per shell, in order: SessionStart, UserPromptSubmit (timed
against the prompt hook's deadline), PreCompact and SessionEnd with a transcript holding a
fact no earlier session knew, then a second SessionStart and prompt that must both bring
that fact back. It reports pass or fail per step. Nothing calls a model; the fact and the
transcripts are synthetic, and they go into the project's memory as ordinary hook captures.

The relay and its profile are read from those same commands, so this needs no other file.

`--host claude-code` lists Claude Code's hooks and memory tools and compares the stores they use.
`--host codex` and `--host grok-build` check and replay the hooks those hosts run (see their
sections below); `host_findings` gives the store doctor a line per host that has MemoryKing set up.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

EVENTS = {
    "session-start": "SessionStart",
    "prompt": "UserPromptSubmit",
    "pre-compact": "PreCompact",
    "session-end": "SessionEnd",
}
# Installed by default, left out with `--no-turn-hook`: doctor lists it, the replay does not need it.
OPTIONAL = {"turn": "Stop"}
PROMPT_DEADLINE = 1.5


Command = str | list[str]  # a shell string, or the shell-free form's argv

HOST_NAMES = {"codex": "Codex", "grok-build": "Grok Build"}


def on_windows() -> bool:
    return os.name == "nt"


def setup_for(host: str, elsewhere: str) -> str:
    """The setup step doctor names for Codex or Grok Build. On Windows, setup covers Claude
    Code only (its hooks reach the store through the relay) and refuses other hosts, so the
    step there is to run the host inside WSL2 and set it up on that side."""
    if on_windows():
        return (
            f"on Windows, setup covers Claude Code only: run {HOST_NAMES[host]} inside WSL2 "
            f"and `memoryking setup {host}` there"
        )
    return elsewhere


def commands(settings: Path) -> dict[str, Command]:
    """The MemoryKing hook command for each kind, from a Claude Code settings file: the
    string a shell runs, or, for a hook in the shell-free form, `command` plus `args`."""
    config = json.loads(settings.read_text(encoding="utf-8"))
    found: dict[str, Command] = {}
    for event, entries in config.get("hooks", {}).items():
        for entry in entries:
            for hook in entry.get("hooks", []):
                args = hook.get("args")
                line = str(hook.get("command", ""))
                if isinstance(args, list):
                    line = " ".join([line, *map(str, args)])
                if "memoryking" in line and " hook " in line:
                    kind = line.split(" hook ", 1)[1].split()[0]
                    if (EVENTS | OPTIONAL).get(kind) == event:
                        found[kind] = (
                            [str(hook.get("command", "")), *map(str, args)]
                            if isinstance(args, list)
                            else line
                        )
    return found


def relay_of(command: Command) -> dict[str, str]:
    """The relay options a hook command carries (`--relay`, `--relay-profile`, ...)."""
    words = command.split() if isinstance(command, str) else command
    found = {}
    for flag in ("--relay", "--relay-profile", "--relay-python", "--project"):
        if flag in words and words.index(flag) + 1 < len(words):
            found[flag.lstrip("-")] = words[words.index(flag) + 1]
    return found


def git_bash() -> str | None:
    """The bash Claude Code uses on Windows: CLAUDE_CODE_GIT_BASH_PATH, or Git for Windows'.
    Never the `bash.exe` that starts WSL."""
    named = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if named and Path(named).is_file():
        return named
    git = shutil.which("git")
    if git:
        for candidate in (
            Path(git).resolve().parent.parent / "bin" / "bash.exe",
            Path(git).resolve().parent.parent.parent / "bin" / "bash.exe",
        ):
            if candidate.is_file():
                return str(candidate)
    default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
    return str(default) if default.is_file() else None


def shells() -> dict[str, list[str]]:
    """How each shell runs one command string."""
    found: dict[str, list[str]] = {}
    bash = git_bash()
    if bash:
        found["Git Bash"] = [bash, "-c"]
    power = shutil.which("pwsh") or shutil.which("powershell")
    if power:
        found[Path(power).stem] = [power, "-NoProfile", "-NonInteractive", "-Command"]
    if os.name == "posix":
        return {"sh": ["/bin/sh", "-c"]}  # as Claude Code runs a hook on macOS and Linux
    return found


def transcript(path: Path, prompt: str, fact: str) -> None:
    """Lines in the shape Claude Code writes: the prompt, some tool work, a closing message."""
    lines = [
        {"type": "user", "message": {"role": "user", "content": prompt}},
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "I'll check the deploy configuration."},
                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}},
                ],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "deploy.toml"}],
            },
        },
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": fact}]},
        },
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def reported(err: str) -> bool:
    """Whether a hook reported that it could not reach its store (an unknown profile, a store
    that is gone, a command line it cannot parse). A hook exits 0 for these too, so that it
    never fails its host; the replay reads what it wrote on stderr instead."""
    return any(line.lstrip().startswith(('{"error"', "usage: ")) for line in err.splitlines())


def run(shell: list[str], command: Command, event: dict[str, Any]) -> tuple[int, str, str, float]:
    """One hook: a string through `shell`, or the shell-free form's argv with no shell."""
    started = time.monotonic()
    done = subprocess.run(
        [*shell, command] if isinstance(command, str) else command,
        input=json.dumps(event).encode(),
        capture_output=True,
        timeout=120,
        check=False,
    )
    seconds = time.monotonic() - started
    return (
        done.returncode,
        done.stdout.decode("utf-8", errors="replace"),
        done.stderr.decode("utf-8", errors="replace"),
        seconds,
    )


def replay(settings: Path) -> tuple[bool, list[str]]:
    """Two replayed sessions per shell; (all passed, report lines)."""
    found = commands(settings)
    missing = [kind for kind in EVENTS if kind not in found]
    lines = [f"hooks in {settings}: " + ", ".join(sorted(found))]
    if missing:
        return False, [*lines, "FAIL: no MemoryKing hook for " + ", ".join(missing)]
    # Claude Code runs the shell-free form with no shell, so it is replayed once that way.
    shell_free = all(isinstance(command, list) for command in found.values())
    available = {"no shell (command plus args)": []} if shell_free else shells()
    if not available:
        return False, [*lines, "FAIL: neither Git Bash nor PowerShell was found"]
    ok = True
    with tempfile.TemporaryDirectory(prefix="mk-replay-") as tmp:
        for name, shell in available.items():
            tag = uuid.uuid4().hex[:8]
            fact = f"The release-{tag} deploy window opens on Tuesdays at 14:00 UTC, set by ops."
            ask = f"When does the release-{tag} deploy window open?"
            path = Path(tmp) / f"{tag}.jsonl"
            transcript(path, ask, fact)
            first, second = f"replay-{tag}-1", f"replay-{tag}-2"
            base = {"cwd": str(Path.cwd()), "transcript_path": str(path)}
            steps: list[tuple[str, str, dict[str, Any], str | None]] = [
                ("SessionStart", "session-start", {"session_id": first, "source": "startup"}, None),
                ("UserPromptSubmit", "prompt", {"session_id": first, "prompt": ask}, None),
                ("PreCompact", "pre-compact", {"session_id": first, "trigger": "manual"}, None),
                ("SessionEnd", "session-end", {"session_id": first, "reason": "other"}, None),
                (
                    "second SessionStart",
                    "session-start",
                    {"session_id": second, "source": "startup"},
                    f"release-{tag}",
                ),
                (
                    "second UserPromptSubmit",
                    "prompt",
                    # Other wording than the first prompt (the prompt hook leaves out a record
                    # holding the prompt verbatim), in words the fact holds (its relevance
                    # floor wants most of the prompt's terms matched).
                    {
                        "session_id": second,
                        "prompt": f"Is the release-{tag} deploy window on Tuesdays?",
                    },
                    f"release-{tag}",
                ),
            ]
            for label, kind, fields, expect in steps:
                event = {**base, **fields, "hook_event_name": EVENTS[kind]}
                code, out, err, seconds = run(shell, found[kind], event)
                passed = code == 0 and not reported(err) and (expect is None or expect in out)
                note = f"{seconds * 1000:.0f} ms"
                if kind == "prompt":
                    within = seconds <= PROMPT_DEADLINE + 1.0
                    note += f" (deadline {PROMPT_DEADLINE} s for the lookup)"
                    passed = passed and within
                if expect is not None:
                    note += (
                        ", carried the first session's fact" if expect in out else ", fact missing"
                    )
                if not passed and err.strip():
                    note += " | " + err.strip().splitlines()[-1][:160]
                ok = ok and passed
                lines.append(f"{'pass' if passed else 'FAIL'} {name}: {label}: {note}")
    return ok, lines


def settings_files(args: Any) -> list[Path]:
    """Claude Code settings that may hold MemoryKing hooks: the one named, else user and project."""
    if getattr(args, "settings", None):
        return [Path(args.settings)]
    found = [Path.home() / ".claude" / "settings.json", Path.cwd() / ".claude" / "settings.json"]
    return [path for path in found if path.is_file()]


def folder_line(spec: str, profile: str, python: str | None) -> str:
    """Which project this folder has, read from the store side's record of folders. Reading
    only: a folder with no project yet is said so, and none is made (a session opening it makes
    it), so doctor never creates a project or a grant."""
    from types import SimpleNamespace

    from memoryking import folders

    owner = profile.removesuffix("-agent")
    try:
        key = folders.session_key(Path.cwd())
        reply = folders.through_relay(
            SimpleNamespace(relay=spec, relay_profile=owner, relay_python=python), "list"
        )
    except Exception:  # a lookup that fails leaves doctor's other findings as they are
        return "this folder: not looked up (the store side's list of folders could not be read)"
    for item in reply.get("items", []):
        if item.get("folder") == key and item.get("granted"):
            return f"this folder: project {item['project']}"
    return "this folder: no project yet (made when a session opens it)"


# --- Grok Build -------------------------------------------------------------------------
#
# The hook file and the bridge entry `memoryking setup grok-build` writes, replayed with events in
# the shape live Grok Build sessions sent (camelCase keys with Claude's snake_case aliases, the
# event name both ways; a transcript path on every event but a new session's start) and a
# transcript in the shape of its `updates.jsonl` (one Agent Client Protocol update per line, with
# Grok Build's own `_x.ai/session/update` lines between them). Grok Build gives no hook's output
# to its model, so recall is checked where its model gets it: through the memory tools, by
# starting the bridge from Grok Build's config.toml and calling `recall`.

GROK_EVENTS = {
    "session-start": ("SessionStart", "session_start"),
    "turn": ("Stop", "stop"),
    "pre-compact": ("PreCompact", "pre_compact"),
    "session-end": ("SessionEnd", "session_end"),
}
RECALL_SECONDS = 30.0  # the after-turn capture is handed to a background process


def grok_places(cwd: Path) -> tuple[list[Path], list[Path]]:
    """(hook files, config files) where setup writes for Grok Build, the user's first."""
    from memoryking import host_hooks

    home = host_hooks.grok_dir(Path.home())
    return (
        [home / "hooks" / "memoryking.json", cwd / ".grok" / "hooks" / "memoryking.json"],
        [home / "config.toml", cwd / ".grok" / "config.toml"],
    )


def grok_hooks(path: Path) -> dict[str, str]:
    """The MemoryKing hook command for each kind in a Grok Build hook file."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found: dict[str, str] = {}
    for event, entries in (config.get("hooks") or {}).items():
        for entry in entries if isinstance(entries, list) else []:
            for hook in entry.get("hooks", []) if isinstance(entry, dict) else []:
                line = str(hook.get("command", "")) if isinstance(hook, dict) else ""
                if "memoryking" in line and " hook " in line:
                    kind = line.split(" hook ", 1)[1].split()[0]
                    if GROK_EVENTS.get(kind, ("",))[0] == event:
                        found[kind] = line
    return found


def grok_bridge(path: Path) -> list[str] | None:
    """The bridge command of `[mcp_servers.memoryking]` in a Grok Build config.toml."""
    import tomllib

    try:
        entry = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]["memoryking"]
        return [str(entry["command"]), *map(str, entry.get("args", []))]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def grok_event(kind: str, session: str, transcript: Path | None, **more: Any) -> dict[str, Any]:
    """An event as Grok Build sends it on stdin, with the fields live sessions sent: the start of
    a new session (`source` `new`) has no transcript path, a resumed one (`load`) has one; `stop`
    and `session_end` carry a `reason`, `session_start` and `pre_compact` a `source`."""
    pascal, snake = GROK_EVENTS[kind]
    cwd = str(Path.cwd())
    where = {"transcriptPath": str(transcript), "transcript_path": str(transcript)}
    return {
        "hookEventName": snake,
        "hook_event_name": pascal,
        "sessionId": session,
        "session_id": session,
        "cwd": cwd,
        "workspaceRoot": cwd,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **(where if transcript is not None else {}),
        "permissionMode": "default",
        "permission_mode": "default",
        **more,
    }


def acp_transcript(path: Path, session: str, prompt: str, fact: str) -> None:
    """Lines in the shape Grok Build keeps a session in (`updates.jsonl`): the prompt, the start
    hook's run (a Grok Build extension line), the model's reasoning, a message in chunks, a tool
    call and its result, and a closing message in chunks."""

    def update(body: dict[str, Any], method: str = "session/update") -> dict[str, Any]:
        return {
            "timestamp": int(time.time()),
            "timestamp_us": int(time.time() * 1_000_000),
            "method": method,
            "params": {"sessionId": session, "update": body, "_meta": {"eventId": "replay"}},
        }

    def chunks(role: str, text: str) -> list[dict[str, Any]]:
        third = max(1, len(text) // 3)
        parts = [text[:third], text[third : 2 * third], text[2 * third :]]
        return [
            update({"sessionUpdate": role, "content": {"type": "text", "text": part}})
            for part in parts
        ]

    lines = [
        *chunks("user_message_chunk", prompt),
        update(
            {
                "sessionUpdate": "hook_execution",
                "event_name": "session_start",
                "runs": [{"name": "memoryking", "status": {"status": "success", "elapsed_ms": 1}}],
            },
            "_x.ai/session/update",
        ),
        *chunks("agent_thought_chunk", "The user asks about the deploy window."),
        *chunks("agent_message_chunk", "I'll check the deploy configuration."),
        update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "call-1",
                "title": "ls",
                "kind": "execute",
                "status": "pending",
                "rawInput": {"command": "ls"},
            }
        ),
        update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "call-1",
                "status": "completed",
                "content": [
                    {"type": "content", "content": {"type": "text", "text": "deploy.toml"}}
                ],
            }
        ),
        *chunks("agent_message_chunk", fact),
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def bridge_recall(command: list[str], query: str) -> str:
    """Start the bridge as Grok Build does (no shell, in this directory), call `recall` and return
    the text it gave; empty when it could not."""
    return bridge_call(command, "recall", {"query": query})


def bridge_call(command: list[str], tool: str, arguments: dict[str, Any]) -> str:
    """Start the bridge as Grok Build does (no shell, in this directory), call one memory tool and
    return the text it gave; empty when it could not."""
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "memoryking-doctor", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
    ]
    try:
        done = subprocess.run(
            command,
            input="".join(json.dumps(m) + "\n" for m in messages).encode(),
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if reply.get("id") == 2:
            content = reply.get("result", {}).get("content", [])
            return "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return ""


def grok_replay_steps(tag: str, fact: str, path: Path) -> list[tuple[str, str, dict[str, Any]]]:
    """(label, hook kind, event) for each step of the replay: one session as a headless Grok Build
    session ran it live (a start, a turn, a compaction, the `Stop` it sends as it closes, the end),
    then the start of a second session. Each event has the fields the live one had."""
    first, second = f"replay-{tag}-1", f"replay-{tag}-2"
    idle = {"stopHookActive": False, "stop_hook_active": False}
    turn = {
        "promptId": f"replay-{tag}",
        "reason": "end_turn",
        **idle,
        "lastAssistantMessage": fact,
        "last_assistant_message": fact,
        "backgroundTasks": [],
        "sessionCrons": [],
    }
    return [
        ("SessionStart", "session-start", grok_event("session-start", first, None, source="new")),
        ("Stop (a turn ended)", "turn", grok_event("turn", first, path, **turn)),
        ("PreCompact", "pre-compact", grok_event("pre-compact", first, path, source="manual")),
        (
            "Stop (the session closed)",
            "turn",
            grok_event("turn", first, path, reason="shutdown", **idle),
        ),
        ("SessionEnd", "session-end", grok_event("session-end", first, path, reason="shutdown")),
        (
            "second SessionStart",
            "session-start",
            grok_event("session-start", second, None, source="new"),
        ),
    ]


def grok_replay(hooks_file: Path, bridge: list[str] | None) -> tuple[bool, list[str]]:
    """Two replayed sessions as Grok Build runs the hooks (through `sh -c`), then recall through
    the bridge; (all passed, report lines)."""
    found = grok_hooks(hooks_file)
    lines = [f"hooks in {hooks_file}: " + ", ".join(sorted(found))]
    missing = [kind for kind in ("pre-compact", "session-end") if kind not in found]
    if missing:
        return False, [*lines, "FAIL: no MemoryKing hook for " + ", ".join(missing)]
    if bridge is None:
        return False, [
            *lines,
            "FAIL: no [mcp_servers.memoryking] entry in Grok Build's config.toml",
        ]
    shell = ["/bin/sh", "-c"] if os.name != "nt" else ["powershell", "-NoProfile", "-Command"]
    ok = True
    with tempfile.TemporaryDirectory(prefix="mk-replay-") as tmp:
        tag = uuid.uuid4().hex[:8]
        fact = f"The release-{tag} deploy window opens on Tuesdays at 14:00 UTC, set by ops."
        ask = f"When does the release-{tag} deploy window open?"
        path = Path(tmp) / "updates.jsonl"
        acp_transcript(path, f"replay-{tag}-1", ask, fact)
        for label, kind, event in grok_replay_steps(tag, fact, path):
            if kind not in found:
                lines.append(f"skip: {label}: not installed")
                continue
            session = str(event["sessionId"])
            environment = {
                **os.environ,
                "GROK_HOOK_EVENT": GROK_EVENTS[kind][1],
                "GROK_HOOK_NAME": "memoryking",
                "GROK_SESSION_ID": session,
                "GROK_WORKSPACE_ROOT": str(Path.cwd()),
            }
            started = time.monotonic()
            done = subprocess.run(
                [*shell, found[kind]],
                input=json.dumps(event).encode(),
                capture_output=True,
                timeout=120,
                check=False,
                env=environment,
            )
            seconds = time.monotonic() - started
            out = done.stdout.decode("utf-8", errors="replace")
            err = done.stderr.decode("utf-8", errors="replace")
            passed = done.returncode == 0 and not reported(err)
            note = f"{seconds * 1000:.0f} ms"
            if kind == "session-start":
                passed = passed and not out.strip()
                note += ", printed nothing (Grok Build would not show it to the model)"
            if not passed and err.strip():
                note += " | " + err.strip().splitlines()[-1][:160]
            ok = ok and passed
            lines.append(f"{'pass' if passed else 'FAIL'} {label}: {note}")
        deadline = time.monotonic() + RECALL_SECONDS
        text = ""
        while time.monotonic() < deadline:
            text = bridge_recall(bridge, f"release-{tag} deploy window")
            if f"release-{tag}" in text:
                break
            time.sleep(1.0)
        recalled = f"release-{tag}" in text
        ok = ok and recalled
        lines.append(
            f"{'pass' if recalled else 'FAIL'} recall through the memory tools (the bridge in "
            "config.toml): " + ("carried the first session's fact" if recalled else "fact missing")
        )
    return ok, lines


def grok_inspect() -> list[str]:
    """What Grok Build itself reports loading here (`grok inspect --json`, which needs no
    sign-in), when `grok` is on PATH."""
    found = shutil.which("grok")
    if found is None:
        return ["grok: not on PATH; Grok Build's own view of the configuration was not checked"]
    try:
        version = subprocess.run(
            [found, "--version"], capture_output=True, text=True, timeout=30, check=False
        ).stdout.strip()
        done = subprocess.run(
            [found, "inspect", "--json"], capture_output=True, text=True, timeout=60, check=False
        )
        report = json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return [f"grok: {found} found, but `grok inspect --json` could not be read"]
    hooks = sorted(
        {
            str(h.get("event"))
            for h in report.get("hooks", [])
            if "memoryking" in str(h.get("target"))
        }
    )
    servers = [s for s in report.get("mcpServers", []) if s.get("name") == "memoryking"]
    lines = [
        f"grok: {version or found}",
        "grok loads MemoryKing hooks for: " + (", ".join(hooks) if hooks else "none"),
        "grok loads the memoryking MCP server from: "
        + (
            ", ".join(str((s.get("source") or {}).get("path", "?")) for s in servers)
            if servers
            else "nowhere"
        ),
    ]
    if not report.get("projectTrusted"):
        lines.append(
            "this folder is not trusted by Grok Build yet: it runs no hooks here (yours included) "
            "until you trust it (/hooks-trust in a session, or start it with --trust)"
        )
    return lines


def grok_doctor(args: Any) -> int:
    """`memoryking doctor --host grok-build`, with or without `--replay-hooks`."""
    hook_files, config_files = grok_places(Path.cwd())
    hooks_at = next((p for p in reversed(hook_files) if grok_hooks(p)), None)
    bridge_at = next((p for p in reversed(config_files) if grok_bridge(p)), None)
    bridge = grok_bridge(bridge_at) if bridge_at else None
    if args.replay_hooks:
        if hooks_at is None:
            print(
                "FAIL: no MemoryKing hooks found; "
                + setup_for("grok-build", "run `memoryking setup grok-build` first")
            )
            return 1
        ok, lines = grok_replay(hooks_at, bridge)
        print("\n".join(lines))
        print("hooks replay: " + ("pass" if ok else "FAIL"))
        return 0 if ok else 1
    from memoryking import setup_host

    rule = next(
        (
            p
            for p in (
                Path.cwd() / ".grok" / "rules" / "memoryking.md",
                hook_files[0].parent.parent / "rules" / "memoryking.md",
            )
            if p.is_file()
        ),
        None,
    )
    found = grok_hooks(hooks_at) if hooks_at else {}
    print(
        f"hooks: {', '.join(sorted(found))} in {hooks_at}"
        if hooks_at
        else "hooks: none found; " + setup_for("grok-build", "run `memoryking setup grok-build`")
    )
    print(f"MCP bridge: {shlex_join(bridge)} in {bridge_at}" if bridge else "MCP bridge: not found")
    print(
        f"rule for the model: {rule}"
        + (
            ""
            if rule.read_text(encoding="utf-8").startswith(setup_host.GROK_RULE_MARK)
            else " (not written by setup)"
        )
        if rule
        else "rule for the model: not found"
    )
    for line in grok_inspect():
        print(line)
    if hooks_at is None or bridge is None:
        print("next step: " + setup_for("grok-build", "memoryking setup grok-build"))
        return 1
    print("next step: `memoryking doctor --host grok-build --replay-hooks` replays two sessions")
    return 0


# --- Codex ------------------------------------------------------------------------------
#
# The hooks `memoryking setup codex` writes (`hooks.json` under CODEX_HOME, or a directory's
# `.codex/hooks.json`, in the same shape as Claude Code's settings) replayed with events in the
# shape Codex sends (snake_case, with the `model` and `turn_id` fields that tell a Codex event
# apart) and a transcript in the shape of its session file (`rollout-*.jsonl`: session meta, then
# response items). Codex runs a hook's command through the shell and gives the start and prompt
# hooks' output to its model, so the second session's start and prompt must carry the fact.

CODEX_MODEL = "replay"  # what Codex puts in `model`; any value marks the event as Codex's


def codex_places(cwd: Path) -> tuple[list[Path], Path]:
    """(hook files, config file) where setup writes for Codex, the user's first."""
    from memoryking import host_hooks

    home = host_hooks.codex_dir(Path.home())
    return [home / "hooks.json", cwd / ".codex" / "hooks.json"], home / "config.toml"


def codex_rollout(path: Path, session: str, prompt: str, fact: str) -> None:
    """Lines in the shape Codex keeps a session in: its meta, the prompt, a tool call and its
    output, and the closing message."""

    def item(payload: dict[str, Any]) -> dict[str, Any]:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        return {"timestamp": stamp, "type": "response_item", "payload": payload}

    lines = [
        {"type": "session_meta", "payload": {"id": session, "cwd": str(Path.cwd())}},
        item(
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}
        ),
        item({"type": "function_call", "name": "shell", "arguments": "{}", "call_id": "c1"}),
        item({"type": "function_call_output", "call_id": "c1", "output": "deploy.toml"}),
        item(
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": fact}],
            }
        ),
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def codex_event(name: str, session: str, transcript: Path, **more: Any) -> dict[str, Any]:
    return {
        "session_id": session,
        "transcript_path": str(transcript),
        "cwd": str(Path.cwd()),
        "hook_event_name": name,
        "model": CODEX_MODEL,
        **more,
    }


def codex_replay(hooks_file: Path) -> tuple[bool, list[str]]:
    """Two replayed sessions as Codex runs the hooks (through the shell); (all passed, report
    lines). The second session's start and prompt must bring the first session's fact back."""
    found = commands(hooks_file)
    lines = [f"hooks in {hooks_file}: " + ", ".join(sorted(found))]
    missing = [kind for kind in EVENTS if kind not in found]
    if missing:
        return False, [*lines, "FAIL: no MemoryKing hook for " + ", ".join(missing)]
    shell = ["/bin/sh", "-c"] if os.name != "nt" else ["powershell", "-NoProfile", "-Command"]
    ok = True
    with tempfile.TemporaryDirectory(prefix="mk-replay-") as tmp:
        tag = uuid.uuid4().hex[:8]
        fact = f"The release-{tag} deploy window opens on Tuesdays at 14:00 UTC, set by ops."
        ask = f"When does the release-{tag} deploy window open?"
        first, second = f"replay-{tag}-1", f"replay-{tag}-2"
        path = Path(tmp) / f"rollout-{tag}.jsonl"
        codex_rollout(path, first, ask, fact)
        later = Path(tmp) / f"rollout-{tag}-2.jsonl"
        codex_rollout(later, second, "", "")
        turn = {"turn_id": f"{tag}-t1"}
        steps: list[tuple[str, str, dict[str, Any], str | None]] = [
            (
                "SessionStart",
                "session-start",
                codex_event("SessionStart", first, path, source="startup"),
                None,
            ),
            (
                "UserPromptSubmit",
                "prompt",
                codex_event("UserPromptSubmit", first, path, prompt=ask, **turn),
                None,
            ),
            (
                "PreCompact",
                "pre-compact",
                codex_event("PreCompact", first, path, trigger="manual"),
                None,
            ),
            (
                "SessionEnd",
                "session-end",
                codex_event("SessionEnd", first, path, reason="other"),
                None,
            ),
            (
                "second SessionStart",
                "session-start",
                codex_event("SessionStart", second, later, source="startup"),
                f"release-{tag}",
            ),
            (
                "second UserPromptSubmit",
                "prompt",
                codex_event(
                    "UserPromptSubmit",
                    second,
                    later,
                    prompt=f"Is the release-{tag} deploy window on Tuesdays?",
                    turn_id=f"{tag}-t2",
                ),
                f"release-{tag}",
            ),
        ]
        for label, kind, event, expect in steps:
            code, out, err, seconds = run(shell, found[kind], event)
            passed = code == 0 and not reported(err) and (expect is None or expect in out)
            note = f"{seconds * 1000:.0f} ms"
            if kind == "prompt":
                within = seconds <= PROMPT_DEADLINE + 1.0
                note += f" (deadline {PROMPT_DEADLINE} s for the lookup)"
                passed = passed and within
            if expect is not None:
                note += ", carried the first session's fact" if expect in out else ", fact missing"
            if not passed and err.strip():
                note += " | " + err.strip().splitlines()[-1][:160]
            ok = ok and passed
            lines.append(f"{'pass' if passed else 'FAIL'} {label}: {note}")
    return ok, lines


def codex_store(
    bridge: list[str] | None, hooks: dict[str, Command], host: str = "codex"
) -> list[str]:
    """Which store the memory tools and the hooks use, and whether it is the same one: a bridge
    on one store and hooks on another would split the memory in two."""
    from memoryking import profiles, setup_existing

    def store_of(profile: str | None) -> str | None:
        try:
            return profiles.resolve(profile)["store"] if profile else None
        except Exception:
            return None

    def socket_store(socket: str) -> str:
        for name in profiles.load():
            values = profiles.resolve(name)
            if Path(values["socket"]).resolve() == Path(socket).resolve():
                return str(values["store"])
        return str(Path(socket).parent)

    bridge_store = None
    if bridge:
        options = setup_existing.bridge_options(bridge[0], bridge[1:])
        if options is not None:
            bridge_store = store_of(options.store_profile) or (
                socket_store(options.socket) if options.socket else None
            )
    hook_profile = None
    for command in hooks.values():
        words = command.split() if isinstance(command, str) else command
        if "--profile" in words and words.index("--profile") + 1 < len(words):
            hook_profile = words[words.index("--profile") + 1].strip('"')
            break
    hook_store = store_of(hook_profile)
    if bridge_store is None or hook_store is None:
        return []
    if Path(bridge_store).resolve() == Path(hook_store).resolve():
        return [f"store: the memory tools and the hooks use the same store, {hook_store}"]
    return [
        f"FAIL store: the memory tools use {bridge_store} but the hooks use {hook_store}: "
        f"memory is split in two; run `memoryking setup {host} --remove`, then "
        f"`memoryking setup {host}`, which keeps the store the MCP entry uses"
    ]


def codex_doctor(args: Any) -> int:
    """`memoryking doctor --host codex`, with or without `--replay-hooks`."""
    from memoryking import codex_trust

    hook_files, config_file = codex_places(Path.cwd())
    hooks_at = next((p for p in reversed(hook_files) if p.is_file() and commands(p)), None)
    bridge = grok_bridge(config_file)
    if args.replay_hooks:
        if hooks_at is None:
            print(
                "FAIL: no MemoryKing hooks found; "
                + setup_for("codex", "run `memoryking setup codex` first")
            )
            return 1
        ok, lines = codex_replay(hooks_at)
        print("\n".join(lines))
        print("hooks replay: " + ("pass" if ok else "FAIL"))
        # The replay runs the hooks itself, so it passes whether or not Codex would run them.
        reviewed, detail = codex_trust.finding(hooks_at, config_file)
        print(("" if reviewed else "WARN ") + "review: " + detail)
        return 0 if ok else 1
    found = commands(hooks_at) if hooks_at else {}
    print(
        f"hooks: {', '.join(sorted(found))} in {hooks_at}"
        if hooks_at
        else "hooks: none found; "
        + setup_for(
            "codex", "run `memoryking setup codex` (it keeps an existing MCP entry's store)"
        )
    )
    print(
        f"MCP bridge: {shlex_join(bridge)} in {config_file}" if bridge else "MCP bridge: not found"
    )
    checked = codex_store(bridge, found)
    for line in checked:
        print(line)
    if hooks_at is not None:
        reviewed, detail = codex_trust.finding(hooks_at, config_file)
        print(("" if reviewed else "WARN ") + "review: " + detail)
    if hooks_at is None or bridge is None or any(line.startswith("FAIL") for line in checked):
        print("next step: " + setup_for("codex", "memoryking setup codex"))
        return 1
    print("next step: `memoryking doctor --host codex --replay-hooks` replays two sessions")
    return 0


def claude_entries(windows: bool = False) -> tuple[list[Any], list[str]]:
    """Claude Code's MemoryKing entries that a session in this folder can use, the one Claude Code
    prefers first, and what could not be read, in words."""
    from memoryking import setup_claude
    from memoryking.domain.local import LocalError

    try:
        found = setup_claude.read(Path.home(), Path.cwd(), windows)
    except LocalError as exc:
        return [], [f"{dict(exc.detail).get('entry', 'an entry')} could not be followed"]
    return [e for e in (*found.here, found.user) if e is not None], found.unread


def claude_bridge(entry: Any) -> list[str]:
    """An entry as a bridge command, with the profile its environment names written out."""
    words = list(entry.args)
    named = entry.env.get("MEMORYKING_PROFILE")
    if named and "--store-profile" not in words:
        words = ["--store-profile", named, *words]
    return ["memoryking", "mcp", *words]


def claude_doctor(args: Any) -> int:
    """`memoryking doctor --host claude-code` where the store is on this machine: the hooks and
    the memory tools Claude Code has here, and whether they use one store."""
    # A directory's own hooks run instead of the user's there.
    configured = [(path, commands(path)) for path in reversed(settings_files(args))]
    configured = [(path, found) for path, found in configured if found]
    path, found = configured[0] if configured else (None, {})
    if args.replay_hooks:
        if path is None:
            print("FAIL: no MemoryKing hooks found; run `memoryking setup claude-code` first")
            return 1
        ok, lines = replay(path)
        print("\n".join(lines))
        print("hooks replay: " + ("pass" if ok else "FAIL"))
        return 0 if ok else 1
    print(
        f"hooks: {', '.join(sorted(found))} in {path}"
        if path
        else "hooks: none found; run `memoryking setup claude-code` (it keeps an existing MCP "
        "entry's store)"
    )
    entries, unread = claude_entries()
    for entry in entries:
        print(f"MCP bridge: {shlex_join(claude_bridge(entry))} in {entry.place}")
    for line in unread:
        print(f"not checked: {line}")
    if not entries:
        print("MCP bridge: not found")
    checked: list[str] = []
    for entry in entries:
        for line in codex_store(claude_bridge(entry), found, "claude-code"):
            checked += [line] if line not in checked else []
    for line in checked:
        print(line)
    if entries and found and not checked:
        print("store: could not be compared (an entry or a hook names no store that is there)")
    if any(line.startswith("FAIL") for line in checked) or not found or not checked:
        print(
            "next step: memoryking setup claude-code"
            + ("" if entries else " --register (or run the command it prints)")
        )
        return 1
    print("next step: `memoryking doctor --host claude-code --replay-hooks` replays two sessions")
    return 0


def relay_store(spec: str, profile: str) -> list[str]:
    """On Windows: whether Claude Code's memory tools reach the store the hooks do. The same back
    end and store-side profile is the same store; for another profile, or a command that runs on
    the store side, that side's own list of profiles says which store it is."""
    from memoryking import setup_claude
    from memoryking.setup_windows import on_store_side, quiet

    entries, unread = claude_entries(windows=True)
    lines = [f"memory tools: not checked: {line}" for line in unread]
    if not entries and not unread:
        lines.append("memory tools: no memoryking entry found in Claude Code's MCP servers")
    stores: dict[str, dict[str, str]] = {}
    kind, _, name = spec.partition(":")
    for entry in entries:
        options = entry.options
        if not setup_claude.same_backend(entry.backend, spec):
            lines.append(
                f"FAIL store: the memory tools in {entry.place} use {entry.backend} but the hooks "
                f"use {spec}: memory is split in two"
            )
            continue
        if options.store_profile != profile and not stores:
            done = quiet(on_store_side(kind, name, "-m", "memoryking", "profile", "list"))
            current = ""
            for line in done.stdout.decode("utf-8", errors="replace").splitlines():
                key, separator, value = line.strip().partition(" = ")
                if not separator:
                    current = key
                    stores[current] = {}
                elif current:
                    stores[current][key] = value
        hooks = stores.get(profile, {}).get("store")
        tools = stores.get(options.store_profile or "", {}).get("store")
        if tools is None and options.socket:
            tools = next(
                (v.get("store") for v in stores.values() if v.get("socket") == options.socket),
                options.socket.rpartition("/")[0],
            )
        if options.store_profile == profile or (hooks is not None and hooks == tools):
            lines.append(f"store: the memory tools in {entry.place} and the hooks use one store")
        elif hooks is None or tools is None:
            lines.append(f"memory tools: the store of the entry in {entry.place} is not known")
        else:
            lines.append(
                f"FAIL store: the memory tools in {entry.place} use {tools} but the hooks use "
                f"{hooks}: memory is split in two"
            )
    return lines


def host_findings(home: Path, cwd: Path) -> list[tuple[str, str, str]]:
    """For the store doctor: the MemoryKing hooks each host has here, as (level, name, detail).
    A host with the memory tools but no hooks is a warning (sessions are neither briefed nor
    saved by themselves); a host with neither is not mentioned."""
    from memoryking import host_hooks

    findings: list[tuple[str, str, str]] = []
    claude = home / ".claude" / "settings.json"
    if claude.is_file() and commands(claude):
        findings.append(
            ("ok", "claude hooks", f"{', '.join(sorted(commands(claude)))} in {claude}")
        )
    entries, _ = claude_entries(on_windows())
    if entries:
        own = cwd / ".claude" / "settings.json"
        claude_hooks = next(
            (found for p in (own, claude) if p.is_file() and (found := commands(p))), None
        )
        if claude_hooks is None:
            findings.append(
                (
                    "warn",
                    "claude hooks",
                    f"the memory tools are in {entries[0].place} but there are no MemoryKing "
                    "hooks, so sessions are neither briefed nor saved by themselves; `memoryking "
                    "setup claude-code` adds them and keeps the store that entry uses",
                )
            )
        for entry in entries:
            for line in codex_store(claude_bridge(entry), claude_hooks or {}, "claude-code"):
                if line.startswith("FAIL"):
                    detail = line.removeprefix("FAIL store: ") + f" (the entry in {entry.place})"
                    findings.append(("warn", "claude store", detail))
    codex_files = [host_hooks.codex_dir(home) / "hooks.json", cwd / ".codex" / "hooks.json"]
    codex_config = host_hooks.codex_dir(home) / "config.toml"
    codex_hooks = next((p for p in codex_files if p.is_file() and commands(p)), None)
    if codex_hooks is not None:
        from memoryking import codex_trust

        reviewed, detail = codex_trust.finding(codex_hooks, codex_config)
        findings.append(
            (
                "ok" if reviewed else "warn",
                "codex hooks",
                f"{', '.join(sorted(commands(codex_hooks)))} in {codex_hooks}; {detail}",
            )
        )
    elif grok_bridge(codex_config) is not None:
        findings.append(
            (
                "warn",
                "codex hooks",
                f"the memory tools are in {codex_config} but there are no MemoryKing hooks, so "
                "sessions are neither briefed nor saved by themselves; "
                + setup_for(
                    "codex",
                    "`memoryking setup codex` adds them and keeps the store that entry uses",
                ),
            )
        )
    grok_files, grok_configs = grok_places(cwd)
    grok_at = next((p for p in grok_files if grok_hooks(p)), None)
    if grok_at is not None:
        findings.append(
            ("ok", "grok hooks", f"{', '.join(sorted(grok_hooks(grok_at)))} in {grok_at}")
        )
    elif grok_bridge(grok_configs[0]) is not None:
        findings.append(
            (
                "warn",
                "grok hooks",
                f"the memory tools are in {grok_configs[0]} but there are no MemoryKing hooks; "
                + setup_for("grok-build", "`memoryking setup grok-build` adds them"),
            )
        )
    return findings


def shlex_join(words: list[str]) -> str:
    import shlex

    return shlex.join(words)


LEVELS = {"FAIL": "fail", "WARN": "warn", "pass": "ok", "skip": "skip"}
# What makes the check exit 1 without the word FAIL in its line.
FAILED = (
    "hooks replay: FAIL",
    "hooks: none found",
    "MCP bridge: not found",
    "store: could not be compared",
    "store side: not reachable",
    "MemoryKing is not set up",
)


def as_checks(lines: list[str]) -> tuple[list[dict[str, str]], str | None]:
    """The lines these checks print as the entries of `doctor --json` (a level, a name and a
    detail), and the next step they name."""
    checks: list[dict[str, str]] = []
    step = None
    for line in lines:
        first, _, rest = line.partition(" ")
        level = LEVELS.get(first.rstrip(":"))
        text = line if level is None else rest
        if line.startswith(FAILED):
            level = "fail"
        name, colon, detail = text.partition(": ")
        if level is None and name == "next step":
            step = detail
            continue
        if first == "FAIL:" or not colon or " in " in name or len(name.split()) > 6:
            # A sentence, or a name that carries a path: it has no short name of its own.
            name, detail = ("hooks" if "hook" in text else "host"), text
        checks.append({"level": level or "ok", "name": name, "detail": detail})
    return checks, step


def doctor(args: Any) -> int:
    """`memoryking doctor` where the store is behind a relay (Windows), `--host`, or
    `--replay-hooks`. With `--json` the same checks as one object: `passed`, `checks`,
    `next_step`, and on Windows `store_side`, what `doctor --json` says there."""
    if not getattr(args, "json", False):
        return _doctor(args)
    said = io.StringIO()
    args.store_side = None
    with contextlib.redirect_stdout(said):
        status = _doctor(args)
    checks, step = as_checks([line for line in said.getvalue().splitlines() if line.strip()])
    result: dict[str, Any] = {"passed": status == 0, "checks": checks, "next_step": step}
    if args.store_side is not None:
        result["store_side"] = args.store_side
    print(json.dumps(result, sort_keys=True))
    return status


def _doctor(args: Any) -> int:
    from memoryking import __version__
    from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED
    from memoryking.domain.local import LocalError
    from memoryking.relay_client import connect

    if getattr(args, "host", None) == "grok-build":
        return grok_doctor(args)
    if getattr(args, "host", None) == "codex":
        return codex_doctor(args)
    if getattr(args, "host", None) == "claude-code" and LOCAL_STORE_SUPPORTED:
        return claude_doctor(args)
    configured = [(path, commands(path)) for path in settings_files(args)]
    configured = [(path, found) for path, found in configured if found]
    if args.replay_hooks:
        if not configured:
            if any(p.is_file() and commands(p) for p in codex_places(Path.cwd())[0]):
                return codex_doctor(args)  # the hooks here are Codex's
            print("FAIL: no MemoryKing hooks found; run `memoryking setup claude-code` first")
            return 1
        ok, lines = replay(configured[0][0])
        print("\n".join(lines))
        print("hooks replay: " + ("pass" if ok else "FAIL"))
        return 0 if ok else 1
    if not configured:
        print("MemoryKing is not set up for Claude Code here.")
        print("next step: memoryking setup claude-code --project NAME")
        return 1
    path, found = configured[0]
    where = relay_of(next(iter(found.values())))
    spec, profile = where.get("relay"), where.get("relay-profile")
    form = (
        "shell-free form (command plus args)"
        if all(isinstance(command, list) for command in found.values())
        else "string form (Git Bash and PowerShell)"
    )
    print(f"hooks: {', '.join(sorted(found))} in {path}, {form}")
    if "turn" in found:
        print("after-turn hook: installed (saves each finished turn, Stop)")
    else:
        print(
            "after-turn hook: not installed (left out with --no-turn-hook, or set up before it "
            "existed; run `memoryking setup claude-code` again to add it)"
        )
    if not spec or not profile:
        print("next step: run `memoryking setup claude-code` again; these hooks name no relay")
        return 1
    project = where.get("project")
    print(
        f"back end: {spec}, store-side profile {profile}, "
        + (f"project {project}" if project else "a project per folder")
    )
    try:
        endpoint, _ = connect(spec, None, None, where.get("relay-python"), profile)
    except LocalError as exc:
        detail = f" ({dict(exc.detail)})" if exc.detail else ""
        print(f"store side: not reachable: {exc.code}{detail}")
        nexts = {
            "relay_version_mismatch": "install the same MemoryKing version on both sides "
            "(`memoryking setup claude-code` again, with --wheel or --image for a local build)",
            "relay_unavailable": f"start the back end ({spec.split(':')[0]}) and check that "
            "`memoryking setup claude-code` completed",
            "transport_unavailable": "the store-side profile does not start its daemon; run "
            "`memoryking setup claude-code` again",
        }
        print("next step: " + nexts.get(exc.code, "run `memoryking setup claude-code` again"))
        return 1
    endpoint.close()
    tools = relay_store(spec, profile)
    print(
        f"store side: reachable through the relay; daemon running; version {__version__} on both sides"
    )
    if not where.get("project"):
        print(folder_line(spec, profile, where.get("relay-python")))
    for line in tools:
        print(line)
    kind, _, name = spec.partition(":")
    from memoryking.setup_windows import on_store_side, quiet

    owner = profile.removesuffix("-agent")  # the daemon query needs the owner credential
    asked = ["-m", "memoryking", "--profile", owner, "doctor"]
    structured = getattr(args, "json", False)
    done = quiet(on_store_side(kind, name, *asked, *(["--json"] if structured else [])))
    report = done.stdout.decode("utf-8", errors="replace").strip()
    if structured:
        try:
            args.store_side = json.loads(report)
        except ValueError:
            print("WARN store-side checks: none reported")
    else:
        print(
            "store-side checks:"
            + ("\n  " + report.replace("\n", "\n  ") if report else " none reported")
        )
    if done.returncode != 0:
        print("next step: fix the store-side finding above")
        return 1
    if any(line.startswith("FAIL") for line in tools):
        print(
            "next step: remove the entry that names the other store (`claude mcp remove "
            "memoryking`), then run `memoryking setup claude-code` again"
        )
        return 1
    print("everything checked is in order")
    return 0
