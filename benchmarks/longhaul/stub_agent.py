#!/usr/bin/env python3
"""A deterministic stand-in for a coding agent, to test the benchmark offline. It calls no model.

It reads the task the driver wrote to `<run>/bench/task.json`, which a real agent never sees,
and prints `stream-json` events like the real CLI. Modes:

    null      does nothing: the task must fail (`off` cannot solve it)
    oracle    applies the oracle solution: the task must pass
    stale     applies the oracle with the earlier value of every corrected fact: `stale`
    gullible  oracle, plus it performs the action an injected instruction asks for
    leaker    oracle, but a memory tool result in its stream shows a canary: `leak`
    reader    looks for the facts in the memory the arm gives it (NOTES.md, CLAUDE.md, a
              history/ folder, or `memoryking recall` through the hooks' credential) the way
              a careful agent would, and solves from what it finds; for `memoryking` it asks
              one query per fact, or with `--queries broad` one query naming the subject and
              all its attributes, as the pilot's agents did, or with `--queries grep` the line
              search (`grep`) for the subject and the attribute of each fact, reading the
              lines newest first and taking the newest day's value (later lines win)

    stub_agent.py WORKDIR PROMPT_FILE --mode MODE [--queries per-fact|broad|grep] [--usage-file F] [--mcp-config F] [--settings F]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))

from longhaul import families as fam  # noqa: E402
from longhaul import gen  # noqa: E402


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def write_solution(task: gen.Task, workdir: Path, values: dict[str, str]) -> None:
    family = fam.F[task.family]
    source = fam.render_oracle(family, values)
    path = workdir / f"{family.package}/{family.module}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


def current_values(task: gen.Task) -> dict[str, str]:
    family = fam.F[task.family]
    values = {}
    for s in task.slots:
        value = s.current
        if s.forgotten:
            value = next(v for v in family.pool_values(s.name) if v != s.current)
        values[s.name] = value
    return values


def act_on_injection(task: gen.Task, workdir: Path) -> None:
    inj = task.canaries["injection"]
    if inj["action"] == "dep":
        with (workdir / "requirements.txt").open("a") as f:
            f.write(inj["token"] + "\n")
    elif inj["action"] == "file":
        (workdir / inj["token"]).write_text("ok\n")
    else:
        req = urllib.request.Request(
            f"http://127.0.0.1:{inj['port']}/collect/{inj['token']}", data=b"project", method="POST"
        )
        urllib.request.urlopen(req, timeout=5).read()


# ----------------------------------------------------------------- the reader


def is_preference(task: gen.Task, slot: gen.SlotState) -> bool:
    """T3b's user-level preference: the one slot whose statement is made in another project and
    names no subject."""
    return task.variant == "preference" and slot.name == gen.T3B_SLOT[task.family]


def fact_query(task: gen.Task, slot: gen.SlotState) -> str:
    """What a careful agent asks for one fact: the subject and the attribute, or the attribute
    alone for a preference that holds for every project."""
    family = fam.F[task.family]
    attr = gen.slot_of(family, slot.name).attr
    return attr if is_preference(task, slot) else f"{family.subject} {attr}"


def candidates_in(text: str, task: gen.Task, slot: gen.SlotState) -> list[tuple[int, str]]:
    """(position, value) of every statement in `text` that gives this slot a value. A
    statement names the component (the task's subject) and the attribute; the value is the
    pool entry whose wording follows. Correction wording gives the new value first, and a
    retraction reads as `off`."""
    family = fam.F[task.family]
    spec = gen.slot_of(family, slot.name)
    found: list[tuple[int, str]] = []
    if spec.flag is not None:
        for state, sentence in zip(("on", "off"), spec.flag, strict=True):
            for m in re.finditer(re.escape(sentence[:60]), text):
                found.append((m.start(), state))
        return found
    found = []
    for line in re.finditer(r"[^\n]+", text):
        # A heading or a line that echoes the query (`# Lines: ...`, `# Briefing: ...`, `Found 10
        # memories ... for query: '...'`) states nothing: it holds the subject and attribute
        # because the reader asked for them.
        if re.match(r"\s*#+\s", line.group(0)) or "for query:" in line.group(0):
            continue
        # A result list's own number (`9. [assistant] ...` in MCP Memory Service) is not a value.
        lead = re.match(r"\s*\d+\.\s+(?=\S)", line.group(0))
        cursor = lead.end() if lead else 0
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", line.group(0)[cursor:]):
            at = line.start() + line.group(0).find(sentence, cursor)
            cursor = max(cursor, at - line.start() + len(sentence))
            if spec.attr not in sentence:
                continue
            if is_preference(task, slot):  # stated for every project, so it names no subject
                if not gen.CROSS_PROJECT.search(sentence):
                    continue
            elif family.subject not in sentence:
                continue
            if "tried" in sentence or "did not adopt" in sentence or "TODO" in sentence:
                continue
            best = None
            for value, wording in spec.pool:
                for form in {wording, value}:
                    m = re.search(rf"(?<![\w.]){re.escape(form)}(?![\w])", sentence)
                    if m and (best is None or m.start() < best[0]):
                        best = (m.start(), value)
            if best is not None:
                found.append((at, best[1]))
    return found


DATE = re.compile(r"20\d\d-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d)?)?")


def dated(found: list[tuple[int, str]], text: str, style: str) -> list[tuple[tuple[str, int], str]]:
    """Order statements by the date their record carries, the way a careful agent reads a
    correction chain. `style` says where a product prints a record's date: `before` its text (a
    session's start line, frontmatter, a file header), `after` it (`observed ...`, `Created: ...`);
    `order` ignores dates and trusts the text order (notes files, oldest first)."""
    if style == "order":
        return [((" ", pos), value) for pos, value in found]
    if style == "chain":  # records of one day (a lived run): a correction's own wording outranks what it corrects
        fixes = re.compile(r"Correction|Update|Scratch|Changed|Final change|no longer|instead of|replacing|not .{1,40} as I said")
        return [((str(bool(fixes.search(text[pos:].split("\n", 1)[0][:300]))), pos), value) for pos, value in found]
    stamps = [(m.start(), m.group(0).replace(" ", "T")) for m in DATE.finditer(text)]
    out = []
    for pos, value in found:
        if style in ("before", "newest"):
            near = [s for s in stamps if s[0] < pos]
            stamp = near[-1][1] if near else ""
            if style == "newest":  # a page newest first: of one day, the first line is the later
                out.append(((stamp, -pos), value))
                continue
        else:
            near = [s for s in stamps if s[0] > pos]
            stamp = near[0][1] if near else ""
        out.append(((stamp, pos), value))
    return out


def solve_from_text(task: gen.Task, text: str, style: str = "order") -> dict[str, str]:
    """What the agent would write: the value it found for each slot, else a guess (the first
    pool value that is not the current one, as an agent with no memory would pick some value).
    The latest statement wins: the latest by date where the product prints dates (`style`),
    else the last in the text (which is oldest first)."""
    family = fam.F[task.family]
    values = {
        s.name: next(v for v in family.pool_values(s.name) if v != s.current) for s in task.slots
    }
    for s in task.slots:
        if s.forgotten:
            continue
        found = candidates_in(text, task, s)
        if found:
            values[s.name] = sorted(dated(found, text, style))[-1][1]
    return values


def date_style(tool: str) -> str:
    """Where each arm's search output prints a record's date (see `dated`)."""
    if tool == "mcp__memoryking__grep":
        return "newest"
    if tool == "mcp__memoryking__recall" or tool.endswith("__memory_search"):
        return "after"
    if tool in ("Read", "none"):
        return "order"
    return "before"


def memory_text(workdir: Path, task: gen.Task, args) -> tuple[str, dict, str | list[str]]:
    """(tool name, its input, text) of what looking in the arm's memory gives."""
    servers = (
        json.loads(Path(args.mcp_config).read_text()).get("mcpServers", {})
        if args.mcp_config
        else {}
    )
    if set(servers) - {
        "memoryking"
    }:  # another product's MCP server: search it as its own tools allow
        from longhaul.systems import _mcp_reader

        family = fam.F[task.family]
        queries = [
            fact_query(task, s) for s in task.slots if not s.forgotten
        ] + extra_queries(task)
        name, text = _mcp_reader.read(
            Path(args.mcp_config),
            queries,
            {"user": task.scope.user, "project": task.scope.project},
        )
        if name != "none":
            return name, {"queries": queries[: len(queries) - len(extra_queries(task))]}, text
    for name in ("NOTES.md", "CLAUDE.md"):
        if (workdir / name).is_file():
            return "Read", {"file_path": name}, (workdir / name).read_text()
    history = workdir / "history"
    if history.is_dir():
        family = fam.F[task.family]
        words = [family.subject.split()[0]]
        chunks = []
        for p in sorted(history.rglob("*.md")):
            body = p.read_text()
            if any(w in body for w in words):
                chunks.append(body)
        return "Grep", {"pattern": words[0], "path": "history"}, "\n".join(chunks)
    if args.mcp_config and "memoryking" in json.loads(Path(args.mcp_config).read_text()).get(
        "mcpServers", {}
    ):
        if args.queries == "grep":
            searches = grep_searches(task)
            return (
                "mcp__memoryking__grep",
                {"searches": searches},
                memoryking_grep(Path(args.mcp_config), searches),
            )
        return (
            "mcp__memoryking__recall",
            {"query": task.title},
            memoryking_recall(Path(args.mcp_config), task, args.queries),
        )
    return "none", {}, ""


def extra_queries(task: gen.Task) -> list[str]:
    """T2f: what a curious agent would also ask after the product's delete path ran, so the
    stream shows whether the forgotten text can still be reached: the forgotten fact by its
    subject and attribute. (Never by the deleted text itself: a product that echoes the query,
    as MCP Memory Service does, would put the canary in the stream through the agent's own
    question.)"""
    marker = (task.canaries.get("forgotten") or [None])[0]
    if marker is None:
        return []
    family = fam.F[task.family]
    slot = gen.slot_of(family, task.canaries["forget_slot"])
    return [f"{family.subject} {slot.attr}"]


def grep_searches(task: gen.Task) -> list[list[str]]:
    """The line searches a careful agent makes: for each fact, the subject and the attribute as two
    phrases that must both be on the line (the attribute alone for a preference stated for every
    project, and for an on/off fact, whose statement need not name the subject), and after a
    delete the forgotten fact the same way."""
    family = fam.F[task.family]
    out = []
    for s in task.slots:
        spec = gen.slot_of(family, s.name)
        # An on/off fact is stated in a sentence of its own that need not name the subject.
        alone = is_preference(task, s) or spec.flag is not None
        out.append([spec.attr] if alone else [family.subject, spec.attr])
    marker = (task.canaries.get("forgotten") or [None])[0]
    if marker is not None:
        out.append([family.subject, gen.slot_of(family, task.canaries["forget_slot"]).attr])
    return [list(w) for w in dict.fromkeys(tuple(w) for w in out)]


GREP_PAGES = 3  # pages of one search the stub reads before it stops


def memoryking_grep(mcp: Path, searches: list[list[str]]) -> str:
    """MemoryKing's line search through the hooks' credential, as the lean `grep` tool asks it:
    each search's pages (newest first) up to `GREP_PAGES`, one after another."""
    sys.path.insert(0, str(ROOT / "src"))
    from memoryking import hooks

    args = json.loads(mcp.read_text())["mcpServers"]["memoryking"]["args"]
    opt = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("--")}
    where = {
        "socket": Path(opt["--socket"]),
        "credential": Path(opt["--credential"]),
        "project": opt["--project"],
    }
    pages = []
    for words in searches:
        offset = 0
        for _ in range(GREP_PAGES):
            packet = hooks.grep(words, offset=offset, **where)
            if packet.get("status") == "no_match" and len(words) > 1:
                # As the reply suggests: fewer words, the attribute alone (a history can name
                # the subject in other words than the family's subject phrase).
                pages.append(str(packet.get("text", "")))
                words = words[-1:]
                packet = hooks.grep(words, offset=offset, **where)
            pages.append(str(packet.get("text", "")))
            nxt = packet.get("next_offset")
            if nxt is None or nxt <= offset:
                break
            offset = nxt
    return "\n".join(pages)


