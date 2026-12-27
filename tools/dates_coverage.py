"""The section of dates and counts on the development questions: when it appears, whether it
costs evidence, and whether it is right. No model is called.

For each question of the development draws (LongMemEval `_s`, seeds 1 to 5 only) that has a
store under `--stores`, this asks for the same text briefing as `tools/context_coverage.py`
(it calls that tool's `ask`, so the coverage figures and latencies are its own) and adds, from
the briefing text:

* which section the wording rule asks for (`dates`, `counts` or none) and whether one appeared;
* a check of the section against the briefing it sits in: every line's date is the observed
  date of the items it names (the Sources footer), the weekday is that date's, the lines are in
  date order, the days from the line above and to the briefing's date are exact, and a counted
  session is listed once; and against the haystack: the date is the date of the session the
  named item's text belongs to, and the listed sessions are distinct sessions.

The briefing is asked for with its section (`dates_and_counts: "on"`; a briefing is without it by
default).

Nothing of the data is written to the output: question ids, types, counts and figures only.

    python tools/dates_coverage.py --seed 1 --seed 2 --stores /tmp/mk104/turn --output out.json
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context_coverage as cc  # noqa: E402
from context_coverage import hooks, lme  # noqa: E402

try:  # a tree from before the section has none: its rows carry no rule
    from memoryking.domain import briefing_dates as bd
except ImportError:  # pragma: no cover
    bd = None

SOURCE = re.compile(
    r"^- \[g(\d+)\] (obs_\S+), source (.+?)(?:, observed (\d{4}-\d{2}-\d{2}) \d\d:\d\d UTC)?$"
)
# Where a Sources line gives no date, the item it belongs to does, after its text.
ITEM_DAY = re.compile(r"_\((?:[^()]*; )?observed (\d{4}-\d{2}-\d{2})[;)]")
DATE_ROW = re.compile(
    r"^- (\w{3}) (\d{4}-\d{2}-\d{2}) · ((?:g\d+(?:, g\d+)*)(?:, \.\.\.)?) · "
    r"(start|\+(\d+) d prev) · (\d+) d (to|after) ref$"
)
COUNT_ROW = re.compile(r"^- (\w{3}) (\d{4}-\d{2}-\d{2}) · g(\d+)$")
REF = re.compile(r"the briefing's date, (\w{3}) (\d{4}-\d{2}-\d{2})")
ITEM = re.compile(r"^(\d+)\. \*\*\[g\1\]\*\* (.*)$")


def parse_day(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def section_of(text: str) -> tuple[str | None, list[str]]:
    lines = text.splitlines()
    for kind, heading in (
        ("dates", "## Dates and gaps (from the items above)"),
        ("counts", "## Sessions that mention it (from the items above)"),
    ):
        if heading in lines:
            start = lines.index(heading)
            end = next(
                (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines)
            )
            return kind, lines[start:end]
    return None, []


def session_index(item: dict) -> dict[str, list[tuple[int, str]]]:
    """norm(first 50 characters of a turn as the arm stores it) -> (session place, session day)."""
    found: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for place, (date_text, turns) in enumerate(
        zip(item["haystack_dates"], item["haystack_sessions"], strict=True)
    ):
        day = lme.stamp(date_text)[:10]
        for turn in turns:
            if turn["content"].strip():
                found[lme.norm(f"{turn['role']}: {turn['content']}")[:50]].append((place, day))
    return found


def check(item: dict, text: str, kind: str, lines: list[str]) -> dict:
    """Mechanical checks of one section against its briefing and the haystack (see the module)."""
    days, number = {}, None
    for line in text.splitlines():  # a text of several lines ends with its date
        match = ITEM.match(line)
        number = int(match.group(1)) if match else None if line.startswith("## ") else number
        day = ITEM_DAY.search(line)
        if number is not None and day:
            days[number] = day.group(1)
    sources = {}
    for line in text.splitlines():
        match = SOURCE.match(line)
        if match:
            number = int(match.group(1))
            sources[number] = (match.group(3), match.group(4) or days.get(number))
    texts = {}
    for line in text.splitlines():
        match = ITEM.match(line)
        if match:
            texts[int(match.group(1))] = lme.norm(match.group(2))[:50]
    index = session_index(item)
    problems: list[str] = []
    rows = 0
    mapped = unmapped = 0
    places: list[int] = []

    def mapped_day(number: int, expected: str) -> tuple[int | None, str | None]:
        """The session an item's opening belongs to; where the same words open turns of several
        sessions, the one on the expected day if there is one (the text alone cannot say)."""
        hits = index.get(texts.get(number, ""), [])
        best = next((h for h in hits if h[1] == expected), hits[0] if hits else None)
        return (best[0], best[1]) if best else (None, None)

    if kind == "dates":
        ref_match = REF.search("\n".join(lines))
        ref = parse_day(ref_match.group(2)) if ref_match else None
        if ref is None:
            problems.append("no reference date")
        previous: date | None = None
        seen_items: set[int] = set()
        for line in lines:
            if not line.startswith("- "):
                continue
            match = DATE_ROW.match(line)
            if not match:
                problems.append("row form")
                continue
            rows += 1
            day = parse_day(match.group(2))
            if day.strftime("%a") != match.group(1):
                problems.append("weekday")
            numbers = [int(n) for n in re.findall(r"g(\d+)", match.group(3))]
            for number in numbers:
                if number in seen_items:
                    problems.append("item repeated")
                seen_items.add(number)
                if sources.get(number, (None, None))[1] != match.group(2):
                    problems.append("date not the item's")
                place, true_day = mapped_day(number, match.group(2))
                if place is None:
                    unmapped += 1
                else:
                    mapped += 1
                    if true_day != match.group(2):
                        problems.append("date not the session's")
            if previous is None:
                if match.group(4) != "start":
                    problems.append("first row")
            else:
                if day < previous:
                    problems.append("order")
                if match.group(5) is None or int(match.group(5)) != (day - previous).days:
                    problems.append("days from previous")
            if ref is not None:
                gap = (ref - day).days
                shown = int(match.group(6)) * (1 if match.group(7) == "to" else -1)
                if shown != gap:
                    problems.append("days to reference")
            previous = day
    else:
        pairs: set[tuple[str, str]] = set()
        for line in lines:
            if not line.startswith("- "):
                continue
            match = COUNT_ROW.match(line)
            if not match:
                problems.append("row form")
                continue
            rows += 1
            number = int(match.group(3))
            source, observed = sources.get(number, (None, None))
            if observed != match.group(2):
                problems.append("date not the item's")
            source = bd.origin(str(source)) if bd else source
            if (source, observed) in pairs:
                problems.append("session listed twice")
            pairs.add((str(source), str(observed)))
            place, true_day = mapped_day(number, match.group(2))
            if place is None:
                unmapped += 1
            else:
                mapped += 1
                places.append(place)
                if true_day != match.group(2):
                    problems.append("date not the session's")
        if len(set(places)) != len(places):
            problems.append("two rows of one session")
        total = re.search(r"Sessions that mention it: (\d+)", "\n".join(lines))
        if not total or int(total.group(1)) < rows:
            problems.append("count line")
    return {
        "rows": rows,
        "problems": sorted(Counter(problems).items()),
        "items_mapped": mapped,
        "items_unmapped": unmapped,
        "chars": len("\n".join(lines)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=lme.DEFAULT_DATA)
    parser.add_argument("--seed", type=int, action="append")
    parser.add_argument("--stores", type=Path, required=True)
    parser.add_argument("--budget-chars", type=int, default=12000)
    parser.add_argument("--unit", choices=sorted(cc.UNITS), default="turn")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--limit", type=int, help="only the first N questions of each draw")
    parser.add_argument(
        "--build", action="store_true", help="seed a store that is not built yet (about 30 s each)"
    )
    parser.add_argument(
        "--default-briefing",
        action="store_true",
        help="ask for the briefing as a caller gets it by default, without the section (the "
        "coverage figures of the product as it is; every row then has no section)",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--daemon-src",
        type=Path,
        help="the `src` directory the daemon of each store runs the code of (the benchmark arm "
        "strips PYTHONPATH, so a tree other than the installed one is named here)",
    )
    parser.add_argument(
        "--contexts",
        type=Path,
        help="a directory outside the repository to keep each briefing text in (the reader "
        "comparison, tools/dates_reader_comparison.py, reads them)",
    )
    args = parser.parse_args()
    cc.REPEATS = max(1, args.repeats)
    # the section is off by default; this asks for it, unless the default briefing is wanted
    cc.arm.MemoryKing.dates_and_counts = not args.default_briefing
    if args.daemon_src:
        plain = cc.arm.MemoryKing._env

        def env(self):  # type: ignore[no-untyped-def]
            return {**plain(self), "PYTHONPATH": str(args.daemon_src.resolve())}

        cc.arm.MemoryKing._env = env
    seeds = args.seed or [1]
    if any(s not in cc.DEVELOPMENT_SEEDS for s in seeds):
        parser.error(f"only development seeds {cc.DEVELOPMENT_SEEDS} are allowed")
    data, digest = lme.load(args.data)
    rows: dict[str, dict] = {}
    original = hooks.recall
    first: dict[str, str] = {}

    def recall(*a, **k):
        packet = original(*a, **k)
        first.setdefault("text", str(packet.get("text", "")))
        return packet

    hooks.recall = recall
    started = time.perf_counter()
    try:
        for seed in seeds:
            for number, item in enumerate(lme.select(data, cc.SIZE, seed)[: args.limit], 1):
                if item["question_id"] in rows:
                    continue
                seeded = (cc.stores_path(args.stores, item) / "seeded").exists()
                if not (seeded or args.build):
                    continue
                first.clear()
                row = cc.ask(item, args.stores, args.budget_chars, False, args.unit)
                text = first.get("text", "")[: args.budget_chars]
                if args.contexts:
                    args.contexts.mkdir(parents=True, exist_ok=True)
                    (args.contexts / f"{item['question_id']}.txt").write_text(text)
                kind, lines = section_of(text)
                row["wording"] = bd.rule(item["question"]) if bd else None
                row["section"] = kind
                if kind:
                    row["check"] = check(item, text, kind, lines)
                rows[item["question_id"]] = row
                print(seed, number, row["type"], row["wording"], kind, file=sys.stderr, flush=True)
    finally:
        hooks.recall = original
    result = {
        "note": cc.NOTE,
        "data_sha256": digest,
        "seeds": seeds,
        "unit": args.unit,
        "budget_chars": args.budget_chars,
        "distinct_questions": len(rows),
        "pooled_distinct": cc.report(list(rows.values()), args.budget_chars),
        "recall_ms_median": statistics.median(
            r["recall_ms"] for r in rows.values() if r["recall_ms"] is not None
        ),
        "seconds": round(time.perf_counter() - started, 1),
        "rows": sorted(rows.values(), key=lambda r: r["id"]),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2)[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
