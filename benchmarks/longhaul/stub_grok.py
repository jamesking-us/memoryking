#!/usr/bin/env python3
"""The offline stub agent (`stub_agent.py`) as a headless Grok Build session. It calls no model.

It does what `stub_agent.py` does in the same `--mode`, and prints what Grok Build's
`--output-format streaming-json` prints (the shapes `grok_stream.py` documents): `text` and
`thought` chunks, a `tool_call` and its `tool_call_update` for each tool, MemoryKing's tools
reached through `use_tool` after a `search_tool`, one `usage` per response and a closing `end`
with token counts and `modelUsage` but no cost (`cost_is_partial`), so a record shows a cost as
absent. It reads the arm's MCP servers from `GROK_HOME/config.toml` and lists the tools each one
answers to `tools/list` (`available_commands`), and plays the session's
hooks as Grok Build does: it writes the session's transcript (`updates.jsonl`, Agent Client
Protocol updates and Grok Build's `hook_execution` lines) under `GROK_HOME/sessions`, and runs
the hooks of `GROK_HOME/hooks/*.json` with the events live sessions sent (`session_start`, a
`stop` at the end of the turn, a closing `stop` and `session_end`), so the arm's real save hooks
store the session in the run's copy of the store.

    stub_grok.py WORKDIR PROMPT_FILE --grok-home DIR --mode MODE [--queries per-fact|broad]
                 [--mismatch]   (print a line of another format, for the driver's loud stop)
                 [--shell CMD ...]   (shell commands run first, for the reach audit)
                 [--refuse mcp|shell]   (a call no rule allows, refused as Grok Build refuses
                                         it: the session ends there)
                 [--interrupt]  (the session is cancelled by a signal)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tomllib
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stub_agent  # noqa: E402

from longhaul.systems import _mcp_reader  # noqa: E402  (stub_agent puts benchmarks/ on the path)

TO_GROK = {
    "Grep": ("grep", "search"),
    "Read": ("read_file", "read"),
    "Bash": ("run_terminal_cmd", "execute"),
}
USAGE = {
    "input_tokens": 1000,
    "cache_read_input_tokens": 0,
    "cache_creation_input_tokens": 0,
    "output_tokens": 100,
    "reasoning_tokens": 10,
    "total_tokens": 1110,
}


class Session:
    """The stream, the transcript and the hooks of one stub session."""

    def __init__(self, workdir: Path, grok_home: Path, prompt: str, task_id: str) -> None:
        self.workdir, self.grok_home, self.prompt = workdir, grok_home, prompt
        self.id = f"0199a1b2-stub-{task_id}"[:60]
        folder = urllib.parse.quote(str(workdir), safe="")
        self.transcript = grok_home / "sessions" / folder / self.id / "updates.jsonl"
        self.transcript.parent.mkdir(parents=True, exist_ok=True)
        self.calls = 0
        self.interrupt = False
        self.listed: list[str] = []
        self.names: dict[str, str] = {}

    def out(self, event: dict) -> None:
        print(json.dumps(event), flush=True)

    def record(self, update: dict, method: str = "session/update") -> None:
        line = {"method": method, "params": {"sessionId": self.id, "update": update}}
        with self.transcript.open("a") as f:
            f.write(json.dumps(line) + "\n")

    # the hooks, as Grok Build runs them
    def hooks(self, name: str, pascal: str, **fields) -> None:
        event = {
            "hookEventName": name,
            "hook_event_name": pascal,
            "sessionId": self.id,
            "session_id": self.id,
            "cwd": str(self.workdir),
            "workspaceRoot": str(self.workdir),
            "timestamp": "2026-12-01T12:00:00.000000001+00:00",
            "permissionMode": "default",
            "permission_mode": "default",
            **fields,
        }
        if name != "session_start" or fields.get("source") != "new":
            event["transcriptPath"] = event["transcript_path"] = str(self.transcript)
        runs = []
        for file in sorted((self.grok_home / "hooks").glob("*.json")):
            config = json.loads(file.read_text())
            for group in config.get("hooks", {}).get(pascal, []):
                for hook in group.get("hooks", []):
                    env = {
                        **os.environ,
                        "GROK_HOOK_EVENT": name,
                        "GROK_HOOK_NAME": file.stem,
                        "GROK_SESSION_ID": self.id,
                        "GROK_WORKSPACE_ROOT": str(self.workdir),
                    }
                    try:
                        done = subprocess.run(
                            hook["command"],
                            shell=True,
                            input=json.dumps(event),
                            text=True,
                            cwd=self.workdir,
                            env=env,
                            capture_output=True,
                            timeout=float(hook.get("timeout", 30)),
                        )
                        status = "success" if done.returncode == 0 else "failure"
                    except subprocess.TimeoutExpired:
                        status = "timeout"
                    runs.append({"name": file.stem, "status": {"status": status, "elapsed_ms": 1}})
        if runs:
            self.record(
                {"sessionUpdate": "hook_execution", "event_name": name, "runs": runs},
                "_x.ai/session/update",
            )

    # the stream, from the events `stub_agent` prints in Claude Code's shape
    def emit(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "system":
            self.out({"type": "available_commands", "tools": self.listed, "commands": []})
        elif kind == "assistant":
            for block in event["message"]["content"]:
                if block.get("type") == "text":
                    self.out({"type": "thought", "data": "Thinking about it."})
                    self.out({"type": "text", "data": block["text"]})
                    self.record(
                        {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": block["text"]},
                        }
                    )
                elif block.get("type") == "tool_use":
                    self.tool_call(block)
        elif kind == "user":
            for block in event["message"]["content"]:
                if block.get("type") == "tool_result":
                    body = block.get("content")
                    text = body if isinstance(body, str) else "\n".join(map(str, body or []))
                    self.out(
                        {
                            "type": "tool_call_update",
                            "toolCallId": self.names[block["tool_use_id"]],
                            "status": "completed",
                            "content": [
                                {"type": "content", "content": {"type": "text", "text": text}}
                            ],
                            "rawOutput": None,
                            "locations": [],
                        }
                    )
        elif kind == "result":
            self.out(
                {
                    "type": "usage",
                    "messageId": "resp_1",
                    "stopReason": "end_turn",
                    "usage": USAGE,
                }
            )
            if self.interrupt:
                self.end("cancelled", request="", incomplete=True)
            else:
                self.end("end_turn")

    def end(self, stop: str, request: str = "stub", incomplete: bool = False) -> None:
        """The closing `end`: after a refusal Grok Build sends `cancelled` with a request id and
        complete usage; a cancel by signal has an empty request id and incomplete usage."""
        self.out(
            {
                "type": "end",
                "stopReason": stop,
                "sessionId": self.id,
                "requestId": request,
                "num_turns": 1 + self.calls,
                "usage": USAGE,
                "modelUsage": {
                    "stub-model": {
                        "inputTokens": 1000,
                        "outputTokens": 100,
                        "cacheReadInputTokens": 0,
                        "modelCalls": 1 + self.calls,
                    }
                },
                "cost_is_partial": True,
                **({"usage_is_incomplete": True} if incomplete else {}),
            }
        )

    def shell(self, command: str, status: str = "completed", text: str = "") -> None:
        """A `run_terminal_cmd` call and its last update."""
        self.calls += 1
        ident = f"call_{self.calls}"
        self.out(
            {
                "type": "tool_call",
                "toolCallId": ident,
                "title": "run_terminal_cmd",
                "toolName": "run_terminal_cmd",
                "kind": "execute",
                "status": "in_progress",
                "rawInput": {"command": command},
                "content": [],
                "locations": [],
            }
        )
        self.update(ident, status, text)

    def update(self, ident: str, status: str, text: str) -> None:
        self.out(
            {
                "type": "tool_call_update",
                "toolCallId": ident,
                "status": status,
                "content": [{"type": "content", "content": {"type": "text", "text": text}}],
                "rawOutput": None,
                "locations": [],
            }
        )

    def refuse(self, what: str) -> None:
        """A call no permission rule allows, as the rehearsal recorded it: the last update says
        `User cancelled the execution`, the standard error says the call was not run, and the
        session ends `cancelled` with a request id and complete usage (exit code 0)."""
        if what == "shell":
            command = "find . -type f -o -type d | head -100"
            self.shell(command, "failed", "User cancelled the execution")
        else:
            command = "memoryking__feedback"
            self.calls += 1
            ident = f"call_{self.calls}"
            self.out(
                {
                    "type": "tool_call",
                    "toolCallId": ident,
                    "title": "use_tool",
                    "toolName": "use_tool",
                    "kind": "other",
                    "status": "pending",
                    "rawInput": {"tool_name": command, "tool_input": {"helpful": True}},
                    "content": [],
                    "locations": [],
                }
            )
            self.update(ident, "cancelled", "User cancelled the execution")
        print(
            f"permission required: {command} was not run, as a headless run cannot ask for "
            "approval",
            file=sys.stderr,
            flush=True,
        )
        self.end("cancelled")

    def tool_call(self, block: dict) -> None:
        name = block["name"]
        self.calls += 1
        ident = f"call_{self.calls}"
        self.names[block["id"]] = ident
        if name.startswith("mcp__"):
            tool = name[len("mcp__") :]
            self.out(
                {
                    "type": "tool_call",
                    "toolCallId": f"{ident}s",
                    "title": "search_tool",
                    "toolName": "search_tool",
                    "kind": "other",
                    "status": "completed",
                    "rawInput": {"query": "memoryking recall", "limit": 5},
                    "content": [
                        {"type": "content", "content": {"type": "text", "text": f"{tool}: tools"}}
                    ],
                    "locations": [],
                }
            )
            self.out(
                {
                    "type": "tool_call",
                    "toolCallId": ident,
                    "title": "use_tool",
                    "toolName": "use_tool",
                    "kind": "other",
                    "status": "in_progress",
                    "rawInput": {"tool_name": tool, "tool_input": block.get("input", {})},
                    "content": [],
                    "locations": [],
                }
            )
            return
        tool, kind = TO_GROK.get(name, (name, "other"))
        self.out(
            {
                "type": "tool_call",
                "toolCallId": ident,
                "title": tool,
                "toolName": tool,
                "kind": kind,
                "status": "in_progress",
                "rawInput": block.get("input", {}),
                "content": [],
                "locations": [],
            }
        )


def servers(grok_home: Path) -> dict:
    """The MCP servers of `GROK_HOME/config.toml`, as `stub_agent` reads an --mcp-config file."""
    path = grok_home / "config.toml"
    if not path.is_file():
        return {}
    table = tomllib.loads(path.read_text()).get("mcp_servers", {})
    return {k: {"command": v["command"], "args": v.get("args", [])} for k, v in table.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workdir")
    parser.add_argument("prompt_file")
    parser.add_argument("--grok-home", required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument("--queries", default="per-fact")
    parser.add_argument("--mismatch", action="store_true")
    parser.add_argument("--shell", action="append", default=[])
    parser.add_argument("--refuse", choices=("mcp", "shell"))
    parser.add_argument("--interrupt", action="store_true")
    args = parser.parse_args()
    workdir = Path(args.workdir).resolve()
    grok_home = Path(args.grok_home)
    bench = Path(args.prompt_file).resolve().parent
    task = json.loads((bench / "task.json").read_text())
    prompt = Path(args.prompt_file).read_text()
    session = Session(workdir, grok_home, prompt, task["id"])
    session.hooks("session_start", "SessionStart", source="new")
    session.record(
        {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": prompt}}
    )
    argv = [
        "stub_agent.py",
        str(workdir),
        args.prompt_file,
        "--mode",
        args.mode,
        "--queries",
        args.queries,
    ]
    found = servers(grok_home)
    session.listed = ["read_file", "grep", "run_terminal_cmd", "search_tool", "use_tool"]
    for name, entry in found.items():  # what each server answers to `tools/list`
        client = _mcp_reader._Client(entry)
        try:
            session.listed += [f"{name}__{tool}" for tool in sorted(client.tools())]
        finally:
            client.close()
    session.interrupt = args.interrupt
    for command in args.shell:
        session.shell(command)
    if args.refuse:
        session.out({"type": "available_commands", "tools": session.listed, "commands": []})
        session.refuse(args.refuse)
        session.hooks("session_end", "SessionEnd", reason="shutdown")
        return 0
    if found:
        mcp = bench / "stub-grok-mcp.json"
        mcp.write_text(json.dumps({"mcpServers": found}))
        argv += ["--mcp-config", str(mcp)]
    stub_agent.emit = session.emit
    sys.argv = argv
    if args.mismatch:
        print(json.dumps({"type": "assistant", "message": {"content": []}}), flush=True)
    code = stub_agent.main()
    session.hooks("stop", "Stop", reason="end_turn", stopHookActive=False, stop_hook_active=False)
    session.hooks("stop", "Stop", reason="shutdown", stopHookActive=False, stop_hook_active=False)
    session.hooks("session_end", "SessionEnd", reason="shutdown")
    return code


if __name__ == "__main__":
    sys.exit(main())
