"""Briefing time with and without the section of dates and counts, on the same stores.

For each question of a development draw whose briefing carries the section, the same seeded
store is asked for its text briefing by a daemon that runs the code from before the section and
by one that runs the code with it, alternately and in several rounds, so that a change in what
else the host is doing falls on both. Each lap is the median of `--calls` calls after one that
is not counted. No model is called. Output: per question and pooled medians, the share of
rounds each side was faster, and the load average before and after.

    python tools/dates_timing.py --before-src /tmp/base/src --after-src src \
        --stores /tmp/mk104/turn --sections /tmp/mk104/after.json --seed 1 --limit 12
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context_coverage as cc  # noqa: E402
from context_coverage import lme  # noqa: E402


def lap(item: dict, stores: Path, src: Path, calls: int, dates: bool) -> float:
    plain = cc.arm.MemoryKing._env

    def env(self):  # type: ignore[no-untyped-def]
        return {**plain(self), "PYTHONPATH": str(src.resolve())}

    cc.arm.MemoryKing._env = env
    system = cc.arm.create_semantic()
    system.ingest = cc.UNITS["turn"]
    system.dates_and_counts = dates  # only code with the section can be asked for it
    root = cc.stores_path(stores, item)
    system.prepare(root)
    try:
        system.before_retrieval(lme.SCOPE)
        return cc.timed(
            lambda: system.context_for(item["question"], lme.SCOPE, 12000), repeats=calls
        )
    finally:
        system.close()
        cc.arm.MemoryKing._env = plain


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=lme.DEFAULT_DATA)
    parser.add_argument("--before-src", type=Path, required=True)
    parser.add_argument("--after-src", type=Path, required=True)
    parser.add_argument("--stores", type=Path, required=True)
    parser.add_argument("--sections", type=Path, required=True, help="the output of dates_coverage")
    parser.add_argument("--seed", type=int, action="append")
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    seeds = args.seed or [1]
    if any(s not in cc.DEVELOPMENT_SEEDS for s in seeds):
        parser.error(f"only development seeds {cc.DEVELOPMENT_SEEDS} are allowed")
    data, _ = lme.load(args.data)
    with_section = {r["id"] for r in json.loads(args.sections.read_text())["rows"] if r["section"]}
    chosen = [
        item
        for seed in seeds
        for item in lme.select(data, cc.SIZE, seed)
        if item["question_id"] in with_section
    ][: args.limit]
    load = [os.getloadavg()]
    rows = []
    for item in chosen:
        laps: dict[str, list[float]] = {"before": [], "after": []}
        for _ in range(args.rounds):
            for side, src in (("before", args.before_src), ("after", args.after_src)):
                laps[side].append(lap(item, args.stores, src, args.calls, side == "after"))
        rows.append({"id": item["question_id"], "type": item["question_type"], **laps})
        print(item["question_type"], rows[-1]["before"], rows[-1]["after"], file=sys.stderr)
    load.append(os.getloadavg())
    medians = {
        s: statistics.median(statistics.median(r[s]) for r in rows) for s in ("before", "after")
    }
    faster = sum(1 for r in rows for b, a in zip(r["before"], r["after"], strict=True) if a <= b)
    result = {
        "questions": len(rows),
        "rounds": args.rounds,
        "calls_per_lap": args.calls,
        "median_ms": medians,
        "ratio": medians["after"] / medians["before"],
        "rounds_after_not_slower": f"{faster} of {len(rows) * args.rounds}",
        "load_average_before_and_after": load,
        "cpus": os.cpu_count(),
        "finished": time.strftime("%Y-%m-%d %H:%M"),
        "rows": rows,
    }
    args.output.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