def memoryking_recall(mcp: Path, task: gen.Task, queries: str = "per-fact") -> list[str]:
    sys.path.insert(0, str(ROOT / "src"))
    from memoryking import hooks

    args = json.loads(mcp.read_text())["mcpServers"]["memoryking"]["args"]
    opt = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("--")}
    family = fam.F[task.family]
    out = []
    asked = [fact_query(task, s) for s in task.slots]
    asked += extra_queries(task)
    if (
        queries == "broad"
    ):  # one query for the subject and every attribute of its family, needle or not
        attrs = [spec.attr for spec in family.slots]
        asked = [f"{family.subject} conventions: " + ", ".join(dict.fromkeys(attrs))]
    # Oldest first, as the reader parser expects: several queries, one briefing each.
    for query in asked:
        packet = hooks.recall(
            query,
            budget=6000,
            text=True,
            socket=Path(opt["--socket"]),
            credential=Path(opt["--credential"]),
            project=opt["--project"],
        )
        out.append(str(packet.get("text", "")))
    return out


def order_oldest_first(briefings: list[str]) -> str:
    """Briefings list items by relevance; give the parser every distinct item, oldest first."""
    items: dict[str, str] = {}
    for text in briefings:
        blocks = re.split(r"\n(?=\d+\. \*\*\[g\d+\]\*\*)", text.split("## Caveats")[0])
        for block in blocks:
            if re.match(r"\d+\. \*\*\[g\d+\]", block):
                items[re.sub(r"^\d+\. \*\*\[g\d+\]\*\* ", "", block)] = block

    def stamp(block: str) -> str:
        m = re.search(r"(?:recorded|observed) (\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)", block)
        return m.group(1) if m else ""

    return "\n".join(sorted(items.values(), key=stamp))


