"""Grok Build's headless output, read for the long-history benchmark.

The driver starts Grok Build as `grok -p ... --output-format streaming-json` (`agent_grok.sh`)
and reads what the session printed. The shapes below are from Grok Build's own documentation:

* docs.grok.com, Build, CLI, *Headless and scripting*: `-p`, `--output-format plain|json|
  streaming-json`, newline-delimited JSON events as they arrive.
* The user guide in the xai-org/grok-build repository, *Headless mode*
  (`docs/user-guide/14-headless-mode.md`): every line is an object tagged with `type`. `text` and
  `thought` carry a chunk in `data`; `tool_call` (`toolCallId`, `toolName`, `title`, `kind`,
  `status`, `rawInput`, `content`, `locations`) starts a tool call and `tool_call_update`
  (`toolCallId`, `status`, `content`, `rawOutput`) reports its progress or result; `usage` comes
  once per model response; `end` is always last and carries `stopReason`, `sessionId`,
  `num_turns`, `usage` (`input_tokens`, uncached only, `cache_read_input_tokens`,
  `cache_creation_input_tokens`, `output_tokens`, `reasoning_tokens`, `total_tokens`),
  `modelUsage` keyed by model, and `total_cost_usd` unless `cost_is_partial` or
  `usage_is_incomplete` is set (an absent cost means not reported, not free); `error` carries
  `message`; `max_turns_reached` and `auto_compact_*` may appear. The list is not closed:
  consumers switch on `type`.
* A model reaches an MCP tool through Grok Build's `use_tool`, whose input names it
  (`{"tool_name": "memoryking__recall", "tool_input": {...}}`), as live sessions of `grok` 1.0.106
  recorded it in `updates.jsonl` (`tests/test_grok_build.py`); tools are named
  `<server>__<tool>`.
* A tool call that no permission rule allows is refused, and on Grok Build the refusal ends
  the whole session (a rehearsal of `grok` 1.0.106 recorded it): the call's last
  `tool_call_update` says `User cancelled the execution` (status `failed` or `cancelled`), the
  standard error has a line `permission required: <call> was not run, as a headless run cannot
  ask for approval`, and `end` comes with `stopReason` `cancelled`, a `requestId` and complete
  usage, and exit code 0. A cancel by signal is documented differently: an empty `requestId`
  and `usage_is_incomplete`. `translate` records the first as `ended_by_refusal` and the second
  as `interrupted`; both are harness faults.
* The session's transcript, `$GROK_HOME/sessions/<folder>/<session id>/updates.jsonl`, holds
  Grok Build's `_x.ai/session/update` lines with each `hook_execution` (the event and each hook's
  run), as the live checks recorded it. A hook's output never reaches the model on this host.

`translate` turns the stream into the events of Claude Code's `stream-json` that `grading`
already reads (an assistant `tool_use` and a user `tool_result` per tool call, assistant text,
one `result` from `end`), so every arm on both hosts is graded and searched for canaries and
needle sentences by the same code. A figure Grok Build does not report is left out of the
`result`, so the run record says it is absent, never zero. What does not match the documented
shapes is listed in `problems`, and the driver stops loudly on it.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path

# Documented `streaming-json` types (and `auto_compact_*`, matched by prefix).
KNOWN_TYPES = frozenset(
    {
        "text",
        "thought",
        "tool_call",
        "tool_call_update",
        "usage",
        "plan",
        "available_commands",
        "end",
        "error",
        "max_turns_reached",
    }
)
# Types of another output format (Claude Code's `stream-json`, Grok Build's
# `streaming-messages-json`): seeing one means the command did not ask for `streaming-json`.
OTHER_FORMAT_TYPES = frozenset({"system", "assistant", "user", "result"})
# Built-in tools by Grok Build's tool id (the user guide: `run_terminal_cmd` is the shell, and
# `read_file`, `grep`, `list_dir`, `search_replace`, `web_search`, `web_fetch`), given the names
# `grading` knows from Claude Code; then by the call's ACP `kind`.
BUILTIN = {
    "run_terminal_cmd": "Bash",
    "read_file": "Read",
    "grep": "Grep",
    "list_dir": "Glob",
    "search_replace": "Edit",
    "edit_file": "Edit",
    "write_file": "Write",
    "web_fetch": "WebFetch",
    "web_search": "WebSearch",
}
BY_KIND = {"execute": "Bash", "read": "Read", "search": "Grep", "edit": "Edit", "fetch": "WebFetch"}
META_TOOLS = ("search_tool", "use_tool")
FINISHED = ("completed", "failed", "cancelled")
FAILED = ("failed", "cancelled")
DENIED = re.compile(r"permission|denied|not allowed|refus|blocked|rejected", re.IGNORECASE)
# What the last update of a call that no rule allowed says, and what the standard error says.
REFUSED_TEXT = "User cancelled the execution"
PERMISSION_LINE = re.compile(r"permission required: .* was not run", re.IGNORECASE)


def _content_text(content) -> str:
    """The text of ACP tool-call content: `content` blocks (a text block inside), or plain text;
    never a `diff` (a file body the agent wrote) or a `terminal` reference."""
    items = content if isinstance(content, list) else [content]
    out = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict) and item.get("type") == "content":
            inner = item.get("content")
            if isinstance(inner, dict):
                out.append(str(inner.get("text") or ""))
            elif isinstance(inner, str):
                out.append(inner)
        elif isinstance(item, dict) and item.get("type") == "text":
            out.append(str(item.get("text") or ""))
    return "\n".join(t for t in out if t)


def _raw_output_text(raw) -> str:
    """What a tool's `rawOutput` holds as text, when its `content` held none (a shell command's
    output may come only there)."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        parts = [
            str(raw[k])
            for k in ("output", "stdout", "stderr", "result", "text", "content")
            if isinstance(raw.get(k), str) and raw[k]
        ]
        if parts:
            return "\n".join(parts)
    return json.dumps(raw)


