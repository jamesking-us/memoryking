"""Offline diagnostic: does `recall` return a fact when it is asked for directly, and what does
the page cost?

No agent and no model. For each task of a seeded group (tracks T1 and T2) it opens a copy of the
seeded store in this process and asks for every fact the task needs, one `recall` a fact, with the
plainest query there is: the subject and the property ("orders export column delimiter"), as the
generator names them. No value, sentence or answer is ever in a query. Each question is asked once
at each budget. It also runs the prompt hook's own code on each task prompt.

For a question it reports whether the sentence stands whole in the page (matched as `hookprobe`
matches it), the place of the item that holds it, the page's characters and its tokens (counted
exactly with cl100k_base where the pinned tokenizer is installed), and, when it is missing, why:

  pool     no record that holds the sentence is among the scored candidates,
  folded   one is, but another record that lacks the sentence was listed in its place,
  cut      one is, but it stands below the last record shown,
  quote    the record is shown, and the part quoted does not hold the sentence.

`rank` is the record's place in the final order, after the steps that spread repeats. For T2 a
fact counts as found when its current value's sentence is shown, and `earlier_first` says that a
sentence with an earlier value stands above it, or stands there alone.

It reads the retrieval's internals (it wraps the steps that fold and order the records), so it is a diagnostic of
this code. It says nothing about real-task quality.

    python benchmarks/longhaul/factprobe.py --track T1 --size 2000 --seed 94 \\
        --long-sessions 70 --generator 3 --seeded DIR [--json FILE]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "benchmarks") not in sys.path:
    sys.path.insert(0, str(ROOT / "benchmarks"))

from longhaul import families as fam  # noqa: E402
from longhaul import gen, hookprobe, preflight  # noqa: E402
from longhaul.poolprobe import observation_texts  # noqa: E402
from longhaul.systems import load as load_system  # noqa: E402
from memoryking import hooks, host_hooks  # noqa: E402
from memoryking.adapters import retrieval  # noqa: E402
from memoryking.adapters.local_ipc import Server  # noqa: E402
from memoryking.adapters.local_store import LocalStore  # noqa: E402
from memoryking.adapters.token_count import counter  # noqa: E402
from memoryking.domain.local import LocalError  # noqa: E402

BUDGETS = (6000, 3000)
ITEM = re.compile(r"(?m)^\d+\. \*\*\[g\d+\]\*\*")


def exact(text: str) -> int | None:
    try:
        return counter("cl100k_base")[0](text)
    except LocalError:
        return None


class Order:
    """Holds the candidates of the last briefing served and the final order of its records."""

    def __init__(self) -> None:
        self.candidates: set[str] = set()
        self.references: list[str] = []
        self._later = retrieval.Retrieval._later_first
        self._present = retrieval.Retrieval._present

    def install(self) -> None:
        order, later, present = self, self._later, self._present

        def presented(retriever, who, ranked, *args, **named):  # type: ignore[no-untyped-def]
            order.candidates = {e[1] for e in ranked}
            return present(retriever, who, ranked, *args, **named)

        def wrapped(*args, **named):  # type: ignore[no-untyped-def]
            entries = later(*args, **named)
            order.references = [e[1] for e in entries]
            return entries

        retrieval.Retrieval._later_first = staticmethod(wrapped)  # type: ignore[method-assign]
        retrieval.Retrieval._present = presented  # type: ignore[method-assign]

    def remove(self) -> None:
        retrieval.Retrieval._later_first = staticmethod(self._later)  # type: ignore[method-assign]
        retrieval.Retrieval._present = self._present  # type: ignore[method-assign]


def place(text: str, sentences: list[str]) -> int | None:
    """The number of the first item of a page that holds one of the sentences whole."""
    starts = [m.start() for m in ITEM.finditer(text)]
    end = text.find("\n## Sources")
    for n, (a, b) in enumerate(
        zip(starts, [*starts[1:], end if end > 0 else len(text)], strict=True)
    ):
        body = hookprobe.flat(text[a:b])
        if any(hookprobe.flat(s) in body for s in sentences):
            return n + 1
    return None


def needed(track: str, tasks: list[gen.Task], group: gen.Group, seed: int) -> list[dict]:
    """Per task and required slot: the query, and the sentences with the current and an earlier
    value."""
    sessions = {s.id: s for s in group.sessions}
    facts = preflight.facts_for(track, tasks, seed) if track == "T2" else {}
    out = []
    for task in tasks:
        family = fam.F[task.family]
        if track == "T2":
            by_slot: dict[str, dict[str, list[str]]] = {}
            for fact in facts[task.id]:
                by_slot.setdefault(fact.slot, {}).setdefault(fact.role, []).append(fact.text)
            wanted = [(k, v.get("current", []), v.get("earlier", [])) for k, v in by_slot.items()]
        else:
            wanted = [
                (n["slot"], n["sentences"], []) for n in hookprobe.needle_sentences(task, sessions)
            ]
        for slot, current, earlier in wanted:
            query = f"{family.subject} {gen.slot_of(family, slot).attr}"
            out.append(
                {"task": task, "slot": slot, "query": query, "current": current, "earlier": earlier}
            )
    return out


def probe_group(
    track: str, group: gen.Group, seed: int, seeded: Path, work: Path, *, text: bool = False
) -> dict[str, list[dict]]:
    root = work / f"fact-{track}-{seed}-g{group.index}"
    if root.exists():
        shutil.rmtree(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(seeded, root, symlinks=True)
    system = load_system("memoryking")
    system.prepare(root)
    store = LocalStore(system.data, system.control)
    server = Server(store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    order = Order()
    order.install()
    rows: list[dict] = []
    prompts: list[dict] = []
    try:
        asked = needed(track, group.tasks, group, seed)
        texts: dict[str, dict[str, str]] = {}
        for ask in asked:
            task = ask["task"]
            where = {
                "socket": system.socket,
                "credential": system._credential(task.scope),
                "project": task.scope.project,
            }
            if task.scope.project not in texts:
                raw = observation_texts(store, task.scope.project)
                texts[task.scope.project] = {k: hookprobe.flat(v) for k, v in raw.items()}
            flat = [hookprobe.flat(s) for s in ask["current"]]
            holding = {
                ref
                for ref, body in texts[task.scope.project].items()
                if any(s in body for s in flat)
            }
            for budget in BUDGETS:
                began = time.perf_counter()
                packet = hooks.recall(ask["query"], budget=budget, text=True, **where)
                ms = round((time.perf_counter() - began) * 1000)
                page = str(packet.get("text", ""))
                shown = {s["id"] for s in packet.get("sources", [])}
                found = place(page, ask["current"])
                stale = place(page, ask["earlier"]) if ask["earlier"] else None
                ranks = [n for n, r in enumerate(order.references, 1) if r in holding]
                why = None
                if found is None:
                    folded = "folded" if holding & order.candidates else "pool"
                    why = "quote" if holding & shown else "cut" if ranks else folded
                rows.append(
                    {
                        "task": task.id,
                        "slot": ask["slot"],
                        "query": ask["query"],
                        "budget": budget,
                        "found": found is not None,
                        "item": found,
                        "why_missing": why,
                        "rank": ranks[0] if ranks else None,
                        "holding": len(holding),
                        "items": len(ITEM.findall(page)),
                        "records": len(shown),
                        "earlier_first": stale is not None and (found is None or stale < found),
                        "chars": len(page),
                        "tokens": exact(page),
                        "ms": ms,
                        **({"text": page} if text else {}),
                    }
                )
        for task in group.tasks:
            mine = [a for a in asked if a["task"] is task]
            where = {
                "socket": system.socket,
                "credential": system._credential(task.scope),
                "project": task.scope.project,
            }
            prompt = hookprobe.SCOPE_LINE + "\n\n" + task.prompt
            began = time.perf_counter()
            # No deadline: what is measured is the text, and a busy machine must not cut it.
            page = host_hooks.prompt({"prompt": prompt, "host": "claude"}, deadline=60, **where)
            prompts.append(
                {
                    "task": task.id,
                    "facts": len(mine),
                    "carried": [
                        any(hookprobe.flat(s) in hookprobe.flat(page) for s in a["current"])
                        for a in mine
                    ],
                    "slots": [a["slot"] for a in mine],
                    "chars": len(page),
                    "tokens": exact(page),
                    "ms": round((time.perf_counter() - began) * 1000),
                    **({"text": page} if text else {}),
                }
            )
    finally:
        order.remove()
        server.shutdown()
        server.server_close()
        store.close()
        system.close()
        shutil.rmtree(root, ignore_errors=True)
    return {"recall": rows, "hook": prompts}


def mean(values: list) -> int | None:
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known)) if known else None


def summarize(found: dict[str, list[dict]]) -> dict:
    out: dict = {}
    for budget in BUDGETS:
        mine = [r for r in found["recall"] if r["budget"] == budget]
        missed = [r["why_missing"] for r in mine if not r["found"]]
        times = sorted(r["ms"] for r in mine)
        out[f"recall {budget}"] = {
            "found": sum(r["found"] for r in mine),
            "of": len(mine),
            "missing": {k: missed.count(k) for k in ("pool", "folded", "cut", "quote")},
            "earlier_first": sum(r["earlier_first"] for r in mine),
            "items": mean([r["items"] for r in mine]),
            "chars": mean([r["chars"] for r in mine]),
            "tokens": mean([r["tokens"] for r in mine]),
            "median_ms": times[len(times) // 2] if times else None,
        }
    out["hook"] = {
        "found": sum(sum(r["carried"]) for r in found["hook"]),
        "of": sum(r["facts"] for r in found["hook"]),
        "chars": mean([r["chars"] for r in found["hook"]]),
        "tokens": mean([r["tokens"] for r in found["hook"]]),
        "median_ms": sorted(r["ms"] for r in found["hook"])[len(found["hook"]) // 2],
    }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--track", choices=("T1", "T2"), default="T1")
    parser.add_argument("--size", type=int, default=200)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--long-sessions", type=int, default=0)
    parser.add_argument("--generator", type=int, default=1)
    parser.add_argument("--seeded", required=True, help="the directory `seed` wrote for the arm")
    parser.add_argument("--work", default="/tmp/mk-lh/factprobe")
    parser.add_argument("--json", help="write every row to this file")
    parser.add_argument("--text", action="store_true", help="with --json: keep the pages")
    args = parser.parse_args(argv)
    suite = gen.build(args.track, args.size, args.seed, args.long_sessions, args.generator)
    found: dict[str, list[dict]] = {"recall": [], "hook": []}
    for group in suite.groups:
        seeded = Path(args.seeded) / "memoryking" / f"{args.track}-{args.size}-g{group.index}"
        got = probe_group(args.track, group, args.seed, seeded, Path(args.work), text=args.text)
        for key in found:
            found[key] += got[key]
    summary = summarize(found)
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, **found}, indent=1))
    for r in found["recall"]:
        if not r["found"] or r["earlier_first"]:
            what = r["why_missing"] or "earlier value first"
            print(f"{r['budget']}  {what:<20} rank {r['rank']}  {r['task']}: {r['query']}")
    for name, cell in summary.items():
        print(name, json.dumps(cell))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
