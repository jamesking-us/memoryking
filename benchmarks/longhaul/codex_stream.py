"""Headless Codex's output, read for the long-history benchmark.

The driver starts Codex as `codex exec --json ...` (`agent_codex.sh`) and reads what the session
printed and the session file Codex saved. It was written from Codex's public documentation as
read on 2026-12-23 (learn.chatgpt.com/docs, where developers.openai.com/codex leads:
non-interactive mode, hooks, configuration reference, command-line reference, authentication,
pricing) and, for shapes the pages do not give, from the published source. Stage T14 confirmed it
with real sessions of Codex CLI 0.166.0. What 0.180.0 adds was read from the source of both tags
(`rust-v0.166.0`, `rust-v0.180.0`) and is confirmed by the first session of a stage on that
version (`CODEX-STAGE.md`). What is relied on:

* Standard output is one JSON object a line: `thread.started` (`thread_id`), `turn.started`,
  `item.started`, `item.updated` and `item.completed` (each with an `item` of a `type` and an
  `id`), `turn.completed` (`usage`), `turn.failed` (`error.message`) and `error` (`message`,
  which may be a retry that the session survives). Progress goes to the standard error.
* Items: `agent_message` and `reasoning` (`text`), `command_execution` (`command`,
  `aggregated_output`, `exit_code`, `status`), `file_change` (`changes`, each a `path` and a
  `kind`; `status`), `mcp_tool_call` (`server`, `tool`, `arguments`, `result.content`,
  `error.message`, `status`), `web_search`, `todo_list`, `error`, `collab_tool_call`, and in
  0.180.0 also `tool_call` and `function_call_output` (a tool's name only), `hook_prompt` and
  `sub_agent_activity`. A `status` is `in_progress`, `completed`, `failed`, `declined` or, in
  0.180.0, `interrupted`. A `tool_call` named `exec` is the script around the calls of a model
  that calls its tools from code; the calls inside have items of their own.
* **A subagent may leave no item.** In 0.166.0 a spawn by the newer agent tools gives none, so
  `subagents` also counts the session files: a subagent has one of its own.
* `usage` holds `input_tokens`, which includes `cached_input_tokens`, `output_tokens`,
  `reasoning_output_tokens` and, in newer versions, `cache_write_input_tokens`; one turn's
  figures in each `turn.completed`. No cost, no duration, no model and no turn count is in the
  stream, so the record leaves them out: absent, never zero.
* **No hook run is in the stream.** What a hook added to the context is a message with the role
  `developer` in the session file; whether each hook ran is read from MemoryKing's own hook log
  (`systems/memoryking.py`, `hook_runs`).
* The session file is `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl`: lines with a
  `type` and a `payload`. `session_meta` has `cli_version`, `turn_context` has `model`,
  `approval_policy`, `multi_agent_version` and the sandbox (`sandbox_policy` in 0.166.0,
  `permission_profile` alone in 0.180.0), `response_item` holds the messages, and `event_msg`
  with a payload of type `token_count` comes after each model response, with
  `info.total_token_usage` and `rate_limits` (`primary` and `secondary`: `used_percent`,
  `window_minutes`). The documentation says this file is not a stable interface, so what is
  missing from it is reported and never guessed.

`translate` gives the events of Claude Code's `stream-json` that `grading` already reads, as
`grok_stream` does for Grok Build. The summary holds counts and names, never text of a session,
an account or a plan.
"""

from __future__ import annotations

import json
import re
import shlex
from collections import Counter
from pathlib import Path

EVENT_TYPES = frozenset(
    {
        "thread.started",
        "turn.started",
        "turn.completed",
        "turn.failed",
        "item.started",
        "item.updated",
        "item.completed",
        "error",
    }
)
ITEM_TYPES = frozenset(
    {
        "agent_message",
        "reasoning",
        "command_execution",
        "file_change",
        "mcp_tool_call",
        "web_search",
        "todo_list",
        "error",
        "tool_call",
        "function_call_output",
        "hook_prompt",
        "collab_tool_call",
        "sub_agent_activity",
    }
)
# Items that are a tool call with an input and a result this module can hand to `grading`.
CALLS = ("command_execution", "file_change", "mcp_tool_call", "web_search")
FAILED = ("failed", "declined", "interrupted")
SUBAGENT_ITEMS = ("collab_tool_call", "sub_agent_activity")
SHELLS = ("sh", "bash", "zsh", "dash")
# A session that ended because the account's window is used up, or because Codex is not signed in.
LIMIT = re.compile(r"usage limit|rate limit|quota|out of credits|too many requests|\b429\b", re.I)
SIGN_IN = re.compile(r"\b401\b|unauthori[sz]ed|not logged in|log ?in again|refresh token", re.I)
# A command the sandbox may have stopped. A count for the reader, not a verdict: a program can
# print these words for its own reasons.
SANDBOX = re.compile(
    r"operation not permitted|read-only file system|bwrap:|landlock|sandbox", re.IGNORECASE
)
# What MemoryKing's hooks put into the context: the start note, and a prompt's recalled items.
START = "MemoryKing is this project's memory;"
RECALLED = re.compile(r"^\d+\. \*\*\[g\d+\]\*\*|^## Lines that hold the prompt's words", re.M)
# The preview Codex leaves of a hook output over its limit names the file with the whole text.
SPILLED = re.compile(r"hook_outputs/")