def _call_text(event: dict) -> str:
    """The text a tool call's event carries: its `content`, else its `rawOutput`."""
    return _content_text(event.get("content")) or _raw_output_text(event.get("rawOutput"))


def _grok_name(event: dict) -> str:
    """The tool a call is of: the `tool_name` a `use_tool` call gives, else `toolName`, else
    `title`."""
    name = event.get("toolName") or event.get("title") or ""
    name = name if isinstance(name, str) else ""
    raw = event.get("rawInput")
    if name == "use_tool" and isinstance(raw, dict) and isinstance(raw.get("tool_name"), str):
        return raw["tool_name"]
    return name


def is_mcp(name: str) -> bool:
    """An MCP tool as Grok Build names it, `<server>__<tool>`."""
    return "__" in name.strip("_") and name not in BUILTIN


def analysis_name(name: str, kind: str | None) -> str:
    """The Claude Code name `grading` reads for a Grok Build tool."""
    if is_mcp(name):
        return f"mcp__{name}"
    if name in BUILTIN:
        return BUILTIN[name]
    return BY_KIND.get(kind or "", name)


def translate(stream: str) -> tuple[str, dict]:
    """(the stream as Claude Code `stream-json` lines for `grading`, a summary of what Grok Build
    reported). The summary holds counts and names, never text from the session."""
    out: list[dict] = []
    calls: dict[str, dict] = {}
    pending: list[str] = []
    types: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    s = {
        "events": 0,
        "non_json_lines": 0,
        "unnamed_calls": 0,
        "use_tool_calls": 0,
        "use_tool_without_name": 0,
        "updates_for_unknown_calls": 0,
        "failed_calls": 0,
        "denied_calls": 0,
        "denied_tools": {},
        "errors": 0,
        "max_turns_reached": False,
        "listed_tools": None,  # `available_commands`, when Grok Build prints it
        "listed_mcp_tools": None,
    }
    end: dict | None = None
    error: dict | None = None
    first_model_event = None
    last: dict[str, tuple[object, str]] = {}  # each call's last status and text
    denied: dict[str, str] = {}  # refused calls: id to the tool's name

    def flush() -> None:
        if pending:
            out.append(
                {
                    "type": "assistant",
                    "message": {"content": [{"type": "text", "text": "".join(pending)}]},
                }
            )
            pending.clear()

    def finish(call: dict, event: dict) -> None:
        if call["done"]:
            return
        call["done"] = True
        status = event.get("status")
        text = _call_text(event)
        failed = status in FAILED
        if failed:
            s["failed_calls"] += 1
            if DENIED.search(text):
                denied[call["id"]] = call["name"]
        out.append(
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": call["id"],
                            "content": text,
                            "is_error": failed,
                        }
                    ]
                },
            }
        )

    for line in stream.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            s["non_json_lines"] += 1
            continue
        if not isinstance(event, dict):
            s["non_json_lines"] += 1
            continue
        s["events"] += 1
        kind = str(event.get("type"))
        types[kind] += 1
        if kind in ("text", "tool_call") and first_model_event is None:
            first_model_event = s["events"]
        if kind == "text":
            pending.append(str(event.get("data") or event.get("text") or ""))
        elif kind == "tool_call":
            flush()
            ident = str(event.get("toolCallId") or f"call-{len(calls)}")
            name = _grok_name(event)
            raw = event.get("rawInput")
            via_use_tool = (event.get("toolName") or event.get("title")) == "use_tool"
            if not name:
                s["unnamed_calls"] += 1
            if via_use_tool:
                s["use_tool_calls"] += 1
                if name == "use_tool":
                    s["use_tool_without_name"] += 1
            given = raw
            if via_use_tool and name != "use_tool" and isinstance(raw, dict):
                given = raw.get("tool_input", {})
            tools[name or "?"] += 1
            use = {
                "type": "tool_use",
                "id": ident,
                "name": analysis_name(name, event.get("kind")),
                "input": given if isinstance(given, dict) else {"value": given},
            }
            out.append({"type": "assistant", "message": {"content": [use]}})
            calls[ident] = {"id": ident, "done": False, "use": use, "name": name or "?"}
            last[ident] = (event.get("status"), _call_text(event))
            if event.get("status") in FINISHED:
                finish(calls[ident], event)
        elif kind == "tool_call_update":
            ident = str(event.get("toolCallId") or "")
            call = calls.get(ident)
            if call is None:
                s["updates_for_unknown_calls"] += 1
                continue
            if isinstance(event.get("rawInput"), dict) and not call["use"]["input"]:
                call["use"]["input"] = event["rawInput"]
            last[ident] = (event.get("status"), _call_text(event))
            if event.get("status") in FINISHED:
                flush()
                finish(call, event)
        elif kind == "end":
            end = event
        elif kind == "error":
            s["errors"] += 1
            error = error or event
        elif kind == "max_turns_reached":
            s["max_turns_reached"] = True
        elif kind == "available_commands":
            names = [
                t if isinstance(t, str) else str(t.get("name", ""))
                for t in event.get("tools") or []
                if isinstance(t, (str, dict))
            ]
            s["listed_tools"] = len(names)
            s["listed_mcp_tools"] = sorted(n for n in names if is_mcp(n))
    flush()
    for ident, (status, text) in last.items():
        if status in FAILED and REFUSED_TEXT.lower() in text.lower():
            denied[ident] = calls[ident]["name"]
    s["denied_calls"] = len(denied)
    s["denied_tools"] = dict(sorted(Counter(denied.values()).items()))
    final = end or error
    if final is not None:
        result: dict = {
            "type": "result",
            "is_error": end is None,
            "subtype": "success" if end is not None else "error",
        }
        usage = final.get("usage")
        if isinstance(usage, dict):
            result["usage"] = usage
        if isinstance(final.get("total_cost_usd"), (int, float)):
            result["total_cost_usd"] = final["total_cost_usd"]
        if isinstance(final.get("num_turns"), int):
            result["num_turns"] = final["num_turns"]
        out.append(result)
    models = (end or {}).get("modelUsage")
    # A refusal ends the session with a request id and complete usage; a signal does not.
    cancelled = (end or {}).get("stopReason") == "cancelled"
    by_signal = cancelled and (
        not (end or {}).get("requestId") or bool((end or {}).get("usage_is_incomplete"))
    )
    usage = (end or {}).get("usage") if isinstance((end or {}).get("usage"), dict) else {}
    s.update(
        {
            "format": "streaming-json",
            "event_types": dict(sorted(types.items())),
            "unknown_types": sorted(
                t for t in types if t not in KNOWN_TYPES and not t.startswith("auto_compact_")
            ),
            "other_format_types": sorted(t for t in types if t in OTHER_FORMAT_TYPES),
            "tool_calls": dict(sorted(tools.items())),
            "mcp_tool_calls": {k: v for k, v in sorted(tools.items()) if is_mcp(k)},
            "search_tool_calls": tools.get("search_tool", 0),
            "has_end": end is not None,
            "error_before_first_model_event": error is not None and first_model_event is None,
            "stop_reason": (end or {}).get("stopReason"),
            "turns": (end or {}).get("num_turns"),
            "models": sorted(models) if isinstance(models, dict) and models else None,
            "model_calls": (
                sum(int(v.get("modelCalls") or 0) for v in models.values() if isinstance(v, dict))
                if isinstance(models, dict) and models
                else None
            ),
            "reasoning_tokens": usage.get("reasoning_tokens") if usage else None,
            "cost_is_partial": bool((end or {}).get("cost_is_partial")),
            "usage_is_incomplete": bool((end or {}).get("usage_is_incomplete")),
            "ended_by_refusal": cancelled and not by_signal,
            "interrupted": by_signal,
        }
    )
    return "\n".join(json.dumps(e) for e in out) + ("\n" if out else ""), s


