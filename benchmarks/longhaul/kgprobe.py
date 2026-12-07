"""Offline measure of what the Knowledge Graph Memory server's search returns (T10-4).

No agent and no model. For each task of a seeded group, a few queries an agent would send to its
`search_nodes` tool (a literal substring match: the task's subject as written in the prompt, each
longer word of it, and "settled", the word every confirmed decision of the generator carries), sent
to the server itself on the seeded store, as it answers an agent: the characters of the text it
returns, and whether a sentence that states the needed value (`hookprobe.needle_sentences`) is in
it. Each query is sent twice: as an agent first calls it (no options), and with the product's own
`limit` of five entities.

It measures what a search returns, not what an agent does with it: a host may refuse a result as
too large (in stage T9 the largest result the host took was 47,491 characters and the smallest it
refused 58,506), and an agent may search other words.
"""

from __future__ import annotations

import re
import statistics
from pathlib import Path

from longhaul import families as fam
from longhaul import gen, grading, hookprobe

#: A result at or under this many characters is taken whole by the host (stage T9: the largest
#: result taken was 47,491 characters, the smallest refused 58,506).
HOST_TAKES = 40_000
LIMITED = 5  # the product's `limit` in the second form of each query


def queries_for(task: gen.Task) -> list[str]:
    """The fixed queries of a task, blind to the history: the subject phrase the prompt names, each
    word of it longer than three letters, and "settled"."""
    subject = fam.F[task.family].subject
    words = [w for w in re.findall(r"[a-z]+", subject) if len(w) > 3]
    return list(dict.fromkeys([subject, *words, "settled"]))


def probe_group(group: gen.Group, seeded: Path) -> list[dict]:
    """One row per task and query on the seeded store at `seeded` (read only: search writes
    nothing). The server is started and stopped here."""
    from longhaul.systems import mcp_memory

    system = mcp_memory.make()
    system.prepare(Path(seeded))
    sessions = {s.id: s for s in group.sessions}
    rows = []
    try:
        client = system._client()
        for task in group.tasks:
            needles = hookprobe.needle_sentences(task, sessions)
            for query in queries_for(task):
                row: dict = {"task": task.id, "query": query, "needles": len(needles)}
                for key, arguments in (
                    ("all", {"query": query}),
                    ("limit", {"query": query, "limit": LIMITED}),
                ):
                    text, _, error = client.call("search_nodes", arguments)
                    shown = hookprobe.carried(grading._unescape(text), needles)
                    row[key] = {
                        "chars": len(text),
                        "error": error,
                        "entities": text.count('"entityType"'),
                        "carried": [bool(x) for x in shown],
                    }
                rows.append(row)
    finally:
        system.close()
    return rows


def summarize(rows: list[dict]) -> dict:
    """Per form of query: result sizes (median, 90th percentile, largest), the share of results the
    host takes whole, and, per task, whether the needed facts were in a result of some query and in
    a result the host takes whole."""
    out: dict = {"queries": len(rows)}
    for key in ("all", "limit"):
        sizes = sorted(r[key]["chars"] for r in rows)
        tasks: dict[str, dict] = {}
        for r in rows:
            n = r["needles"]
            t = tasks.setdefault(
                r["task"], {"needles": n, "any": [False] * n, "taken": [False] * n}
            )
            hit = r[key]["carried"]
            t["any"] = [a or b for a, b in zip(t["any"], hit, strict=True)]
            if r[key]["chars"] <= HOST_TAKES:
                t["taken"] = [a or b for a, b in zip(t["taken"], hit, strict=True)]
        out[key] = {
            "median_chars": statistics.median(sizes) if sizes else None,
            "p90_chars": sizes[min(len(sizes) - 1, int(0.9 * (len(sizes) - 1) + 0.5))]
            if sizes
            else None,
            "max_chars": sizes[-1] if sizes else None,
            "taken_share": round(sum(1 for x in sizes if x <= HOST_TAKES) / len(sizes), 3)
            if sizes
            else None,
            "empty_share": round(sum(1 for r in rows if r[key]["entities"] == 0) / len(rows), 3)
            if rows
            else None,
            "needles": sum(t["needles"] for t in tasks.values()),
            "needles_in_some_result": sum(sum(t["any"]) for t in tasks.values()),
            "needles_in_a_result_taken": sum(sum(t["taken"]) for t in tasks.values()),
        }
    return out