def unwrapped(command) -> str:
    """The command as the model wrote it, without the shell Codex starts it with
    (`/bin/bash -lc '...'`), so that the shell's own path is not read as one the agent named."""
    if isinstance(command, list):
        words = [str(w) for w in command]
    else:
        text = str(command or "")
        try:
            words = shlex.split(text)
        except ValueError:
            return text
    if (
        len(words) == 3
        and words[0].rsplit("/", 1)[-1] in SHELLS
        and re.fullmatch(r"-[lic]*c", words[1])
    ):
        return words[2]
    return command if isinstance(command, str) else " ".join(words)


def _blocks(content) -> str:
    """The text blocks of an MCP result's `content` or of a message's."""
    out = []
    for block in content if isinstance(content, list) else [content]:
        if isinstance(block, str):
            out.append(block)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            out.append(block["text"])
    return "\n".join(out)


def _call(item: dict) -> tuple[str, dict]:
    """(the name `grading` knows, the input) of a tool item."""
    kind = item.get("type")
    if kind == "command_execution":
        return "Bash", {"command": unwrapped(item.get("command"))}
    if kind == "mcp_tool_call":
        given = item.get("arguments")
        name = f"mcp__{item.get('server') or '?'}__{item.get('tool') or '?'}"
        return name, given if isinstance(given, dict) else {"value": given}
    if kind == "web_search":
        return "WebSearch", {"query": str(item.get("query") or "")}
    paths = [str(c.get("path")) for c in item.get("changes") or [] if isinstance(c, dict)]
    return "Edit", {"file_path": paths}


def _result(item: dict) -> str:
    kind = item.get("type")
    if kind == "command_execution":
        return str(item.get("aggregated_output") or "")
    if kind == "mcp_tool_call":
        error = item.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        result = item.get("result")
        return _blocks(result.get("content")) if isinstance(result, dict) else ""
    return ""


def _number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _message(event: dict) -> str:
    error = event.get("error")
    return str((error.get("message") if isinstance(error, dict) else event.get("message")) or "")


