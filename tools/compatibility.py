"""Hold the compatibility statement: today's stable surfaces against the committed baseline.

docs/reference.md (Compatibility) says what stays compatible from 1.0. This reads those
surfaces from the code (the commands and options, the memory tools' arguments and results,
the JSON the commands print, the error codes, the Python client, the profile file and the
environment variables) and compares them with `tests/fixtures/compatibility/surfaces.json`.
Something removed, renamed, retyped or newly required is reported; an addition is not.

    python tools/compatibility.py --check                       # what the test runs
    python tools/compatibility.py --update                      # record additions (each release)
    python tools/compatibility.py --update --allow-incompatible # record a deliberate break

The last is for a break the statement allows (before 1.0, or in a major release); say it in
the changelog in the same commit.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import importlib
import importlib.util
import inspect
import io
import json
import os
import re
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
BASELINE = ROOT / "tests/fixtures/compatibility/surfaces.json"

# Commands and options the reference names as experimental: not in the baseline.
EXPERIMENTAL_COMMANDS = {
    "consolidate",
    "draft-proposals",
    "egress-audit",
    "embeddings",
    "unreviewed",
}
EXPERIMENTAL_OPTIONS = {
    "--consolidate-every",
    "--consolidate-idle",
    "--consolidate-model",
    "--consolidate-project",
    "--consolidate-provider",
    "--egress-policy",
    "--model",
    "--provider",
}
# `relay` is what one MemoryKing says to another; setup keeps both sides on one version.
INTERNAL_COMMANDS = {"relay"}
CONTRACTS = ("retrieval", "working", "handoff")
PYTHON = {
    "memoryking.client": (
        "connect",
        "MemoryKing",
        "AsyncClient",
        "AsyncLocalClient",
        "AsyncSharedClient",
    ),
    "memoryking.sdk": ("LocalClient",),
    "memoryking.shared_sdk": ("SharedClient",),
    "memoryking.memory_api": (
        "Remembered",
        "Briefing",
        "Progress",
        "Resumed",
        "HandOff",
        "Source",
        "FailedAttempt",
    ),
    "memoryking.domain.local": ("LocalError",),
}
# Client methods for the experimental protocols.
EXPERIMENTAL_METHODS = {
    "atlas",
    "embedding",
    "experience",
    "inference_status",
    "inspection",
    "knowledge",
    "processing",
    "repository",
    "user",
    "user_project",
}


# The command line


def options_of(parser: argparse.ArgumentParser, *, hidden: bool = False) -> dict[str, Any]:
    """A parser's grammar: options by name, positionals in order, and its subcommands.
    `hidden` also lists what `--help` leaves out: a deprecated option may be hidden, not gone."""
    tree: dict[str, Any] = {"options": {}, "positionals": [], "exclusive": [], "commands": {}}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            tree["command_required"] = bool(action.required)
            for name, child in action.choices.items():
                tree["commands"][name] = options_of(child, hidden=hidden)
            continue
        if isinstance(action, argparse._HelpAction):
            continue
        if action.help == argparse.SUPPRESS and not hidden:
            continue
        grammar = {
            "takes": 1 if action.nargs is None else action.nargs,
            "repeats": isinstance(action, argparse._AppendAction),
            "required": bool(action.required),
            "choices": [str(c) for c in action.choices] if action.choices else None,
            "number": getattr(action.type, "__name__", None) in {"int", "float"},
        }
        if action.option_strings:
            for name in action.option_strings:
                tree["options"][name] = grammar
        else:
            tree["positionals"].append({"name": action.dest, **grammar})
    for group in parser._mutually_exclusive_groups:
        tree["exclusive"].append(
            sorted(a.option_strings[0] for a in group._group_actions if a.option_strings)
        )
    return tree


def without_experimental(tree: dict[str, Any]) -> dict[str, Any]:
    kept = dict(tree)
    kept["options"] = {k: v for k, v in tree["options"].items() if k not in EXPERIMENTAL_OPTIONS}
    kept["commands"] = {
        name: without_experimental(child)
        for name, child in tree["commands"].items()
        if name not in EXPERIMENTAL_COMMANDS | INTERNAL_COMMANDS
    }
    return kept


def programs(*, hidden: bool = False) -> dict[str, Any]:
    from memoryking import __main__, hook_cli
    from memoryking.adapters import stdio

    # The defaults come from the environment; the grammar does not.
    trees = {
        "memoryking": options_of(__main__.build_parser(), hidden=hidden),
        "memoryking mcp": options_of(stdio.build_parser(), hidden=hidden),
        "memoryking-hook": options_of(hook_cli.build_parser(), hidden=hidden),
    }
    # `memoryking mcp` takes its words from the bridge's own parser.
    del trees["memoryking"]["commands"]["mcp"]
    return trees


def command_problems(old: dict[str, Any], new: dict[str, Any], at: str) -> list[str]:
    problems = []
    for name, was in old["options"].items():
        now = new["options"].get(name)
        if now is None:
            problems.append(f"{at}: option {name} removed")
        else:
            problems += value_problems(was, now, f"{at} {name}")
    for name, now in new["options"].items():
        if name not in old["options"] and now["required"]:
            problems.append(f"{at}: new option {name} is required")
    for number, now in enumerate(new["positionals"]):
        if number < len(old["positionals"]):
            was = old["positionals"][number]
            problems += value_problems(was, now, f"{at} {was['name']}")
        elif now["takes"] not in {"?", "*"}:
            problems.append(f"{at}: new argument {now['name']} is required")
    if len(new["positionals"]) < len(old["positionals"]):
        problems.append(f"{at}: an argument was removed")
    for group in new["exclusive"]:
        held = [name for name in group if name in old["options"]]
        if len(held) > 1 and not any(set(held) <= set(was) for was in old["exclusive"]):
            problems.append(f"{at}: {', '.join(held)} no longer work together")
    if new.get("command_required") and old.get("command_required") is False:
        problems.append(f"{at}: a subcommand is now required")
    for name, child in old["commands"].items():
        if name not in new["commands"]:
            problems.append(f"{at}: command {name} removed")
        else:
            problems += command_problems(child, new["commands"][name], f"{at} {name}")
    return problems


def value_problems(old: dict[str, Any], new: dict[str, Any], at: str) -> list[str]:
    problems = []
    if new["takes"] != old["takes"]:
        problems.append(f"{at}: takes {new['takes']} value(s), not {old['takes']}")
    if old["repeats"] and not new["repeats"]:
        problems.append(f"{at}: can no longer be repeated")
    if new["required"] and not old["required"]:
        problems.append(f"{at}: is now required")
    if new["number"] and not old["number"]:
        problems.append(f"{at}: now takes a number only")
    if new["choices"] is not None:
        gone = set(old["choices"] or []) - set(new["choices"])
        if old["choices"] is None or gone:
            problems.append(f"{at}: no longer takes {', '.join(sorted(gone)) or 'any value'}")
    return problems


# What a caller sends: JSON Schema

ANNOTATIONS = {"$schema", "$id", "title", "description", "default", "examples"}
LOWER = ("minimum", "minLength", "minItems", "minProperties")
UPPER = ("maximum", "maxLength", "maxItems", "maxProperties")
KNOWN = {
    *("type", "enum", "const", "pattern", "properties", "required", "additionalProperties"),
    *("items", "uniqueItems", "oneOf", "anyOf", "allOf", "$ref", "$defs"),
    *LOWER,
    *UPPER,
}


def bare(node: Any, *, names: bool = False) -> Any:
    """A schema without its prose. `names`: the keys are field names, not schema words."""
    if isinstance(node, dict):
        return {
            key: value
            if key in {"enum", "const", "required"} and not names
            else bare(value, names=key in {"properties", "$defs"} and not names)
            for key, value in node.items()
            if names or key not in ANNOTATIONS
        }
    return [bare(item) for item in node] if isinstance(node, list) else node


class Requests:
    """Whether everything an old request schema took, the new one still takes."""

    def __init__(self, old: dict[str, Any], new: dict[str, Any]):
        self.old_root, self.new_root = old, new
        self.open: set[tuple[str, str]] = set()  # definitions being compared (recursion)

    @staticmethod
    def follow(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
        while "$ref" in node:
            name = node["$ref"].removeprefix("#/$defs/")
            node = {**root["$defs"][name], **{k: v for k, v in node.items() if k != "$ref"}}
        return node

    def branches(self, node: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
        node = self.follow(node, root)
        for word in ("oneOf", "anyOf"):
            if word in node:
                around = {k: v for k, v in node.items() if k not in {word, "$defs"}}
                found = []
                for branch in node[word]:
                    for one in self.branches(branch, root):
                        merged = {**around, **one}
                        for key in ("properties", "required"):
                            if key in around and key in one:
                                merged[key] = (
                                    {**around[key], **one[key]}
                                    if key == "properties"
                                    else [*around[key], *one[key]]
                                )
                        found.append(merged)
                return found
        return [node]

    def problems(self, old: dict[str, Any], new: dict[str, Any], at: str) -> list[str]:
        pair = (json.dumps(old, sort_keys=True), json.dumps(new, sort_keys=True))
        if pair in self.open:
            return []
        self.open.add(pair)
        try:
            found = []
            choices = self.branches(new, self.new_root)
            for branch in self.branches(old, self.old_root):
                # The new branch that fits best says what is wrong with it.
                tried = [self.one(branch, choice, at) for choice in choices]
                found += min(tried, key=len)
            return found
        finally:
            self.open.discard(pair)

    def one(self, old: dict[str, Any], new: dict[str, Any], at: str) -> list[str]:
        problems = []
        for word in sorted((set(new) | set(old)) - KNOWN):
            if old.get(word) != new.get(word):
                problems.append(f"{at}: `{word}` changed")
        if "type" in new:
            was = self.types(old)
            if was is None or not was <= (self.types(new) or set()):
                problems.append(f"{at}: type is {new['type']}, was {old.get('type', 'any')}")
        if "const" in new or "enum" in new:
            takes = [new["const"]] if "const" in new else new["enum"]
            took = [old["const"]] if "const" in old else old.get("enum")
            if took is None:
                problems.append(f"{at}: now takes only {takes}")
            else:
                gone = [value for value in took if value not in takes]
                if gone:
                    problems.append(f"{at}: no longer takes {gone}")
        for word in LOWER:
            if word in new and new[word] > old.get(word, float("-inf")):
                problems.append(f"{at}: {word} raised to {new[word]}")
        for word in UPPER:
            if word in new and new[word] < old.get(word, float("inf")):
                problems.append(f"{at}: {word} lowered to {new[word]}")
        if "pattern" in new and new["pattern"] != old.get("pattern"):
            problems.append(f"{at}: pattern changed")
        if new.get("uniqueItems") and not old.get("uniqueItems"):
            problems.append(f"{at}: items must now be unique")
        for rule in new.get("allOf", []):
            if rule not in old.get("allOf", []):
                problems.append(f"{at}: a condition was added")
        fields = new.get("properties", {})
        for name, was_field in old.get("properties", {}).items():
            if name in fields:
                problems += self.problems(was_field, fields[name], f"{at}.{name}")
            elif new.get("additionalProperties", True) is False:
                problems.append(f"{at}: field {name} removed")
        for name in new.get("required", []):
            if name not in old.get("required", []):
                problems.append(f"{at}: field {name} is now required")
        if new.get("additionalProperties", True) is False and old.get("additionalProperties", True):
            problems.append(f"{at}: other fields are now refused")
        if "items" in new:
            problems += self.problems(old.get("items", {}), new["items"], f"{at}[]")
        return problems

    @staticmethod
    def types(node: dict[str, Any]) -> set[str] | None:
        if "type" not in node:
            values = [node["const"]] if "const" in node else node.get("enum")
            if values is None:
                return None
            return {"null" if v is None else kind(v) for v in values}
        named = node["type"]
        found = {named} if isinstance(named, str) else set(named)
        return found | ({"integer"} if "number" in found else set())


# What a caller receives


def kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "integer" if isinstance(value, int) else "number"
    return {str: "string", list: "array", dict: "object"}[type(value)]


# Counts keyed by a name that says what is counted: the entries are data, not fields.
MAPS = ("capacity", "jobs", "frontiers")
# How a briefing was put together, for people: named in the reference as free to change.
EXPLANATION = {"diagnostics"}


def shape(value: Any, at: str = "", into: dict[str, set[str]] | None = None) -> dict[str, Any]:
    """Every field of a reply by path (`guidance[].reference`), with the types it had."""
    found = {} if into is None else into
    name = kind(value)
    found.setdefault(at or ".", set()).add("number" if name == "integer" else name)
    if isinstance(value, dict):
        last = at.rsplit(".", 1)[-1]
        for key, item in value.items():
            if key not in EXPLANATION:
                counted = last in MAPS or "by_" in last
                shape(item, f"{at}.{'*' if counted else key}", found)
    elif isinstance(value, list):
        for item in value:
            shape(item, f"{at}[]", found)
    return found


def shape_problems(old: dict[str, list[str]], new: dict[str, list[str]], at: str) -> list[str]:
    problems = []
    for path, types in old.items():
        if path not in new:
            if not any(path.startswith(p.split("|")[0]) for p in problems):
                problems.append(f"{path}| {at}: result field {path} removed")
        elif not set(new[path]) <= set(types):
            problems.append(f"{path}| {at}: result field {path} is {new[path]}, was {types}")
    return [text.split("| ", 1)[1] for text in problems]


NOTE = "The retry deadline in payments/retry.py is thirty seconds."


class Session:
    """One disposable store, asked the same things each time, so its replies' fields compare."""

    def __init__(self, base: Path):
        self.base, self.replies = base, {}
        self.profile = ["--config", str(base / "config.toml"), "--profile", "p"]
        self.connection: list[str] = []

    def cli(self, name: str, *words: str, code: int = 0, record: bool = True) -> Any:
        """Run `memoryking ...` in this process; keep the shape of the JSON it prints."""
        from memoryking import __main__

        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="utf-8", write_through=True)
        err = io.StringIO()
        clean = {k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")}
        with (
            mock.patch.dict(os.environ, clean, clear=True),
            mock.patch.object(sys, "argv", ["memoryking", *words]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            status = __main__.main()
        if status != code:
            raise AssertionError(f"{words}: exit {status}, not {code}: {err.getvalue()}")
        reply = json.loads(raw.getvalue() if code == 0 else err.getvalue())
        if record:
            self.keep(name, reply)
        return reply

    def keep(self, name: str, reply: Any) -> None:
        self.replies[name] = {path: sorted(types) for path, types in sorted(shape(reply).items())}

    def ask(self, name: str, *words: str, **options: Any) -> Any:
        return self.cli(name, *words, *self.connection, **options)

    def run(self) -> dict[str, Any]:
        from memoryking.adapters.local_ipc import Server
        from memoryking.adapters.local_store import LocalStore

        store, control = self.base / "store", self.base / "control"
        where = ["--store", str(store), "--control", str(control)]
        self.cli("init", "init", *where)
        self.cli("profile add", *self.profile[:2], "profile", "add", "p", *where)
        with LocalStore(store, control) as opened, Server(opened) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.connection = [
                    *("--socket", str(server.path)),
                    *("--credential", str(control / "owner.credential")),
                ]
                self.commands()
                self.tools(Path(server.path), control / "owner.credential")
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.cli("doctor", "doctor", *where, "--json")
        self.cli("journal pending", "journal", "pending", *where)
        self.cli("backup", "backup", *where, "--backup", str(self.base / "backup"))
        self.cli("gc", "gc", *where)
        self.cli("control-checkpoint", "control-checkpoint", *where)
        self.cli("restore", "restore", *where, "--backup", str(self.base / "backup"))
        self.cli("credential rotate-owner", "credential", "rotate-owner", *where)
        return self.replies

    def commands(self) -> None:
        ask, project = self.ask, ["--project", "main"]
        capture = ["capture", *project, "--source", "notes", "--text"]
        first = ask("capture", *capture, NOTE)["observation"]
        ask("", *capture, "Retry note: payments/retry.py retries once.", record=False)
        ask("recall", "recall", *project, "--query", "retry deadline", "--json")
        ask("recall --start", "recall", *project, "--start", "--json")
        ask("grep", "grep", "retry", "deadline", *project, "--json")
        progress = ["save-progress", *project, "--task", "retry-fix", "--objective", "Fix it"]
        progress += [
            "--state",
            "Patch drafted",
            "--next",
            "Run the tests",
            "--finding",
            "It is one line",
        ]
        progress += ["--blocker", "No CI", "--constraint", "Leave billing alone"]
        ask("save-progress", *progress, "--failed", "Raise it => too slow")
        ask("save-progress --json", *progress, "--json")
        ask("resume", "resume", *project, "--task", "retry-fix", "--json")
        ask("summarize", "summarize", *project, "--task", "retry-fix", "--json")
        ask("status", "status", *project, "--json")
        ask("semantic status", "semantic", "status", "--json")
        ask("semantic disable", "semantic", "disable", *project, "--json")
        ask("reindex", "reindex", *project, "--json")
        ask("health", "health", *project, "--json")
        ask("influence", "influence", first, *project, "--json")
        secret = str(self.base / "agent.credential")
        issue = ["credential", "issue", "agent", *project, "--capabilities", "capture,read"]
        ask("credential issue", *issue, "--expires", "30d", "--output", secret)
        ask("credential list", "credential", "list", "--json")
        ask("credential revoke", "credential", "revoke", "agent", *project)
        ask("pin add", "pin", "add", *project, "--observation", first, "--json")
        ask("pin list", "pin", "list", *project, "--json")
        ask("pin remove", "pin", "remove", *project, "--observation", first, "--json")
        rule = ["trust", "set", *project, "--source", "web", "--level", "untrusted"]
        ask("trust set", *rule, "--json")
        ask("trust list", "trust", "list", *project, "--json")
        held = ["capture", *project, "--source", "web", "--text", "A page about retries."]
        page = ask("", *held, record=False)["observation"]
        ask("trust held", "trust", "held", *project, "--json")
        ask("trust release", "trust", "release", page, *project, "--json")
        ask("capture (named again)", *capture[:-3], "--source", "review", "--text", NOTE)
        ask("user show", "user", "show", "--json")
        ask("user export", "user", "export", "--dir", str(self.base / "me"), "--json")
        vault = ["--dir", str(self.base / "vault"), "--json"]
        ask("vault export", "vault", "export", *project, *vault)
        added = self.base / "vault/main/notes/new.md"
        added.write_text("Retries are logged.\n", encoding="utf-8")
        ask("vault import", "vault", "import", *project, *vault)
        folder = self.base / "app"
        folder.mkdir()
        ask("folders point", "folders", "point", str(folder), "main", "--json")
        ask("folders list", "folders", "list", "--json")
        ask("folders remove", "folders", "remove", str(folder), "--json")
        self.review(first)
        ask("dashboard-login refused", "dashboard-login", "--output", secret, code=2)

    def review(self, first: str) -> None:
        """`review` on two proposals and a retirement request made through the lean tools."""
        from memoryking import lean
        from memoryking.sdk import LocalClient

        client = LocalClient(Path(self.connection[1]), Path(self.connection[3]), "main")
        made = [
            lean.call(client, "propose", {"text": text, "evidence": [first]})
            for text in ("The retry deadline is thirty seconds.", "Retries are cheap.")
        ]
        lean.call(client, "forget", {"memory": first, "why": "It is out of date."})
        project = ["--project", "main"]
        waiting = self.ask("review list", "review", "list", *project, "--json")
        accept, reject = (item["revision"] for item in waiting["proposals"][:2])
        if len(made) != 2 or not waiting["retirement_requests"]:
            raise AssertionError("the proposals and the retirement request were not listed")
        request = waiting["retirement_requests"][0]["request"]
        self.ask("review show", "review", "show", accept, *project, "--json")
        self.ask("review accept", "review", "accept", accept, *project, "--json")
        why = ["--reason", "Not so.", "--json"]
        self.ask("review reject", "review", "reject", reject, *project, *why)
        self.ask("review retire-dismiss", "review", "retire-dismiss", request, *project, *why)

    def tools(self, socket: Path, credential: Path) -> None:
        """The full MCP tools' results, and the refusal every tool answers with."""
        from memoryking.adapters import mcp_common
        from memoryking.sdk import LocalClient

        client = LocalClient(socket, credential, "tools")

        def call(name: str, arguments: dict[str, Any], label: str = "") -> Any:
            reply = mcp_common.run_tool(client, "full", name, arguments)
            if reply["isError"]:
                raise AssertionError(f"{name}: {reply['content'][0]['text']}")
            value = json.loads(reply["content"][0]["text"])
            self.keep(f"{name}{label}", value)
            return value

        request = {"source": "notes", "source_event": "one", "text": NOTE}
        request |= {"readers": None, "classification": "internal", "observed_at_ms": 1}
        made = call("memory_capture", {"key": "one", "request": request})
        reference = {"reference": made["observation"], "kind": "observation"}
        query = {"action": "brief", "args": {"query": "retry deadline"}}
        brief = call("memory_brief", query, " brief")
        text = {"action": "brief", "args": {"query": "retry deadline", "format": "text"}}
        call("memory_brief", text, " brief (text)")
        size = {"start_byte": 0, "end_byte": 8}
        call("memory_fetch", {"action": "fetch", "args": {**reference, **size}}, " fetch")
        receipt = {"receipt": brief["receipt"]}
        call("memory_fetch", {"action": "receipt", "args": receipt}, " receipt")
        call("memory_grep", {"action": "grep", "args": {"words": ["retry"]}})
        state = {"objective": "Fix the deadline", "current_state": "Patch drafted"}
        save = {"action": "save", "args": {"task": "fix", "checkpoint": state}}
        saved = call("memory_checkpoint", save)
        call("memory_resume", {"action": "resume", "args": {"task": "fix"}})
        plan = json.loads((ROOT / "examples/plan.json").read_text(encoding="utf-8"))
        whole = {"task": "plan", "expected_revision": 0, "readers": ["owner"], "plan": plan}
        call("memory_plan", {"action": "plan_save", "args": whole}, " plan_save")
        call("memory_plan", {"action": "plan_get", "args": {"task": "plan"}}, " plan_get")
        call("memory_plan", {"action": "plan_list", "args": {"limit": 10}}, " plan_list")
        offer = {
            "task": "fix",
            "checkpoint": saved["checkpoint"],
            "recipient": "owner",
            "role": "review",
        }
        offer |= {"stage": "handoff", "ttl_ms": 60_000}
        call("memory_handoff", {"action": "prepare", "args": offer}, " prepare")
        call("memory_status", {})
        refused = mcp_common.run_tool(client, "lean", "recall", {"query": 1})
        self.keep("a refused tool call", json.loads(refused["content"][0]["text"]))


@contextlib.contextmanager
def session() -> Iterator[Session]:
    with tempfile.TemporaryDirectory(prefix="mk-compat-", dir="/tmp") as base:
        yield Session(Path(base).resolve())


# The Python client


def signature(function: Any) -> list[dict[str, Any]]:
    found = []
    for name, item in inspect.signature(function).parameters.items():
        if name not in {"self", "cls"}:
            entry = {"name": name, "optional": item.default is not item.empty}
            found.append({**entry, "how": item.kind.name.lower()})
    return found


def python_names() -> dict[str, Any]:
    found: dict[str, Any] = {}
    for module, names in PYTHON.items():
        loaded = importlib.import_module(module)
        for name in names:
            value = getattr(loaded, name, None)
            if value is None:
                continue
            where = f"{module}.{name}"
            if dataclasses.is_dataclass(value):
                found[where] = {"fields": [field.name for field in dataclasses.fields(value)]}
            elif hasattr(value, "__required_keys__"):  # a TypedDict
                found[where] = {"fields": sorted(value.__annotations__)}
            elif inspect.isclass(value):
                methods = {
                    method: signature(function)
                    for method, function in inspect.getmembers(value, callable)
                    if (method == "__init__" or not method.startswith("_"))
                    and method not in EXPERIMENTAL_METHODS
                    and not (issubclass(value, Exception) and method != "__init__")
                }
                found[where] = {"methods": methods}
            else:
                found[where] = {"methods": {"": signature(value)}}
    return found


def python_problems(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    problems = []
    for where, was in old.items():
        now = new.get(where)
        if now is None:
            problems.append(f"{where}: removed")
            continue
        for field in was.get("fields", []):
            if field not in now.get("fields", []):
                problems.append(f"{where}: field {field} removed")
        for method, took in was.get("methods", {}).items():
            at = f"{where}.{method}".rstrip(".")
            takes = now.get("methods", {}).get(method)
            if takes is None:
                problems.append(f"{at}: removed")
                continue
            named = {item["name"]: item for item in takes}
            for item in took:
                found = named.get(item["name"])
                if found is None or found["how"] != item["how"]:
                    problems.append(f"{at}: argument {item['name']} removed or changed")
                elif item["optional"] and not found["optional"]:
                    problems.append(f"{at}: argument {item['name']} is now required")
            before = [i["name"] for i in took if i["how"] == "positional_or_keyword"]
            after = [i["name"] for i in takes if i["how"] == "positional_or_keyword"]
            if after[: len(before)] != before:
                problems.append(f"{at}: positional arguments moved")
            known = {item["name"] for item in took}
            for item in takes:
                variable = item["how"].startswith("var_")
                if item["name"] not in known and not item["optional"] and not variable:
                    problems.append(f"{at}: new argument {item['name']} is required")
    return problems


# Everything together


def names() -> dict[str, list[str]]:
    """Plain lists of names that are only ever added to."""
    sys.path.insert(0, str(ROOT / "tools"))
    from generate_error_codes import raised_codes

    from memoryking import profiles
    from memoryking.adapters.local_store import CAPABILITIES
    from memoryking.domain.hints import HINTS

    variables: set[str] = set()
    for path in (ROOT / "src/memoryking").rglob("*.py"):
        variables.update(re.findall(r'"(MEMORYKING_[A-Z_]+)"', path.read_text(encoding="utf-8")))
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    scripts = re.findall(r"^(memoryking(?:-hook)?) = ", project, re.MULTILINE)
    image = (ROOT / "deploy/local/Dockerfile").read_text(encoding="utf-8")
    kept = r"^((?:ENTRYPOINT|CMD|VOLUME|USER|ENV MEMORYKING_).*)$"
    modules = ("__main__", "hook_cli", "adapters.stdio", "pytest_plugin")
    return {
        "capability": sorted(CAPABILITIES),
        "environment variable": sorted(variables),
        "error code": sorted(set(HINTS) | raised_codes()),
        "image setting": re.findall(kept, image, re.MULTILINE),
        "installed command": sorted(scripts),
        "module": [
            f"memoryking.{name}"
            for name in modules
            if importlib.util.find_spec(f"memoryking.{name}") is not None
        ],
        "profile field": sorted(profiles.FIELDS),
    }


def surfaces(*, hidden: bool = False) -> dict[str, Any]:
    from memoryking import __version__

    tools = {}
    for profile, name in (("lean", "stdio.tools.lean.json"), ("full", "stdio.tools.json")):
        catalog = json.loads((ROOT / "contracts" / name).read_text(encoding="utf-8"))
        tools[profile] = {tool["name"]: bare(tool["inputSchema"]) for tool in catalog["tools"]}
    with session() as opened:
        results = opened.run()
    trees = programs(hidden=hidden)
    return {
        "release": __version__,
        "programs": trees
        if hidden
        else {name: without_experimental(tree) for name, tree in trees.items()},
        "tools": tools,
        "contracts": {
            name: bare(
                json.loads((ROOT / f"contracts/{name}-v1.schema.json").read_text(encoding="utf-8"))
            )
            for name in CONTRACTS
        },
        "results": results,
        "names": names(),
        "python": python_names(),
    }


def compare(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """What `old` offered that `new` does not, one line each."""
    problems = []
    for name, tree in old["programs"].items():
        problems += command_problems(tree, new["programs"][name], name)
    requests = [
        (f"{profile} tool {name}", schema, new["tools"][profile].get(name))
        for profile, tools in old["tools"].items()
        for name, schema in tools.items()
    ]
    requests += [
        (f"{name}-v1", schema, new["contracts"].get(name))
        for name, schema in old["contracts"].items()
    ]
    for at, was, now in requests:
        if now is None:
            problems.append(f"{at}: removed")
        else:
            problems += Requests(was, now).problems(was, now, at)
    for name, fields in old["results"].items():
        if name not in new["results"]:
            problems.append(f"{name}: no longer checked")
        else:
            problems += shape_problems(fields, new["results"][name], name)
    for what, listed in old["names"].items():
        gone = sorted(set(listed) - set(new["names"][what]))
        problems += [f"{what} {name} removed" for name in gone]
    return problems + python_problems(old["python"], new["python"])


def load() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(BASELINE.read_text(encoding="utf-8"))
    return loaded


def render(value: Any, indent: str = "") -> str:
    """JSON with each part that fits on one line, so a changed surface is a small diff."""
    line = json.dumps(value, sort_keys=True)
    if not value or not isinstance(value, dict | list) or len(line) + len(indent) <= 100:
        return line
    deeper = indent + " "
    if isinstance(value, list):
        inner = [deeper + render(item, deeper) for item in value]
        return "[\n" + ",\n".join(inner) + f"\n{indent}]"
    inner = [
        f"{deeper}{json.dumps(key)}: {render(item, deeper)}" for key, item in sorted(value.items())
    ]
    return "{\n" + ",\n".join(inner) + f"\n{indent}}}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    chosen = parser.add_mutually_exclusive_group(required=True)
    chosen.add_argument("--check", action="store_true", help="Compare; write nothing")
    chosen.add_argument("--update", action="store_true", help="Record today's surfaces")
    parser.add_argument(
        "--allow-incompatible", action="store_true", help="With --update: record a break as well"
    )
    args = parser.parse_args()
    first = args.update and not BASELINE.exists()
    problems = [] if first else compare(load(), surfaces(hidden=True))
    for line in problems:
        print(line)
    if args.check or (problems and not args.allow_incompatible):
        print(f"{len(problems)} incompatible change(s)")
        return 1 if problems else 0
    text = render(surfaces()) + "\n"
    BASELINE.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {BASELINE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