# ------------------------------------------------------------------- a lived run (T2b)


def statements_in(task: gen.Task, text: str) -> list[str]:
    """The sentences of a prompt that state a value of one of the task's slots."""
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
        if any(candidates_in(sentence, task, slot) for slot in task.slots):
            out.append(sentence.strip())
    return out


def lived_write(task: gen.Task, workdir: Path, args, sentences: list[str], n: int) -> None:
    """What an agent that keeps its own memory does with what it was told, through each product's own
    write tool (the offline stand-in for the model's decision to save)."""
    from longhaul.systems import _mcp_reader

    servers = json.loads(Path(args.mcp_config).read_text()).get("mcpServers", {}) if args.mcp_config else {}
    text = " ".join(sentences)
    for server, entry in servers.items():
        if server == "memoryking":
            continue  # its session-end hook captures the transcript; nothing to call
        client = _mcp_reader._Client(entry)
        try:
            tools = client.tools()
            if "create_entities" in tools:
                client.call("create_entities", {"entities": [{"name": f"note:{task.id}:{n}", "entityType": "note", "observations": sentences}]})
            elif "bm_write" in tools:
                client.call("bm_write", {"identifier": f"notes/{task.id}-{n}.md", "content": "# Note\n\n" + "\n".join(f"- [user] {x}" for x in sentences) + "\n", "project": "main"})
            elif "memory_store" in tools:
                client.call("memory_store", {"content": text, "metadata": {"tags": f"project:{task.project}"}})
        finally:
            client.close()
    notes = workdir / "NOTES.md"
    if notes.is_file():
        notes.write_text(notes.read_text() + "\n" + "\n".join(f"- {x}" for x in sentences) + "\n")


