"""Records a session costs when the hooks capture it after each turn, against once at its end.

On the sessions of the development questions of LongMemEval `_s` (seeds 1 to 5, the first
`--limit` questions of each draw, the histories `tools/context_coverage.py` measures), each
session is read as the hooks read a transcript (`benchmarks/longhaul`'s transcript shape, the
product's reader and scrubber) and split by the product's own part rule (`host_hooks._split`):

* `end`: one capture at the session's end, as before the after-turn hook: its parts and one
  record of the user's turns;
* `turn`: a capture after each assistant turn, each storing the parts of what was said since the
  last one, and one record of the user's turns at the end (as the hooks now do);
* `turn, held`: the same, where an after-turn capture holds back its last part while it is shorter
  than a part (the alternative not built: it leaves that text out of the store until more comes).

No store is built and no model is called. The data file is untrusted: read as JSON only.

    python tools/turn_shape.py --limit 20
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks"))

from longhaul import lme  # noqa: E402
from longhaul.systems.memoryking import transcript_lines  # noqa: E402

from memoryking import host_hooks  # noqa: E402

DEVELOPMENT_SEEDS = (1, 2, 3, 4, 5)


def turns_of(session) -> list[str]:  # type: ignore[no-untyped-def]
    pieces, _ = host_hooks._pieces(transcript_lines(session))
    return [
        host_hooks.scrub(p)[0] for p in pieces if not p.startswith(host_hooks.TOOL_ERROR_PREFIX)
    ]


def records(turns: list[str], after_each_turn: bool, held: bool = False) -> int:
    users = 1 if any(t.startswith("User: ") for t in turns) else 0
    if not after_each_turn:
        return len(host_hooks.split_parts(turns)) + users
    stops = [i + 1 for i, t in enumerate(turns) if t.startswith("Assistant: ")]
    if not stops or stops[-1] != len(turns):
        stops.append(len(turns))  # the session end takes what follows the last answer
    count = done = 0
    for number, stop in enumerate(stops):
        parts = host_hooks._split(turns[done:stop], host_hooks.PART_CHARS, host_hooks.PART_MAX)
        last = number == len(stops) - 1
        if held and not last and parts and len(parts[-1][0]) < host_hooks.PART_CHARS:
            parts = parts[:-1]
        if parts:
            count += len(parts)
            done += parts[-1][1]
    return count + users


def describe(values: list[int]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "mean": round(statistics.mean(ordered), 2),
        "median": statistics.median(ordered),
        "p90": ordered[int(0.9 * len(ordered))],
        "most": ordered[-1],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=lme.DEFAULT_DATA)
    parser.add_argument("--limit", type=int, default=20, help="questions of each draw")
    args = parser.parse_args()
    data, _ = lme.load(args.data)
    items: dict[str, dict[str, object]] = {}
    for seed in DEVELOPMENT_SEEDS:
        for item in lme.select(data, 60, seed)[: args.limit]:
            items[item["question_id"]] = item
    sessions = [s for item in items.values() for s in lme.sessions_of(item)]
    shapes: dict[str, list[int]] = {"end": [], "turn": [], "turn, held": []}
    for session in sessions:
        turns = turns_of(session)
        shapes["end"].append(records(turns, False))
        shapes["turn"].append(records(turns, True))
        shapes["turn, held"].append(records(turns, True, held=True))
    report = {
        "questions": len(items),
        "sessions": len(sessions),
        "records_per_session": {name: describe(values) for name, values in shapes.items()},
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