def problems(summary: dict, stdout: str, timed_out: bool) -> list[str]:
    """Where the stream does not look like what `translate` was written for. Any one of these
    means the parser cannot be trusted for this `grok` version: the driver stops loudly."""
    found = []
    if stdout.strip() and not summary["events"]:
        found.append(
            "the standard output holds no JSON event: is `--output-format streaming-json` what this "
            "grok prints?"
        )
    if summary["non_json_lines"]:
        found.append(f"{summary['non_json_lines']} line(s) of standard output are not JSON events")
    if summary["other_format_types"]:
        found.append("events of another output format: " + ", ".join(summary["other_format_types"]))
    if summary["events"] and not timed_out and not summary["has_end"] and not summary["errors"]:
        found.append("the stream has neither an `end` nor an `error` event")
    if summary["unnamed_calls"]:
        found.append(f"{summary['unnamed_calls']} tool call(s) without `toolName` or `title`")
    if summary["use_tool_without_name"]:
        found.append(
            f"{summary['use_tool_without_name']} `use_tool` call(s) whose input names no tool_name"
        )
    if summary["updates_for_unknown_calls"]:
        found.append(
            f"{summary['updates_for_unknown_calls']} tool call update(s) for a call never started"
        )
    return found


HOOK_EVENTS = {
    "session_start": "SessionStart",
    "session_end": "SessionEnd",
    "stop": "Stop",
    "pre_compact": "PreCompact",
    "post_compact": "PostCompact",
    "user_prompt_submit": "UserPromptSubmit",
}