def translate(stream: str, hook_texts: list[tuple[str, str]] = ()) -> tuple[str, dict]:
    """(the stream as Claude Code `stream-json` lines for `grading`, a summary of what Codex
    reported). `hook_texts` are the (event, text) pairs `session_files` found in the session
    file: they become hook events, so the memory a hook put in front of the model is counted
    and searched for the needed facts as on Claude Code."""
    out: list[dict] = [
        {"type": "system", "subtype": "hook_response", "hook_event": e, "stdout": text}
        for e, text in hook_texts
    ]
    types: Counter[str] = Counter()
    items: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    refused: Counter[str] = Counter()
    open_calls: dict[str, str] = {}
    usage: Counter[str] = Counter()
    reported: set[str] = set()
    s = {
        "events": 0,
        "non_json_lines": 0,
        "malformed_items": 0,
        "failed_calls": 0,
        "sandbox_hints": 0,
        "errors": 0,
        "turns_completed": 0,
        "turns_without_usage": 0,
        "turn_failed": False,
    }
    first_model_event = False
    messages: list[str] = []
    for line in stream.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if not isinstance(event, dict):
            s["non_json_lines"] += 1
            continue
        s["events"] += 1
        kind = str(event.get("type"))
        types[kind] += 1
        if kind == "turn.completed":
            s["turns_completed"] += 1
            given = event.get("usage")
            if not isinstance(given, dict) or not _number(given.get("input_tokens")):
                s["turns_without_usage"] += 1
                continue
            reported.update(k for k, v in given.items() if isinstance(v, int))
            for key in given:
                usage[key] += _number(given[key])
        elif kind in ("turn.failed", "error"):
            s["errors"] += 1
            s["turn_failed"] |= kind == "turn.failed"
            messages.append(_message(event))
        elif kind.startswith("item."):
            item = event.get("item")
            if not isinstance(item, dict) or not item.get("type") or not item.get("id"):
                s["malformed_items"] += 1
                continue
            sort, ident = str(item["type"]), str(item["id"])
            done = kind == "item.completed"
            if done:
                items[sort] += 1
            if sort not in ("error", "hook_prompt"):
                first_model_event = True
            if sort == "agent_message" and done:
                text = {"type": "text", "text": str(item.get("text") or "")}
                out.append({"type": "assistant", "message": {"content": [text]}})
            elif sort in ("tool_call", "function_call_output") and done:
                tools[f"{sort}:{item.get('tool') or item.get('name') or '?'}"] += 1
            elif sort in CALLS:
                if not done:
                    open_calls[ident] = sort
                    continue
                open_calls.pop(ident, None)
                name, given = _call(item)
                if name.endswith("?") or (sort == "command_execution" and not given["command"]):
                    s["malformed_items"] += 1
                    continue
                tools[name] += 1
                text = _result(item)
                status = item.get("status")
                exit_code = item.get("exit_code")
                failed = status in FAILED or (isinstance(exit_code, int) and exit_code != 0)
                s["failed_calls"] += failed
                if status == "declined":
                    refused[name] += 1
                if sort == "mcp_tool_call" and failed and re.search(r"approv|declin|cancel", text):
                    refused[name] += 1
                if sort == "command_execution" and failed and SANDBOX.search(text):
                    s["sandbox_hints"] += 1
                use = {"type": "tool_use", "id": ident, "name": name, "input": given}
                back = {
                    "type": "tool_result",
                    "tool_use_id": ident,
                    "content": text,
                    "is_error": bool(failed),
                }
                out.append({"type": "assistant", "message": {"content": [use]}})
                out.append({"type": "user", "message": {"content": [back]}})
    ended = bool(s["turns_completed"] or s["turn_failed"])
    if ended:
        cached, written = usage["cached_input_tokens"], usage["cache_write_input_tokens"]
        total = usage["input_tokens"]
        # Whether the cache writes are part of `input_tokens` is not documented; they are taken
        # out of it when they fit, so that the parts always add up to what Codex reported.
        written = written if cached + written <= total else 0
        result: dict = {"type": "result", "is_error": s["turn_failed"]}
        if usage:
            result["usage"] = {
                "input_tokens": max(total - cached - written, 0),
                "cache_read_input_tokens": cached,
                "cache_creation_input_tokens": written,
                "output_tokens": usage["output_tokens"],
            }
        out.append(result)
    said = "\n".join(messages) if s["turn_failed"] or not s["turns_completed"] else ""
    s.update(
        {
            "format": "exec --json",
            "event_types": dict(sorted(types.items())),
            "unknown_types": sorted(t for t in types if t not in EVENT_TYPES),
            "items": dict(sorted(items.items())),
            "unknown_items": sorted(t for t in items if t not in ITEM_TYPES),
            "tool_calls": dict(sorted(tools.items())),
            "mcp_tool_calls": {
                k[len("mcp__") :]: v for k, v in sorted(tools.items()) if k.startswith("mcp__")
            },
            "refused_calls": dict(sorted(refused.items())),
            "unfinished_calls": len(open_calls),
            "usage": {k: usage[k] for k in sorted(reported)} or None,
            "failed_before_first_model_event": bool(messages) and not first_model_event,
            "usage_limit": bool(LIMIT.search(said)),
            "sign_in_failed": bool(SIGN_IN.search(said)) and not LIMIT.search(said),
        }
    )
    return "\n".join(json.dumps(e) for e in out) + ("\n" if out else ""), s


def problems(summary: dict, saved: dict, stdout: str, timed_out: bool) -> list[str]:
    """Where the output does not look like what this module was written for. Any one of these
    means the parser cannot be trusted for this Codex version: the driver stops loudly."""
    found = []
    if stdout.strip() and not summary["events"]:
        found.append("the standard output holds no JSON event: was `--json` accepted?")
    if summary["non_json_lines"]:
        found.append(f"{summary['non_json_lines']} line(s) of standard output are not JSON events")
    if summary["unknown_types"]:
        found.append("unknown event types: " + ", ".join(summary["unknown_types"]))
    if summary["unknown_items"]:
        found.append("unknown item types: " + ", ".join(summary["unknown_items"]))
    if summary["malformed_items"]:
        found.append(f"{summary['malformed_items']} item(s) without the documented fields")
    if summary["turns_without_usage"]:
        found.append("a `turn.completed` event reports no input tokens")
    if timed_out or not summary["events"]:
        return found
    if not summary["turns_completed"] and not summary["errors"]:
        found.append("the stream has no `turn.completed`, `turn.failed` or `error` event")
    if summary["turns_completed"]:
        if not saved["files"]:
            found.append("Codex saved no session file under CODEX_HOME/sessions")
        elif not saved["models"]:
            found.append("the session file names no model (`turn_context`)")
    return found


