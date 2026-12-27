#!/usr/bin/env python3
"""A stand-in for the `codex` program, for rehearsing the Codex stage offline. No model is called
and nothing here was recorded from Codex: the output and the session file have the shapes that
`codex_stream.py` lists, **written from Codex's documentation and published source**, those of
0.180.0 where the versions differ. As the models of that version do, it calls its tools from
scripts: the session file holds a call of `exec` for each, with what the model is shown of the
result, and the figures of a response after it.

    fake_codex.py --install DIR [--mode MODE] [--queries Q] [--fault FAULT] [--percent N]

writes `DIR/codex`. With DIR first on PATH, `agent_codex.sh` and the driver run as they do with
the real program: `codex exec` parses the flags the agent command passes and refuses any it does
not know, reads CODEX_HOME (`config.toml`, `hooks.json`), plays the hooks only with
`--dangerously-bypass-hook-trust`, starts the memory server and calls it, does what
`stub_agent.py` does in the same `--mode`, and saves the session file that the hooks read. The
other commands the host check uses (`--version`, `exec --help`, `features list`, `login status`,
`mcp list`, `sandbox`) answer too. The version it prints says `stand-in`, and a run with it is
refused on a declared stage and named by `codexcheck`.

FAULT: `limit` (the usage limit), `sign-in`, `no-hooks` (hooks are skipped), `unknown-event`,
`no-session-file`, `outside` (a command that reads outside the run), `declined` (a refused call),
`subagent` (one is started), `agents-on` (its tools are offered whatever the settings say),
`no-python` (`python` is not found).
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stub_agent  # noqa: E402

VERSION = "codex-cli 0.0.0 (stand-in)"
MODEL = "stand-in-model"
LIMIT = "You've hit your usage limit. Try again later."
SPILL_CHARS = 10_000  # 2,500 tokens at the four characters a token Codex estimates with
SHOWN_CHARS = 40_000  # 10,000 tokens: what the model is shown of one call's output
USAGE = {
    "input_tokens": 24000,
    "cached_input_tokens": 20000,
    "cache_write_input_tokens": 0,
    "output_tokens": 300,
    "reasoning_output_tokens": 100,
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Session:
    def __init__(self, given: argparse.Namespace, fault: str, percent: float) -> None:
        self.given, self.fault, self.percent = given, fault, percent
        self.workdir = Path.cwd().resolve()
        self.home = Path(os.environ["CODEX_HOME"])
        self.id = "00000000-0000-7000-8000-" + f"{os.getpid():012d}"
        day = datetime.now(timezone.utc)
        self.file = (
            self.home
            / "sessions"
            / day.strftime("%Y/%m/%d")
            / f"rollout-{day.strftime('%Y-%m-%dT%H-%M-%S')}-{self.id}.jsonl"
        )
        self.items = 0
        self.names: dict[str, dict] = {}
        self.model = given.model or MODEL
        self.said = ""
        self.responses = 0

    def out(self, event: dict) -> None:
        print(json.dumps(event), flush=True)

    def save(self, kind: str, payload: dict) -> None:
        if self.fault == "no-session-file":
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.open("a") as f:
            f.write(json.dumps({"timestamp": now(), "type": kind, "payload": payload}) + "\n")

    def message(self, role: str, text: str) -> None:
        kind = "output_text" if role == "assistant" else "input_text"
        content = [{"type": kind, "text": text}]
        self.save("response_item", {"type": "message", "role": role, "content": content})

    def hooks(self, event: str, **fields) -> None:
        """Run the hooks of `hooks.json` for an event, as Codex does: JSON on standard input, and
        the output of a start or prompt hook becomes a developer message, cut when too long."""
        path = self.home / "hooks.json"
        if not self.given.bypass or self.fault == "no-hooks" or not path.is_file():
            return
        payload = {
            "session_id": self.id,
            "transcript_path": str(self.file),
            "cwd": str(self.workdir),
            "hook_event_name": event,
            "model": self.model,
            "permission_mode": "default",
            **fields,
        }
        for group in json.loads(path.read_text())["hooks"].get(event, []):
            for hook in group["hooks"]:
                done = subprocess.run(
                    hook["command"],
                    shell=True,
                    input=json.dumps(payload),
                    text=True,
                    cwd=self.workdir,
                    capture_output=True,
                    timeout=hook.get("timeout", 600),
                )
                if event in ("SessionStart", "UserPromptSubmit") and done.stdout.strip():
                    self.message("developer", self.cut(done.stdout))

    def cut(self, text: str) -> str:
        if len(text) <= SPILL_CHARS:
            return text
        whole = Path(os.environ["TMPDIR"]) / "hook_outputs" / self.id / "0.txt"
        whole.parent.mkdir(parents=True, exist_ok=True)
        whole.write_text(text)
        half = SPILL_CHARS // 2
        return f"{text[:half]}\n...\n{text[-half:]}\nFull hook output saved to: {whole}"

    def item(self, body: dict, started: dict | None = None) -> None:
        ident = f"item_{self.items}"
        self.items += 1
        if started is not None:
            self.out({"type": "item.started", "item": {"id": ident, **started}})
        self.out({"type": "item.completed", "item": {"id": ident, **body}})

    def script(self, tool: str, given: object, output: str) -> None:
        """One response of the model: a script that calls a tool, and what it is shown of it."""
        call = f"call_{self.responses}"
        shown = output[:SHOWN_CHARS]
        self.item({"type": "tool_call", "tool": "exec", "status": "completed"})
        text = f"text(await tools.{tool}({json.dumps(given)}))"
        self.save(
            "response_item",
            {"type": "custom_tool_call", "name": "exec", "call_id": call, "input": text},
        )
        out = [{"type": "input_text", "text": shown}]
        self.save(
            "response_item", {"type": "custom_tool_call_output", "call_id": call, "output": out}
        )
        self.tokens()

    def command(self, command: str, output: str, code: int = 0, status: str = "") -> None:
        base = {"type": "command_execution", "command": shlex.join(["/bin/bash", "-lc", command])}
        self.item(
            {
                **base,
                "aggregated_output": output,
                "exit_code": code,
                "status": status or ("completed" if code == 0 else "failed"),
            },
            {**base, "aggregated_output": "", "exit_code": None, "status": "in_progress"},
        )

    def emit(self, event: dict) -> None:
        """What `stub_agent` prints in Claude Code's shape, as Codex would."""
        if event["type"] == "assistant":
            for block in event["message"]["content"]:
                if block["type"] == "text":
                    self.item({"type": "reasoning", "text": "**Reading the task**"})
                    self.item({"type": "agent_message", "text": block["text"]})
                    self.message("assistant", block["text"])
                    self.said = block["text"]
                else:
                    self.names[block["id"]] = block
        elif event["type"] == "user":
            for block in event["message"]["content"]:
                use, text = self.names[block["tool_use_id"]], str(block["content"])
                if not use["name"].startswith("mcp__"):
                    given = use["input"]
                    pattern = str(given.get("pattern") or given.get("command") or "")
                    line = f"grep -rn -e {shlex.quote(pattern)} history"
                    self.command(line, text)
                    self.script("exec_command", {"cmd": line}, text)
                    continue
                _, server, tool = use["name"].split("__", 2)
                base = {
                    "type": "mcp_tool_call",
                    "server": server,
                    "tool": tool,
                    "arguments": use["input"],
                }
                self.item(
                    {
                        **base,
                        "result": {
                            "content": [{"type": "text", "text": text}],
                            "structured_content": None,
                        },
                        "error": None,
                        "status": "completed",
                    },
                    {**base, "result": None, "error": None, "status": "in_progress"},
                )
                self.script(use["name"], use["input"], text)

    def usage(self) -> dict:
        return {k: v * self.responses for k, v in USAGE.items()}

    def tokens(self) -> None:
        self.responses += 1
        window = {"used_percent": self.percent, "window_minutes": 300, "resets_at": 0}
        self.save(
            "event_msg",
            {
                "type": "token_count",
                "info": {
                    "total_token_usage": {**self.usage(), "total_tokens": 24300 * self.responses},
                    "last_token_usage": {**USAGE, "total_tokens": 24300},
                    "model_context_window": 258400,
                },
                "rate_limits": {"primary": window, "secondary": None},
            },
        )


