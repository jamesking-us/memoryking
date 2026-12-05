"""Does the section of dates and counts help a reader answer? (roadmap P10-4)

Declared protocol (the owner decides on the calls; nothing here spends any unless given a
reader command, a judge command, a ledger and a number of calls):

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
  count is printed by the dry mode; `--repeats R` multiplies it by R, a real run takes one
  repeat). A run refuses to start when the plan exceeds `--calls`, every call is announced in
  `--ledger` first (as `t5-run` does) and no call is made once the ledger holds `--calls`
  announcements, answered or not, of this and of every earlier invocation.
* Isolation: the reader and the judge run as `t5-run` runs them, in an empty neutral directory
  that is also their fresh HOME, with the scrubbed environment of `longhaul_benchmark.agent_env`.
* Resume and loss: a question that is finished has a file of its own in `--results-dir` and is
  not asked again; the reader's answer and the judge's reply are saved the moment they arrive.
  A call announced in the ledger with no saved answer (the command failed, timed out, or the
  process died) is lost: it is recorded as lost, counts against the ceiling, and is never asked
  again, and the judge is not asked about an answer that was lost. A judge reply that is
  neither yes nor no counts as wrong and is listed as unparsed.
* Report: per question type, the number of questions the judge marks correct with and without
  the section, the questions that changed in each direction (by id only), an exact two-sided
  sign test on those (a question with a lost call is left out of the pairs), the lost and
  unparsed calls.
* Dry mode (`--dry`, the default): a fake reader and judge, which make no call of any kind;
  it checks the contexts, builds both prompts and prints the plan.

    python tools/dates_reader_comparison.py --contexts /tmp/mk104/contexts --seed 1 --seed 2 --dry
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "benchmarks"))
sys.path.insert(0, str(HERE.parent / "src"))

import dates_coverage as dc  # noqa: E402
import longhaul_benchmark as lb  # noqa: E402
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


def arms_of(item: dict, text: str) -> dict[str, str]:
    """The two contexts of a question. They differ only by the section: with the section taken
    out of the `with` arm what is left is exactly the `without` arm."""
    arms = {"with": dated_at(text, question_day(item)), "without": without(text)}
    assert arms["with"] != arms["without"], item["question_id"]
    assert without(arms["with"]) == arms["without"], item["question_id"]
    return arms


def summarise(rows: list[dict]) -> dict:
    """Per type and overall: correct with and without the section, the questions that changed in
    each direction, the exact two-sided sign test on them, and the lost and unparsed calls. A
    reply that is not yes or no counts as wrong; a question with a lost call is out of the pairs."""
    kept = [r for r in rows if not any(r.get("lost", {}).values())]
    out: dict = {"questions": len(rows), "paired": len(kept), "by_type": {}}
    helped: list[tuple[str, str]] = []
    harmed: list[tuple[str, str]] = []
    for row in kept:
        right = {arm: row["verdicts"][arm][0] is True for arm in ("with", "without")}
        if right["with"] and not right["without"]:
            helped.append((row["id"], row["type"]))
        if right["without"] and not right["with"]:
            harmed.append((row["id"], row["type"]))
    for kind in sorted({r["type"] for r in rows}):
        group = [r for r in kept if r["type"] == kind]
        out["by_type"][kind] = {
            "questions": len([r for r in rows if r["type"] == kind]),
            "paired": len(group),
            "correct_with": sum(r["verdicts"]["with"][0] is True for r in group),
            "correct_without": sum(r["verdicts"]["without"][0] is True for r in group),
            "helped": sum(t == kind for _, t in helped),
            "harmed": sum(t == kind for _, t in harmed),
        }
    out["correct_with"] = sum(v["correct_with"] for v in out["by_type"].values())
    out["correct_without"] = sum(v["correct_without"] for v in out["by_type"].values())
    out["helped"] = sorted(helped)
    out["harmed"] = sorted(harmed)
    out["sign_test_p"] = lb.exact_sign_test(len(helped), len(harmed))
    out["lost"] = sorted(
        (r["id"], arm, stage) for r in rows for arm, stage in r.get("lost", {}).items() if stage
    )
    out["unparsed"] = sorted(
        (r["id"], arm)
        for r in rows
        for arm in r["verdicts"]
        if r["verdicts"][arm][0] is None and not r.get("lost", {}).get(arm)
    )
    return out


def spent_calls(ledger: Path | None) -> set[tuple[str, str, str]]:
    """(question id, arm, event) of every call the ledger announced."""
    found: set[tuple[str, str, str]] = set()
    if ledger and ledger.exists():
        for line in ledger.read_text().splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("ev") in ("reader_start", "judge_start"):
                found.add((event["qid"], event["arm"], event["ev"]))
    return found


def ask_once(
    ledger: Path,
    cap: int,
    neutral: Path,
    env: dict,
    spent: set,
    place: Path,
    ev: str,
    qid: str,
    arm: str,
    command: str,
    prompt: str,
) -> str | None:
    """One announced call: the saved answer if there is one; None (lost) if the ledger holds an
    announcement with no answer or this call fails; otherwise the answer, saved on arrival."""
    if place.exists():
        return json.loads(place.read_text())["text"]
    if (qid, arm, ev) in spent:
        return None
    lb.announce_call(str(ledger), cap, ev=ev, arm=arm, qid=qid)
    spent.add((qid, arm, ev))
    try:
        text = lme.ask(command, prompt, cwd=neutral, env=env)
    except Exception as error:  # noqa: BLE001 - a failed call is lost, never asked again
        lb.ledger_note(
            str(ledger),
            ev=ev.replace("_start", "_failed"),
            arm=arm,
            qid=qid,
            why=type(error).__name__,
        )
        return None
    place.write_text(json.dumps({"text": text}))
    lb.ledger_note(str(ledger), ev=ev.replace("_start", "_end"), arm=arm, qid=qid)
    return text


def measure(chosen: list[tuple[dict, str]], args, live: bool) -> list[dict]:
    """Both arms of every question in order; in dry mode nothing is asked."""
    rows = []
    neutral = Path(tempfile.mkdtemp(prefix="mk-dates-", dir="/tmp")) if live else None
    env = lb.agent_env(neutral, {}) if neutral else {}
    spent = spent_calls(args.ledger)
    if live:
        args.results_dir.mkdir(parents=True, exist_ok=True)
    for item, text in chosen:
        arms = arms_of(item, text)
        qid = item["question_id"]
        key = hashlib.sha1(qid.encode()).hexdigest()[:16]
        row = {"id": qid, "type": item["question_type"], "verdicts": {}, "lost": {}}
        done = args.results_dir / f"{key}.json" if live else None
        if done and done.exists():
            rows.append(json.loads(done.read_text()))
            continue
        for _repeat in range(args.repeats):
            for arm, context in arms.items():
                prompt = lme.reader_prompt(item, context)  # also built in dry mode
                if not live:
                    row["verdicts"].setdefault(arm, []).append(None)
                    continue
                stem = args.results_dir / f"{key}.{arm}"
                answer = ask_once(
                    args.ledger,
                    args.calls,
                    neutral,
                    env,
                    spent,
                    Path(f"{stem}.reader.json"),
                    "reader_start",
                    qid,
                    arm,
                    args.reader_command,
                    prompt,
                )
                verdict = None
                if answer is None:
                    row["lost"][arm] = "reader"
                else:
                    reply = ask_once(
                        args.ledger,
                        args.calls,
                        neutral,
                        env,
                        spent,
                        Path(f"{stem}.judge.json"),
                        "judge_start",
                        qid,
                        arm,
                        args.judge_command,
                        lme.judge_prompt(item, answer),
                    )
                    if reply is None:
                        row["lost"][arm] = "judge"
                    else:
                        verdict = lme.parse_verdict(reply)
                row["verdicts"].setdefault(arm, []).append(verdict)
        if done:
            done.write_text(json.dumps(row))
        rows.append(row)
    if neutral:
        shutil.rmtree(neutral, ignore_errors=True)
    return rows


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
    parser.add_argument(
        "--results-dir", type=Path, help="one file a finished question, answers and replies saved"
    )
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    seeds = args.seed or [1]
    if any(s not in DEVELOPMENT_SEEDS for s in seeds):
        parser.error(f"only development seeds {DEVELOPMENT_SEEDS} are allowed")
    live = bool(args.reader_command or args.judge_command or args.calls)
    if live and not (args.reader_command and args.judge_command and args.calls and args.ledger):
        parser.error("a real run needs --reader-command, --judge-command, --calls and --ledger")
    if live and not args.results_dir:
        parser.error("a real run needs --results-dir")
    if live and args.repeats != 1:
        parser.error("a real run takes one repeat")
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
    rows = measure(chosen, args, live)
    summary["rows"] = rows
    if live:
        summary["analysis"] = summarise(rows)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
