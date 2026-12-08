"""Offline measure of MemoryKing's line search (`grep`) against a literal grep of the `log`
arm's files, on a seeded long history (roadmap item P11-6).

No agent and no model. A scripted reader asks with the task's own words only, by a rule fixed
before any result was looked at (`searches`), and the needles are counted as `hookprobe` counts
them: a needle is carried when its sentence is in the text the reader was shown.

  (a) `grep`: each search through MemoryKing's line search, its first page at the default
      budget, newest first; the carry is the union over the searches.
  (b) `grep_all`: the same searches, every page read (what the search can reach at all).
  (c) `file_grep`: the same searches as a fixed-string, case-insensitive grep over the `log`
      arm's files of the task's project (`--content conversation`: what MemoryKing's session-end
      hook is given to keep), lines of the newest file first, taken while they fit the same
      budget (8,000 tokens at the briefing's three characters a token, counted on the
      `path:line` output).
  (d) `file_grep_all`: every matching line of the files.

It says what reached the reader, not whether an agent would ask so or use it.
"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from longhaul import gen, hookprobe

SOURCES = ("grep", "grep_all", "file_grep", "file_grep_all")
BUDGET = 8000  # MemoryKing's default for the line search (`hooks.GREP_BUDGET`)
CHARS_PER_TOKEN = 3  # the briefing's own estimate (`chars-estimate-v1`)
PAGES = 200  # the reader's own limit when it reads every page
ARTICLES = ("the", "a", "an")


def searches(prompt: str) -> list[str]:
    """The reader's searches, from the task prompt alone (fixed before any result was seen).

    1. The thing the prompt says to follow ("settled for <phrase>."), a leading article
       dropped: a phrase of one or two words is one search; a longer one is one search per two
       consecutive words ("gateway retry policy" gives "gateway retry" and "retry policy").
    2. Each function name the prompt gives, as `careful_query` reads them (a backticked call
       `name(`, or a backticked name with an underscore), alone and as written.

    Each search is one phrase that must be on the line; repeated searches are asked once."""
    out: list[str] = []
    phrase = re.search(r"settled for ([^.]+)\.", prompt)
    if phrase:
        words = phrase.group(1).split()
        if words and words[0].lower() in ARTICLES:
            words = words[1:]
        if len(words) <= 2:
            out.append(" ".join(words))
        else:
            out.extend(f"{a} {b}" for a, b in zip(words, words[1:], strict=False))
    out.extend(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)\(", prompt))
    out.extend(n for n in re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", prompt) if "_" in n)
    return [s for s in dict.fromkeys(out) if s.strip()]


def log_files(sessions: list[gen.Session], project: str) -> list[tuple[str, str]]:
    """The `log` arm's files of `project`, newest first: (name, text), named and written as
    `systems/log.py` writes them. `sessions` are as seeded (`conversation_only` for
    `--content conversation`)."""
    from longhaul.systems._files import render_transcript

    out = []
    for s in (s for s in sessions if s.scope.project == project):
        stamp = re.sub(r"[^0-9]", "", s.started)[:12]
        safe = re.sub(r"[^A-Za-z0-9_-]", "-", s.id)
        out.append((f"history/{stamp}-{safe}.md", render_transcript(s)))
    out.sort(key=lambda f: f[0], reverse=True)
    return out


def file_grep(files: list[tuple[str, str]], search: str, budget: int | None) -> str:
    """`grep -iF search` over the files, newest file first, as `path:line` lines; with a budget,
    the lines that fit it in that order."""
    needle = search.casefold()
    out: list[str] = []
    used = 0
    limit = None if budget is None else budget * CHARS_PER_TOKEN
    for name, text in files:
        for line in text.split("\n"):
            if needle in line.casefold():
                shown = f"{name}:{line}"
                if limit is not None and used + len(shown) + 1 > limit:
                    return "\n".join(out)
                out.append(shown)
                used += len(shown) + 1
    return "\n".join(out)


def search_pages(where: dict, search: str, every: bool) -> tuple[str, int, float, dict]:
    """MemoryKing's line search for `search`: the first page, or every page; the text, the pages
    read, the seconds of the first page, and the first page's counts."""
    from memoryking import hooks as mk_hooks

    texts: list[str] = []
    offset = 0
    first_seconds = 0.0
    counts: dict = {}
    for page in range(PAGES):
        began = time.perf_counter()
        packet = mk_hooks.grep([search], offset=offset, **where)
        if page == 0:
            first_seconds = time.perf_counter() - began
            counts = {
                "status": packet.get("status"),
                "matched": packet.get("matched"),
                "shown": packet.get("shown"),
            }
        texts.append(str(packet.get("text", "")))
        nxt = packet.get("next_offset")
        if not every or nxt is None or nxt <= offset:
            return "\n".join(texts), page + 1, first_seconds, counts
        offset = nxt
    return "\n".join(texts), PAGES, first_seconds, counts


