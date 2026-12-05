"""Prepared, not run: does the section of dates and counts help a reader answer? (roadmap P10-4)

Declared protocol (the owner decides on the calls; nothing here spends any unless given a
reader command, a judge command and a number of calls):

* Questions: the development draws only (seeds 1 to 5, as `tools/dates_coverage.py` reads them),
  and of those only the questions whose briefing carries the section: for any other question the
  two arms below would be the same text.
* Contexts: `tools/dates_coverage.py --contexts DIR` keeps each question's briefing as delivered.
  Arm `with` is that text. Arm `without` is the same text with the section's block removed, so
  the items, their order and their quotes are identical and only the section differs (the
  budget the section took is not given back: this measures the section, not the budget).
* The briefing's own date: a briefing is dated at the moment it is asked, which in the benchmark
  is the day of the run and not the question's date. The `with` arm therefore has the
  section's "days to ref" lines recomputed to the question's date (`question_date`), which is
  what a briefing asked on that day would say; the days between records are unchanged.
* Reader and judge: the benchmark's own (`lme.reader_prompt`, `lme.judge_prompt`, the commands
  given as for `tools/longhaul_benchmark.py t5-run`), the same for both arms, one reader call and
  one judge call per arm and question.
* Calls: 4 per question (2 reader, 2 judge), so 4 x N for N questions with a section (the
  count is printed by the dry mode; `--repeats R` multiplies it by R). A run refuses to start when
  the plan exceeds `--calls`, and every call is announced in `--ledger` first, as `t5-run` does.
* Report: per question type, the number of questions the judge marks correct with and without
  the section, the questions that changed in each direction, and a sign test on those; the
  questions changed by the section are reported by id only.
* Dry mode (`--dry`, the default): a fake reader and judge, which make no call of any kind;
  it checks the contexts, builds both prompts and prints the plan.

    python tools/dates_reader_comparison.py --contexts /tmp/mk104/contexts --seed 1 --seed 2 --dry
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "benchmarks"))
sys.path.insert(0, str(HERE.parent / "src"))

import dates_coverage as dc  # noqa: E402
from longhaul import lme  # noqa: E402

DEVELOPMENT_SEEDS = (1, 2, 3, 4, 5)


def without(text: str) -> str:
    """The briefing with the section's block (heading to the next heading, and the blank line
    before it) removed."""
    kind, lines = dc.section_of(text)
    if not kind:
        return text
    rows = text.splitlines()
    start = rows.index(lines[0])
    end = start + len(lines)
    if start and rows[start - 1] == "":
        start -= 1
    return "\n".join(rows[:start] + rows[end:]) + ("\n" if text.endswith("\n") else "")


def dated_at(text: str, day: date) -> str:
    """The `dates` section's reference changed to `day`: the header date and each line's days
    to it. Counts sections have no reference and are returned as they are."""
    out = []
    for line in text.splitlines():
        match = dc.DATE_ROW.match(line)
        if match:
            gap = (day - dc.parse_day(match.group(2))).days
            to = f"{gap} d to ref" if gap >= 0 else f"{-gap} d after ref"
            line = line[: line.rindex(" · ")] + f" · {to}"
        line = dc.REF.sub(lambda m: f"the briefing's date, {day.strftime('%a %Y-%m-%d')}", line)
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def question_day(item: dict) -> date:
    return dc.parse_day(lme.stamp(item["question_date"])[:10])


def plan(contexts: Path, seeds: list[int], data: list[dict]) -> list[tuple[dict, str]]:
    chosen, seen = [], set()
    for seed in seeds:
        for item in lme.select(data, 60, seed):
            path = contexts / f"{item['question_id']}.txt"
            if item["question_id"] in seen or not path.exists():
                continue
            seen.add(item["question_id"])
            text = path.read_text()
            if dc.section_of(text)[0]:
                chosen.append((item, text))
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=lme.DEFAULT_DATA)
    parser.add_argument("--contexts", type=Path, required=True)
    parser.add_argument("--seed", type=int, action="append")
    parser.add_argument("--dry", action="store_true", default=True)
    parser.add_argument("--reader-command")
    parser.add_argument("--judge-command")
    parser.add_argument("--calls", type=int, help="the number of calls the owner has given")
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    seeds = args.seed or [1]
    if any(s not in DEVELOPMENT_SEEDS for s in seeds):
        parser.error(f"only development seeds {DEVELOPMENT_SEEDS} are allowed")
    live = bool(args.reader_command or args.judge_command or args.calls)
    if live and not (args.reader_command and args.judge_command and args.calls and args.ledger):
        parser.error("a real run needs --reader-command, --judge-command, --calls and --ledger")
    data, _ = lme.load(args.data)
    chosen = plan(args.contexts, seeds, data)
    planned = 4 * len(chosen) * args.repeats
    by_type: dict[str, int] = {}
    for item, _ in chosen:
        by_type[item["question_type"]] = by_type.get(item["question_type"], 0) + 1
    summary = {
        "questions_with_section": len(chosen),
        "by_type": by_type,
        "model_calls_planned": planned,
        "mode": "real" if live else "dry (no call of any kind)",
    }
    if live and planned > args.calls:
        parser.error(f"the plan is {planned} calls and --calls is {args.calls}")
    neutral = Path(tempfile.mkdtemp(prefix="mk-dates-", dir="/tmp"))
    rows = []
    for item, text in chosen:
        arms = {"with": dated_at(text, question_day(item)), "without": without(text)}
        assert arms["with"] != arms["without"], item["question_id"]
        row = {"id": item["question_id"], "type": item["question_type"], "verdicts": {}}
        for _repeat in range(args.repeats):
            for arm, context in arms.items():
                prompt = lme.reader_prompt(item, context)
                if not live:
                    row["verdicts"].setdefault(arm, []).append(None)
                    continue
                with args.ledger.open("a") as ledger:
                    ledger.write(
                        json.dumps({"ev": "reader_start", "arm": arm, "qid": row["id"]}) + "\n"
                    )
                answer = lme.ask(args.reader_command, prompt, cwd=neutral)
                with args.ledger.open("a") as ledger:
                    ledger.write(
                        json.dumps({"ev": "judge_start", "arm": arm, "qid": row["id"]}) + "\n"
                    )
                reply = lme.ask(args.judge_command, lme.judge_prompt(item, answer), cwd=neutral)
                row["verdicts"].setdefault(arm, []).append(lme.parse_verdict(reply))
        rows.append(row)
    summary["rows"] = rows
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