def tree(workdir: Path) -> dict[str, bytes]:
    return {
        str(p): p.read_bytes()
        for p in workdir.rglob("*")
        if p.is_file() and "history" not in p.relative_to(workdir).parts
    }


def permissions(sandbox: str, settings: dict) -> dict:
    """The permissions of a turn as 0.180.0 writes them: no name of the sandbox is in the file."""

    def entry(kind: str, access: str) -> dict:
        return {"path": {"type": "special", "value": {"kind": kind}}, "access": access}

    entries = [entry("root", "read")]
    if sandbox == "workspace-write":
        entries += [entry("project_roots", "write"), entry("tmpdir", "write")]
        if not settings.get("sandbox_workspace_write", {}).get("exclude_slash_tmp"):
            entries.append(entry("slash_tmp", "write"))
    return {
        "type": "managed",
        "file_system": {"type": "restricted", "entries": entries},
        "network": "restricted",
    }


def read_settings(given: list[str]) -> dict:
    """The `-c` settings; each one is a line of TOML, or it fails. Codex refuses one it does not
    know under `agents`."""
    settings = tomllib.loads("\n".join(given))
    unknown = set(settings.get("agents", {})) - {"enabled"}
    if unknown:
        raise SystemExit(f"Error: unknown field {sorted(unknown)} in `agents`")
    return settings