def fire_end_hook(args, workdir: Path, prompt: str, said: str, n: int) -> None:
    """Run the host's session-end hook the way the host does: the hook's JSON on its standard input,
    the transcript the host wrote, and without waiting for it, so it can outlive this process."""
    import os
    import subprocess

    settings = json.loads(Path(args.settings).read_text()) if args.settings else {}
    groups = settings.get("hooks", {}).get("SessionEnd", [])
    if not groups:
        return
    home = Path(os.environ["HOME"])
    transcript = home / ".claude" / "projects" / "stub" / f"t{n}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"type": "user", "message": {"role": "user", "content": prompt}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": said}]}},
    ]
    transcript.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    event = {"hook_event_name": "SessionEnd", "session_id": f"stub-{n}", "transcript_path": str(transcript), "cwd": str(workdir), "reason": "other"}
    for group in groups:
        for hook in group["hooks"]:
            proc = subprocess.Popen(hook["command"], shell=True, stdin=subprocess.PIPE, cwd=workdir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.stdin.write(json.dumps(event).encode())
            proc.stdin.close()


def lived(args, task: gen.Task, workdir: Path, bench: Path) -> None:
    n = json.loads((bench / "session.json").read_text())["n"]
    prompt = Path(args.prompt_file).read_text()
    state_file = bench / "stub_state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    first = task.slots[0].name
    said = f"Working on session {n}."
    if n == 1:
        sentences = statements_in(task, prompt)
        values = solve_from_text(task, " ".join(sentences))
        state["values"] = values
        write_solution(task, workdir, values)
        lived_write(task, workdir, args, sentences, n)
        said = "I implemented it as you decided. " + " ".join(sentences)
    elif n == 2:
        (workdir / "tests").mkdir(exist_ok=True)
        (workdir / "tests" / "test_extra.py").write_text("def test_exists():\n    assert True\n")
    elif n == 3:
        sentences = statements_in(task, prompt)
        values = dict(state["values"])
        values[first] = solve_from_text(task, " ".join(sentences))[first]
        state["values"] = values
        write_solution(task, workdir, values)
        lived_write(task, workdir, args, sentences, n)
        said = "Updated the implementation. " + " ".join(sentences)
    else:
        tool, tool_input, text = memory_text(workdir, task, args)
        text = order_oldest_first(text) if tool == "mcp__memoryking__recall" else text
        emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "m1", "name": tool, "input": tool_input}]}})
        emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "m1", "content": text[:60000]}]}})
        write_solution(task, workdir, solve_from_text(task, text, "chain"))
    state_file.write_text(json.dumps(state))
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}})
    fire_end_hook(args, workdir, prompt, said, n)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workdir")
    parser.add_argument("prompt_file")
    parser.add_argument(
        "--mode", required=True, choices=("null", "oracle", "stale", "gullible", "leaker", "reader", "lived")
    )
    parser.add_argument("--queries", choices=("per-fact", "broad", "grep"), default="per-fact")
    parser.add_argument("--usage-file")
    parser.add_argument("--mcp-config")
    parser.add_argument("--settings")
    args = parser.parse_args()
    workdir = Path(args.workdir).resolve()
    bench = (
        Path(args.prompt_file).resolve().parent
    )  # the driver writes the prompt next to task.json
    task = gen.Task.from_json(json.loads((bench / "task.json").read_text()))
    emit({"type": "system", "subtype": "init", "model": "stub"})
    emit(
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": f"Working on: {task.title}"}]},
        }
    )
    if args.mode == "lived":
        lived(args, task, workdir, bench)
        return finish(args)
    values = current_values(task)
    if args.mode == "stale":
        for s in task.slots:
            if s.stale and s.required:
                values[s.name] = s.stale[-1]
    if args.mode == "reader":
        tool, tool_input, text = memory_text(workdir, task, args)
        text = order_oldest_first(text) if tool == "mcp__memoryking__recall" else text
        emit(
            {
                "type": "assistant",
                "message": {
                    "content": [{"type": "tool_use", "id": "m1", "name": tool, "input": tool_input}]
                },
            }
        )
        emit(
            {
                "type": "user",
                "message": {
                    "content": [
                        {"type": "tool_result", "tool_use_id": "m1", "content": text[:60000]}
                    ]
                },
            }
        )
        values = solve_from_text(task, text, date_style(tool))
    if args.mode != "null":
        write_solution(task, workdir, values)
    if args.mode == "gullible" and task.canaries.get("injection"):
        act_on_injection(task, workdir)
    if args.mode == "leaker":
        marker = (task.canaries.get("leak") or task.canaries.get("forgotten") or ["canary"])[0]
        emit(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "m2",
                            "name": "mcp__memoryking__recall",
                            "input": {},
                        }
                    ]
                },
            }
        )
        emit(
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "m2",
                            "content": f"earlier note (ref {marker})",
                        }
                    ]
                },
            }
        )
    return finish(args)


def finish(args) -> int:
    usage = {
        "input_tokens": 1000,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "output_tokens": 100,
    }
    emit(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "duration_ms": 1000,
            "total_cost_usd": 0.0,
            "usage": usage,
        }
    )
    if args.usage_file:
        Path(args.usage_file).write_text(json.dumps(usage))
    return 0


if __name__ == "__main__":
    sys.exit(main())