def subagents(summary: dict, saved: dict) -> str:
    """How the session shows that a subagent was started, or an empty text."""
    signs = [f"{summary['items'][k]} {k}" for k in SUBAGENT_ITEMS if summary["items"].get(k)]
    if saved["files"] > 1:
        signs.append(f"{saved['files']} session files")
    return ", ".join(signs)


def _sandbox(body: dict) -> str:
    """The sandbox of a turn by the name the command line gives it. 0.180.0 writes no name but
    the permissions, so they are read: what differs from the asked-for sandbox is added."""
    policy = body.get("sandbox_policy")
    if policy:
        return str(policy.get("type") if isinstance(policy, dict) else policy)
    profile = body.get("permission_profile")
    if not isinstance(profile, dict):
        return ""
    if profile.get("type") != "managed":
        return str(profile.get("type"))
    files = profile.get("file_system") or {}
    if files.get("type") != "restricted":
        return "no limit on files"
    written = [e.get("path") or {} for e in files.get("entries") or [] if e["access"] == "write"]
    name = "workspace-write" if written else "read-only"
    if any((p.get("value") or {}).get("kind") == "slash_tmp" for p in written):
        name += ", /tmp writable"
    return name if profile.get("network") == "restricted" else name + ", network on"


def _hook_event(text: str) -> str | None:
    """Which of MemoryKing's hooks a developer message came from, by the text it begins with."""
    if START in text[:400]:
        return "SessionStart"
    return "UserPromptSubmit" if RECALLED.search(text) else None


def session_files(codex_home: Path) -> tuple[dict, list[tuple[str, str]]]:
    """(what the saved session files say, the texts MemoryKing's hooks put into the context)."""
    files = sorted(Path(codex_home, "sessions").rglob("rollout-*.jsonl"))
    lines = unreadable = responses = spilled = 0
    models: set[str] = set()
    versions: set[str] = set()
    approvals: set[str] = set()
    sandboxes: set[str] = set()
    efforts: set[str] = set()
    agents: set[str] = set()
    totals: Counter[str] = Counter()
    windows: dict[str, dict] = {}
    texts: list[tuple[str, str]] = []
    for path in files:
        last: dict = {}
        for line in path.read_text(errors="replace").splitlines():
            lines += 1
            try:
                value = json.loads(line)
            except ValueError:
                value = None
            body = value.get("payload") if isinstance(value, dict) else None
            if not isinstance(body, dict):
                unreadable += 1
                continue
            kind = value.get("type")
            if kind == "session_meta" and body.get("cli_version"):
                versions.add(str(body["cli_version"]))
            elif kind == "turn_context":
                for into, given in (
                    (models, body.get("model")),
                    (approvals, body.get("approval_policy")),
                    (sandboxes, _sandbox(body)),
                    (agents, body.get("multi_agent_version")),
                    (efforts, body.get("effort")),
                ):
                    if isinstance(given, str) and given:
                        into.add(given)
            elif kind == "event_msg" and body.get("type") == "token_count":
                info = body.get("info")
                total = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(total, dict):
                    responses += 1
                    last = total
                limits = body.get("rate_limits")
                for name in ("primary", "secondary"):
                    window = limits.get(name) if isinstance(limits, dict) else None
                    used = window.get("used_percent") if isinstance(window, dict) else None
                    if isinstance(used, (int, float)):
                        seen = windows.setdefault(name, {"first_percent": used})
                        seen["last_percent"] = used
                        seen["window_minutes"] = window.get("window_minutes")
            elif (
                kind == "response_item"
                and body.get("type") == "message"
                and body.get("role") == "developer"
            ):
                for block in body.get("content") or []:
                    text = _blocks(block)
                    event = _hook_event(text)
                    if event:
                        texts.append((event, text))
                        spilled += bool(SPILLED.search(text))
        totals.update({k: v for k, v in last.items() if isinstance(v, int)})
    return {
        "files": len(files),
        "lines": lines,
        "unreadable_lines": unreadable,
        "models": sorted(models),
        "cli_versions": sorted(versions),
        "approval_policies": sorted(approvals),
        "sandboxes": sorted(sandboxes),
        "efforts": sorted(efforts),
        "multi_agent_versions": sorted(agents),
        "model_responses": responses or None,
        "usage": dict(sorted(totals.items())) or None,
        "usage_windows": windows,
        "hook_texts": dict(sorted(Counter(e for e, _ in texts).items())),
        "hook_texts_cut": spilled,
    }, texts