def execute(argv: list[str], options: argparse.Namespace) -> int:
    parser = argparse.ArgumentParser(prog="codex exec")
    parser.add_argument("--json", action="store_true", required=True)
    parser.add_argument("--skip-git-repo-check", action="store_true", required=True)
    parser.add_argument("--dangerously-bypass-hook-trust", action="store_true", dest="bypass")
    parser.add_argument("--sandbox", choices=("read-only", "workspace-write"), default="read-only")
    parser.add_argument("--model")
    parser.add_argument("--config", "-c", action="append", default=[])
    parser.add_argument("prompt")
    given = parser.parse_args(argv)
    settings = read_settings(given.config)
    session = Session(given, options.fault, options.percent)
    session.out({"type": "thread.started", "thread_id": session.id})
    session.save(
        "session_meta", {"id": session.id, "cwd": str(session.workdir), "cli_version": "0"}
    )
    session.out({"type": "turn.started"})
    if options.fault in ("limit", "sign-in"):
        text = LIMIT if options.fault == "limit" else "401 Unauthorized: please log in again"
        session.out({"type": "error", "message": text})
        session.out({"type": "turn.failed", "error": {"message": text}})
        return 1
    session.hooks("SessionStart", source="startup")
    session.save(
        "turn_context",
        {
            "model": session.model,
            "approval_policy": settings.get("approval_policy", "on-request"),
            "permission_profile": permissions(given.sandbox, settings),
            "multi_agent_version": "v2"
            if settings.get("agents", {}).get("enabled", True) or options.fault == "agents-on"
            else "disabled",
            "effort": settings.get("model_reasoning_effort", "medium"),
        },
    )
    session.message("user", given.prompt)
    session.hooks("UserPromptSubmit", turn_id="turn-1", prompt=given.prompt)
    if options.fault == "unknown-event":
        session.out({"type": "session.mystery"})
    if options.fault == "outside":
        session.command("cat /srv/other-run/history/x", "")
    if options.fault == "declined":
        session.command("curl example.invalid", "", 1, "declined")
    if options.fault == "subagent":
        session.item({"type": "sub_agent_activity", "kind": "completed", "status": "completed"})
    config = session.home / "config.toml"
    table = tomllib.loads(config.read_text()).get("mcp_servers", {}) if config.is_file() else {}
    bench = session.workdir.parent.parent / "bench"
    stub = ["stub_agent.py", str(session.workdir), str(bench / "prompt.md")]
    stub += ["--mode", options.mode, "--queries", options.queries]
    if table:
        servers = bench / "fake-codex-mcp.json"
        servers.write_text(json.dumps({"mcpServers": table}))
        stub += ["--mcp-config", str(servers)]
    before = tree(session.workdir)
    stub_agent.emit = session.emit
    sys.argv = stub
    stub_agent.main()
    after = tree(session.workdir)
    changes = [
        {"path": p, "kind": "update" if p in before else "add"}
        for p in sorted(after)
        if before.get(p) != after[p]
    ]
    if changes:
        session.item({"type": "file_change", "changes": changes, "status": "completed"})
    session.tokens()
    session.hooks(
        "Stop", turn_id="turn-1", stop_hook_active=False, last_assistant_message=session.said
    )
    session.out({"type": "turn.completed", "usage": session.usage()})
    session.hooks("SessionEnd", reason="other")
    return 0


def main() -> int:
    split = sys.argv.index("--") if "--" in sys.argv else len(sys.argv)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--install", type=Path)
    parser.add_argument("--mode", default="reader")
    parser.add_argument("--queries", default="per-fact")
    parser.add_argument("--fault", default="")
    parser.add_argument("--percent", type=float, default=1.0)
    options = parser.parse_args(sys.argv[1:split])
    if options.install:
        own = [
            a for n, a in enumerate(sys.argv[1:], 1) if "--install" not in sys.argv[n - 1 : n + 1]
        ]
        words = shlex.join([sys.executable, str(Path(__file__).resolve()), *own])
        options.install.mkdir(parents=True, exist_ok=True)
        target = options.install / "codex"
        target.write_text(f'#!/bin/sh\nexec {words} -- "$@"\n')
        target.chmod(0o755)
        return 0
    args = sys.argv[split + 1 :]
    if args == ["--version"]:
        print(VERSION)
    elif args == ["exec", "--help"]:
        print(
            "--json --skip-git-repo-check --dangerously-bypass-hook-trust --sandbox --model --config"
        )
    elif args[:2] == ["features", "list"]:
        parser = argparse.ArgumentParser(prog="codex features list")
        parser.add_argument("--config", "-c", action="append", default=[])
        read_settings(parser.parse_args(args[2:]).config)
        for name in ("apps", "hooks", "memories", "multi_agent", "multi_agent_v2"):
            print(f"{name}  stable  true")
    elif args == ["login", "status"]:
        return 1 if options.fault == "sign-in" else 0
    elif args[:2] == ["mcp", "list"]:
        config = Path(os.environ["CODEX_HOME"], "config.toml")
        print(json.dumps([{"name": n} for n in tomllib.loads(config.read_text())["mcp_servers"]]))
    elif args[:1] == ["sandbox"]:
        words = args[args.index("--") + 1 :]  # no sandbox: a stand-in
        if options.fault == "no-python" and "python" in words[-1].split()[0]:
            return 127
        return subprocess.run(words).returncode
    elif args[:1] == ["exec"]:
        return execute(args[1:], options)
    else:
        print(f"the stand-in has no `codex {' '.join(args)}`", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