def transcript_hooks(grok_home: Path) -> dict:
    """The hook runs the session's transcript records (`updates.jsonl` under
    `$GROK_HOME/sessions`): for each event, each hook's name and status, counted. Counts and names
    only."""
    files = sorted(Path(grok_home, "sessions").rglob("updates.jsonl"))
    runs: dict[str, Counter[str]] = {}
    lines = 0
    for path in files:
        for line in path.read_text(errors="replace").splitlines():
            lines += 1
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if not isinstance(value, dict) or value.get("method") != "_x.ai/session/update":
                continue
            params = value.get("params") if isinstance(value.get("params"), dict) else {}
            body = params.get("update") if isinstance(params.get("update"), dict) else params
            if body.get("sessionUpdate") != "hook_execution":
                continue
            event = str(body.get("event_name") or "?")
            seen = runs.setdefault(event, Counter())
            for run in body.get("runs") or []:
                if not isinstance(run, dict):
                    continue
                status = run.get("status")
                status = status.get("status") if isinstance(status, dict) else status
                seen[f"{run.get('name', '?')}:{status or '?'}"] += 1
    return {
        "transcripts": len(files),
        "transcript_lines": lines,
        "hook_runs": {e: dict(sorted(c.items())) for e, c in sorted(runs.items())},
        "hook_events": [HOOK_EVENTS.get(e, e) for e in sorted(runs) if any(runs[e].values())],
    }