def probe_group(
    suite: gen.Suite, group: gen.Group, seeded: Path, work: Path, sessions: list[gen.Session]
) -> list[dict]:
    """One row per task of the group, on a copy of the seeded store; `sessions` are the group's
    generated sessions (the `log` arm's files are written from them)."""
    from longhaul.systems import load as load_system

    root = work / f"g-{suite.seed}-{suite.size}-{group.index}"
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(seeded, root, symlinks=True)
    system = load_system("memoryking")
    system.prepare(root)
    by_id = {s.id: s for s in group.sessions}
    rows = []
    try:
        for task in group.tasks:
            workdir = root / "ws" / task.scope.project
            workdir.mkdir(parents=True, exist_ok=True)
            system.host(workdir, task.scope)
            where = {
                "socket": system.socket,
                "credential": system._credential(task.scope),
                "project": task.scope.project,
            }
            needles = hookprobe.needle_sentences(task, by_id)
            files = log_files(sessions, task.scope.project)
            texts = {k: [] for k in SOURCES}
            per_search = []
            for search in searches(task.prompt):
                first, _, seconds, counts = search_pages(where, search, every=False)
                every, pages, _, _ = search_pages(where, search, every=True)
                texts["grep"].append(first)
                texts["grep_all"].append(every)
                every_line = file_grep(files, search, None)
                texts["file_grep"].append(file_grep(files, search, BUDGET))
                texts["file_grep_all"].append(every_line)
                per_search.append(
                    {
                        "search": search,
                        "seconds": round(seconds, 3),
                        "pages": pages,
                        **counts,
                        "file_lines": len(every_line.split("\n")) if every_line else 0,
                    }
                )
            got = {k: hookprobe.carried("\n".join(v), needles) for k, v in texts.items()}
            rows.append(
                {
                    "task": task.id,
                    "needles": len(needles),
                    "carried": got,
                    "chars": {k: len("\n".join(v)) for k, v in texts.items()},
                    "searches": per_search,
                }
            )
    finally:
        system.close()
        shutil.rmtree(root, ignore_errors=True)
    return rows


def summarize(rows: list[dict]) -> dict:
    total = sum(r["needles"] for r in rows)
    out: dict = {"tasks": len(rows), "needles": total}
    for key in SOURCES:
        out[key] = {
            "needles": sum(sum(r["carried"][key]) for r in rows),
            "tasks_complete": sum(1 for r in rows if all(r["carried"][key])),
            "chars": round(sum(r["chars"][key] for r in rows) / max(1, len(rows))),
        }
    seconds = [s["seconds"] for r in rows for s in r["searches"]]
    out["seconds"] = {
        "mean": round(sum(seconds) / max(1, len(seconds)), 3),
        "max": max(seconds, default=0),
        "searches": len(seconds),
    }
    return out


def render(summary: dict) -> str:
    lines = [
        f"{summary['tasks']} tasks, {summary['needles']} needles",
        "source           needles  tasks all  chars(mean)",
    ]
    for key in SOURCES:
        s = summary[key]
        lines.append(
            f"{key:<16} {s['needles']:>3}/{summary['needles']:<4} {s['tasks_complete']:>4}/"
            f"{summary['tasks']:<5} {s['chars']:>8}"
        )
    t = summary["seconds"]
    lines.append(f"grep first page: {t['searches']} searches, mean {t['mean']} s, max {t['max']} s")
    return "\n".join(lines)