def permission_lines(stderr: str) -> int:
    """How many `permission required: <call> was not run` lines the agent's standard error holds
    (a call no rule allowed). A count only: the line names the call, which may hold a path."""
    return sum(1 for line in stderr.splitlines() if PERMISSION_LINE.search(line))


# The reach audit. With `--always-approve` the shell is not limited to the Claude Code arm's
# commands, so each run records the tool inputs that name a place outside its own working
# directory and home, where another run's files or a seeded store could be read.
#
# The rule: the words of a shell command (an argument named `command` or `cmd`), and every
# argument, of any tool, whose name contains `path`, `file`, `dir`, `cwd`, `root` or `folder`,
# are read as paths from the working directory (`~` is the run's home). A word is flagged when
# that path is outside both the working directory and the run's home: an absolute path
# elsewhere, or a relative one that climbs above the working directory with `..`. `/dev/null`
# and a `python` or `python3` interpreter (a path whose last part is `python`, `python3` or
# `python3.N`) are not flagged. A `cd` inside a command is not followed, and a pattern that only
# looks like an absolute path (`grep /api x`) is flagged too; the audit explains such a case.
SHELL_KEYS = ("command", "cmd")
PATH_KEY = re.compile(r"path|file|dir|cwd|root|folder", re.IGNORECASE)
WORD = re.compile(r"[^\s'\"`;|&<>=,]+")
INTERPRETER = re.compile(r"python(3(\.\d+)?)?")
REACH_SAMPLES = 5
REACH_TEXT = 200


def _inputs(value, key: str = ""):
    """(argument text, whether it is a shell command) for each argument the rule reads."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _inputs(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _inputs(v, key)
    elif isinstance(value, str) and (key in SHELL_KEYS or PATH_KEY.search(key)):
        yield value, key in SHELL_KEYS


def outside(word: str, workdir: str, home: str) -> bool:
    """Whether `word`, read as a path from `workdir`, is outside `workdir` and `home`."""
    if word == "~" or word.startswith("~/"):
        path = os.path.join(home, word[2:])
    elif word.startswith("~"):
        return True  # another user's home
    else:
        path = os.path.join(workdir, word)  # an absolute word stays itself
    path = os.path.normpath(path)
    if path == "/dev/null" or INTERPRETER.fullmatch(os.path.basename(path)):
        return False
    return not any(
        path == base or path.startswith(base.rstrip("/") + "/") for base in (workdir, home)
    )


def reach(translated: str, workdir: Path, home: Path) -> dict:
    """The reach audit of a session (the rule above), from its tool calls as `translate` gives
    them: how many tool inputs name a path outside the run's working directory and home, and
    the first few of them, each cut to `REACH_TEXT` characters. These are commands and paths,
    not model prose; they stay with the run record on the machine."""
    base, own = os.path.normpath(str(workdir)), os.path.normpath(str(home))
    count, samples = 0, []
    for line in translated.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") != "assistant":
            continue
        for block in event.get("message", {}).get("content", []):
            if block.get("type") != "tool_use":
                continue
            for text, shell in _inputs(block.get("input")):
                words = WORD.findall(text) if shell else [text.strip()]
                if any(w and outside(w, base, own) for w in words):
                    count += 1
                    if len(samples) < REACH_SAMPLES:
                        samples.append(text[:REACH_TEXT])
    return {"count": count, "samples": samples}
