"""The declared comparison of a Codex stage with one primary test (`codexcompare`, stage T15).

Input: the run records and what is kept beside them (`raw/<run>/`: the stream and Codex's session
file). Output: the primary test, the one test that may follow it, the guard, and the figures that
are only described. A pair is a task and a history seed; a family is a task with all its seeds.

* **Tokens** of a session are input (cached input included) and output. A session that was
  stopped before Codex reported them is counted from its session file; without either, its pairs
  are left out and named.
* **The unit of a test is the family**: the mean of ln(tokens of the first arm / tokens of the
  second) over its seeds that have both arms. A family counts once, however many seeds it has
  left. One without a usable pair is left out and named; with fewer than 10, nothing is claimed.
* **Signed-rank test** (Wilcoxon), two-sided and exact: a mean of 0 is dropped, equal sizes share
  their mean rank, and the p value is counted over all sign patterns of the ranks that are left,
  twice the smaller tail and at most 1.
* **Over the single pairs** the same figure is described and is no test: the seeds of a family
  share its task, so that p value is too small too often (`power(..., by_pair=True)`).
* **Fixed order**: the second test is made only when the first passed at 0.05, so the two keep an
  error rate of 0.05 with no correction.
* **The mean ratio** is over the pairs, each counted once. With no pair missing it is the mean of
  the families too; a family with a pair missing weighs less in it, and as much as before in the
  test.
* **The bootstrap** draws whole task families, all their seeds together, because the seeds of one
  family are not independent: 10,000 draws with a fixed random seed, the 2.5 and 97.5 percentiles.
* **Both ways**: everything tested is computed on all final runs and again without the runs named
  as harness faults, and claimed only where both agree.
"""

from __future__ import annotations

import json
import math
import random
import re
import statistics
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path

ALPHA = 0.05
DRAWS = 10_000
BOOTSTRAP_SEED = 15
GUARD = 4  # this many fewer passes than the older version, and no saving is claimed
FEWEST_FAMILIES = 10  # with fewer task families in a test, it supports no claim
MOST_LOST = 4  # an arm with more final runs than this lost or faulty supports no claim
MEMORY = "memoryking"
SAVES = frozenset({"remember", "save_progress", "hand_off"})
NESTED = re.compile(r"\btools(?:\.|\[\s*[\"'])([A-Za-z_]\w*)")
NOT_TOOLS = frozenset({"filter", "find", "forEach", "length", "map", "some", "slice"})
CALL_TYPES = ("function_call", "custom_tool_call", "local_shell_call", "tool_search_call")
OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output", "tool_search_output")


# ----------------------------------------------------------------- the tests


def signed_rank(differences: list[float]) -> dict:
    """Wilcoxon's signed-rank test, two-sided, exact given the ties."""
    kept = sorted((round(abs(d), 12), d > 0) for d in differences if round(d, 12))
    ranks: list[int] = []  # doubled, so that a shared rank is a whole number
    start = 0
    while start < len(kept):
        end = start
        while end < len(kept) and kept[end][0] == kept[start][0]:
            end += 1
        ranks += [start + 1 + end] * (end - start)
        start = end
    plus = sum(r for r, (_, positive) in zip(ranks, kept, strict=True) if positive)
    total = sum(ranks)
    ways = [1] + [0] * total
    for r in ranks:
        for at in range(total, r - 1, -1):
            ways[at] += ways[at - r]
    tail = sum(ways[: min(plus, total - plus) + 1])
    return {
        "pairs": len(kept),
        "equal": len(differences) - len(kept),
        "lower": sum(not positive for _, positive in kept),
        "higher": sum(positive for _, positive in kept),
        "rank_sum_lower": (total - plus) / 2,
        "rank_sum_higher": plus / 2,
        "p": min(1.0, 2 * tail / 2 ** len(kept)),
    }


def bootstrap(clusters: dict[str, list], figure: Callable[[list], float]) -> list[float]:
    """The 95% percentile interval of `figure`, drawing whole clusters."""
    names, draw = sorted(clusters), random.Random(BOOTSTRAP_SEED)
    seen = sorted(
        figure([x for name in draw.choices(names, k=len(names)) for x in clusters[name]])
        for _ in range(DRAWS)
    )
    return [seen[round(0.025 * (DRAWS - 1))], seen[round(0.975 * (DRAWS - 1))]]


def power(
    sd: float,
    ratio: float,
    families: int = 12,
    seeds: int = 4,
    shared: float = 0.0,
    by_pair: bool = False,
    draws: int = DRAWS,
) -> float:
    """How often the primary test passes when the true mean ratio is `ratio`, by simulation: the
    log ratio of a pair is normal with this standard deviation, and `shared` is the part of its
    variance that the seeds of one family have in common (0: all pairs independent). `by_pair`
    ranks the single pairs instead of the families, which is not the declared test."""
    units = families * seeds if by_pair else families
    half = units * (units + 1) // 2
    ways = [1] + [0] * half
    for r in range(1, units + 1):
        for at in range(half, r - 1, -1):
            ways[at] += ways[at - r]
    below, most = 0, -1  # the largest smaller rank sum with p <= ALPHA
    while 2 * (below + ways[most + 1]) <= ALPHA * 2**units:
        most += 1
        below += ways[most]
    draw, passed = random.Random(BOOTSTRAP_SEED), 0
    for _ in range(draws):
        sample = []
        for _ in range(families):
            common = draw.gauss(math.log(ratio), sd * math.sqrt(shared))
            own = [common + draw.gauss(0, sd * math.sqrt(1 - shared)) for _ in range(seeds)]
            sample += own if by_pair else [statistics.fmean(own)]
        order = sorted(sample, key=abs)
        plus = sum(rank for rank, x in enumerate(order, 1) if x > 0)
        passed += min(plus, half - plus) <= most
    return passed / draws


# ------------------------------------------------------------ the run records


def tokens(row: dict) -> int | None:
    """Input (cached included) and output tokens of a run, or None when nothing says them."""
    stream = row.get("stream") or {}
    if stream.get("input_tokens"):
        return stream["input_tokens"] + (stream.get("output_tokens") or 0)
    saved = ((row.get("codex") or {}).get("session_file") or {}).get("usage") or {}
    if saved.get("input_tokens"):
        return saved["input_tokens"] + (saved.get("output_tokens") or 0)
    return None


def final_runs(rows: list[dict], arms: list[str]) -> dict[str, dict[tuple[str, int], dict]]:
    """For each arm, the run that stands for each (task, seed): the last repetition, since a run
    is repeated only when the one before it was lost or a harness fault."""
    found: dict[str, dict] = {arm: {} for arm in arms}
    for row in sorted(rows, key=lambda r: r["rep"]):
        if row["arm"] in found:
            found[row["arm"]][(row["task"], row["history_seed"])] = row
    return found


def _ratios(first: dict, second: dict) -> tuple[dict[tuple, tuple[int, int]], list[str]]:
    pairs, unread = {}, []
    for key in sorted(set(first) & set(second)):
        a, b = tokens(first[key]), tokens(second[key])
        if a and b:
            pairs[key] = (a, b)
        else:
            unread.append(f"{key[0]} seed {key[1]}")
    return pairs, unread


def compare_tokens(first: dict, second: dict, tasks: Iterable[str] = ()) -> dict:
    """`first` against `second`: below 1 means that `first` used fewer tokens. `tasks` are the
    families of the stage, so that one without a usable pair is named."""
    pairs, unread = _ratios(first, second)
    named = {*tasks, *(t for t, _ in first), *(t for t, _ in second)}
    left_out = sorted(named - {t for t, _ in pairs})
    if not pairs:
        return {
            "families": 0,
            "left_out": left_out,
            "pairs": 0,
            "without_tokens": unread,
            "p": None,
        }
    logs = {k: math.log(a / b) for k, (a, b) in pairs.items()}
    by_task: dict[str, list] = {}
    for key, pair in pairs.items():
        by_task.setdefault(key[0], []).append(pair)

    def geometric(sample: list) -> float:
        return math.exp(statistics.fmean(math.log(a / b) for a, b in sample))

    def of_sums(sample: list) -> float:
        return sum(a for a, _ in sample) / sum(b for _, b in sample)

    everything = list(pairs.values())
    families = {t: statistics.fmean(math.log(a / b) for a, b in v) for t, v in by_task.items()}
    seeds: dict[int, list] = {}
    for (_, seed), pair in pairs.items():
        seeds.setdefault(seed, []).append(pair)
    test = signed_rank(list(families.values()))
    test.pop("pairs")
    return {
        "families": len(families),
        "left_out": left_out,
        **test,
        "ratios": {t: math.exp(v) for t, v in sorted(families.items())},
        "pairs": len(pairs),
        "without_tokens": unread,
        "mean_ratio": geometric(everything),
        "mean_ratio_95": bootstrap(by_task, geometric),
        "ratio_of_sums": of_sums(everything),
        "ratio_of_sums_95": bootstrap(by_task, of_sums),
        "sd_log_ratio": statistics.stdev(logs.values()) if len(logs) > 1 else None,
        "by_pair_not_a_test": signed_rank(list(logs.values())),
        "by_seed": {
            str(seed): {
                "pairs": len(sample),
                "lower": sum(a < b for a, b in sample),
                "mean_ratio": geometric(sample),
            }
            for seed, sample in sorted(seeds.items())
        },
    }


def compare_passes(first: dict, second: dict) -> dict:
    keys = set(first) & set(second)
    a = sum(first[k]["passed"] and not second[k]["passed"] for k in keys)
    b = sum(second[k]["passed"] and not first[k]["passed"] for k in keys)
    return {
        "pairs": len(keys),
        "first_passed": sum(bool(first[k]["passed"]) for k in keys),
        "second_passed": sum(bool(second[k]["passed"]) for k in keys),
        "first_only": a,
        "second_only": b,
    }


def tests(runs: dict[str, dict], new: str, old: str, other: str, tasks: Iterable[str] = ()) -> dict:
    """The two declared tests in their order, each with whether it was reached and passed, then
    the passes, which are described, and the guard."""
    tasks = {*tasks, *(task for held in runs.values() for task, _ in held)}
    made: dict[str, dict] = {
        name: {
            "what": f"tokens, {new} against {against}",
            **compare_tokens(runs[new], runs[against], tasks),
        }
        for name, against in (("primary", old), ("second", other))
    }
    reached = True
    for test in made.values():
        test["tested"] = reached
        test["enough_families"] = test["families"] >= FEWEST_FAMILIES
        reached = reached and test["enough_families"] and test["p"] <= ALPHA
        test["passes"] = reached
    passed = compare_passes(runs[new], runs[old])
    made["passes"] = {"what": f"passes, {new} against {old}", **passed}
    fewer = passed["second_passed"] - passed["first_passed"]
    made["guard"] = {"fewer_passes": fewer, "limit": GUARD, "holds": fewer < GUARD}
    return made


def _direction(test: dict) -> int:
    """-1 when the first arm used fewer tokens by the rank sums, 1 when more, 0 for neither."""
    difference = test["rank_sum_higher"] - test["rank_sum_lower"]
    return (difference > 0) - (difference < 0)


def reading(declared: dict, without: dict, lost: dict[str, int], names: tuple) -> list[str]:
    """What the declaration lets the stage say, in its own words."""
    new, old, other = names
    passes = declared["passes"]
    described = (
        f"Passes, described and not tested: {new} {passes['first_passed']} and {old} "
        f"{passes['second_passed']} of {passes['pairs']}; only {new} {passes['first_only']}, only "
        f"{old} {passes['second_only']}."
    )
    over = [f"{arm} ({n})" for arm, n in sorted(lost.items()) if n > MOST_LOST]
    if over:
        return [
            f"No claim: more than {MOST_LOST} runs of an arm are missing or harness faults: "
            + ", ".join(over)
            + ".",
            described,
        ]
    held = declared["guard"]["holds"] and without["guard"]["holds"]
    said = []
    for key, against in (("primary", old), ("second", other)):
        one, two = declared[key], without[key]
        if not (one["enough_families"] and two["enough_families"]):
            fewest = min(one["families"], two["families"])
            said.append(
                f"{one['what']}: no claim, {fewest} task families have a usable pair and "
                f"{FEWEST_FAMILIES} are needed."
            )
            break
        way = _direction(one)
        if not (one["passes"] and two["passes"] and way == _direction(two)):
            said.append(f"{one['what']}: no difference shown. This is not `the same`.")
            break
        if way > 0:
            said.append(f"{new} uses more tokens than {against}.")
        elif held:
            said.append(f"{new} uses fewer tokens than {against}.")
        else:
            said.append(
                f"{new} uses fewer tokens than {against}, and passes at least {GUARD} fewer tasks "
                f"than {old}: no saving is claimed as an improvement."
            )
    if not held and "no saving" not in " ".join(said):
        said.append(f"Guard: {new} passes at least {GUARD} fewer tasks than {old}.")
    return [*said, described]


# ------------------------------------------------- what the session files show


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return _text(value.get("content") if "content" in value else value.get("text"))
    if isinstance(value, list):
        return "\n".join(_text(v) for v in value)
    return ""


def _tools(call: dict) -> list[str]:
    """The tools a call runs: its own name, or for a script the tools it names. A memory tool is
    `memoryking:<tool>`; an empty name stands for looking up tool descriptions."""
    if call["type"] == "tool_search_call":
        return [""]
    name = str(call.get("name") or call["type"])
    if call["type"] == "custom_tool_call" and name == "exec":
        script = str(call.get("input") or "")
        inside = [t for t in NESTED.findall(script) if t not in NOT_TOOLS]
        names = inside or ([""] if "ALL_TOOLS" in script else ["script"])
    else:
        space = str(call.get("namespace") or "")
        names = [f"{space}__{name}" if space and not name.startswith("mcp__") else name]
    out = []
    for full in names:
        server, _, tool = full.removeprefix("mcp__").rpartition("__")
        out.append(f"{MEMORY}:{tool}" if server.strip("_") == MEMORY else full)
    return out


def session_figures(lines: list[str]) -> dict:
    """One session file, response by response: Codex writes a `token_count` with figures after
    each model response, once the outputs of its calls are written."""
    figures: Counter[str] = Counter()
    calls: list[list[str]] = []
    kinds: dict[str, str] = {}
    last_script = "other"
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        body = value.get("payload") if isinstance(value, dict) else None
        if not isinstance(body, dict):
            continue
        sort = body.get("type")
        if value.get("type") == "response_item" and sort in CALL_TYPES:
            tools = _tools(body)
            calls.append(tools)
            own = [t.startswith(MEMORY + ":") for t in tools]
            kind = "memory" if all(own) else "mixed" if any(own) else "other"
            if tools == ["wait"]:  # the rest of a script's output
                kind = last_script
            last_script = kind
            kinds[str(body.get("call_id"))] = kind
        elif value.get("type") == "response_item" and sort in OUTPUT_TYPES:
            size = len(_text(body.get("output")))
            figures["seen_chars"] += size
            figures["seen_chars_" + kinds.get(str(body.get("call_id")), "other")] += size
        elif value.get("type") == "event_msg" and sort == "token_count" and body.get("info"):
            figures["responses"] += 1
            used = [t for tools in calls for t in tools]
            named = [t for t in used if t]
            if named and all(t.removeprefix(MEMORY + ":") in SAVES for t in named):
                figures["saves_only"] += 1
            elif used and not named:
                figures["descriptions_only"] += 1
            calls = []
    keys = ("responses", "saves_only", "descriptions_only", "seen_chars")
    keys += ("seen_chars_memory", "seen_chars_mixed", "seen_chars_other")
    return {k: figures[k] for k in keys}


def returned_chars(stream: str) -> dict:
    """Characters the tools returned, before Codex cut anything, from `codex exec --json`."""
    own = everything = 0
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if not isinstance(item, dict) or event.get("type") != "item.completed":
            continue
        if item.get("type") == "mcp_tool_call":
            error = item.get("error") or {}
            size = len(str(error.get("message") or "") or _text(item.get("result")))
            own += size if item.get("server") == MEMORY else 0
        else:
            size = len(str(item.get("aggregated_output") or ""))
        everything += size
    return {"returned_chars": everything, "returned_chars_memory": own}


def raw_figures(raw: Path) -> dict | None:
    """The figures of one run from what is kept beside its record, or None without them."""
    files = sorted(raw.glob("codex-rollout-*.jsonl"))
    if not files or not (raw / "agent.stdout").is_file():
        return None
    total: Counter[str] = Counter()
    for file in files:
        total.update(session_figures(file.read_text(errors="replace").splitlines()))
    total.update(returned_chars((raw / "agent.stdout").read_text(errors="replace")))
    return dict(total)


def describe(runs: list[dict], results: Path) -> dict:
    """The figures of one arm that no test uses."""
    used = [t for t in map(tokens, runs) if t]
    seconds = [r["agent"]["seconds"] for r in runs]
    seen = [raw_figures(results / "raw" / Path(r["_file"]).stem) for r in runs]
    known = [s for s in seen if s]
    return {
        "runs": len(runs),
        "passed": sum(bool(r["passed"]) for r in runs),
        "tokens_mean": statistics.fmean(used) if used else None,
        "tokens_median": statistics.median(used) if used else None,
        "tokens_smallest_largest": [min(used), max(used)] if used else None,
        "seconds_mean": statistics.fmean(seconds) if seconds else None,
        "seconds_median": statistics.median(seconds) if seconds else None,
        "runs_with_a_session_file": len(known),
        "from_session_files": {k: sum(s[k] for s in known) for k in sorted(known[0])}
        if known
        else {},
        "responses_mean": statistics.fmean(s["responses"] for s in known) if known else None,
    }


def expected_runs(text: str) -> list[tuple[str, str, int]]:
    """(arm, task, seed) of every line of a run list."""
    out = []
    for line in filter(str.strip, text.splitlines()):
        words = line.split()
        given = dict(zip(words[::2], words[1::2], strict=True))
        out.append((given["--arm"], given["--task"], int(given["--seed"])))
    return out


def stage(
    rows: list[dict], results: Path, arms: list[str], faults: set[str], planned: list[tuple]
) -> dict:
    """The whole comparison. `faults` are the files of the runs that are harness faults."""
    final = final_runs(rows, arms)
    clean = {
        arm: {k: r for k, r in runs.items() if r["_file"] not in faults}
        for arm, runs in final.items()
    }
    missing = [
        f"{arm} {task} seed {seed}"
        for arm, task, seed in planned
        if arm in final and (task, seed) not in final[arm]
    ]
    lost = {
        arm: len(final[arm]) - len(clean[arm]) + sum(m.startswith(arm + " ") for m in missing)
        for arm in arms
    }
    out = {
        "arms": {arm: describe(list(runs.values()), results) for arm, runs in final.items()},
        "missing": missing,
        "faults": sorted(faults & {r["_file"] for r in rows}),
        "unknown_faults": sorted(faults - {r["_file"] for r in rows}),
        "lost_or_faulty": lost,
    }
    if len(arms) == 3:
        names = (arms[0], arms[1], arms[2])
        tasks = {task for held in final.values() for task, _ in held} | {p[1] for p in planned}
        out["declared"] = tests(final, *names, tasks)
        out["without_faults"] = tests(clean, *names, tasks)
        out["reading"] = reading(out["declared"], out["without_faults"], lost, names)
    return out


# ------------------------------------------------------------------ as text


def _n(value, digits: int = 0) -> str:
    return "not known" if value is None else f"{value:,.{digits}f}"


def _signs(test: dict) -> str:
    return (
        f"fewer in {test['lower']}, more in {test['higher']}, equal in {test['equal']}; rank sums "
        f"{test['rank_sum_lower']:g} and {test['rank_sum_higher']:g}; p = {test['p']:.4g}"
    )


def _token_lines(test: dict) -> list[str]:
    out = []
    if test["pairs"]:
        low, high = test["mean_ratio_95"]
        low_s, high_s = test["ratio_of_sums_95"]
        out = [
            f"- over {test['families']} task families: {_signs(test)}",
            f"- mean ratio (geometric, over {test['pairs']} pairs) {test['mean_ratio']:.3f}, 95% "
            f"{low:.3f} to {high:.3f}; ratio of the sums {test['ratio_of_sums']:.3f}, 95% "
            f"{low_s:.3f} to {high_s:.3f} (bootstrap over task families); sd of the log ratio "
            f"between pairs {_n(test['sd_log_ratio'], 3)}",
            "- ratio of each family: "
            + ", ".join(f"{t} {v:.2f}" for t, v in test["ratios"].items()),
            "- by seed: "
            + "; ".join(
                f"{s}: {v['mean_ratio']:.3f}, fewer in {v['lower']} of {v['pairs']}"
                for s, v in test["by_seed"].items()
            ),
            f"- over the {test['pairs']} pairs, **not a test**: {_signs(test['by_pair_not_a_test'])}. "
            "The seeds of a family share its task, so this p is too small too often",
        ]
    else:
        out.append("- no pair with tokens")
    if test["left_out"]:
        out.append("- families left out, no usable pair: " + ", ".join(test["left_out"]))
    if test["without_tokens"]:
        out.append("- pairs left out, no token figure: " + ", ".join(test["without_tokens"]))
    return out


def render(result: dict) -> str:
    lines = ["# Comparison of a Codex stage", ""]
    lines += [
        "| Arm | Runs | Passed | Tokens, mean | median | Seconds, mean | median | Responses, mean |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, d in result["arms"].items():
        lines.append(
            f"| `{arm}` | {d['runs']} | {d['passed']} | {_n(d['tokens_mean'])} | "
            f"{_n(d['tokens_median'])} | {_n(d['seconds_mean'], 1)} | {_n(d['seconds_median'], 1)} | "
            f"{_n(d['responses_mean'], 1)} |"
        )
    names = {
        "responses": "Model responses",
        "saves_only": "of them only saving to memory",
        "descriptions_only": "of them only reading tool descriptions",
        "returned_chars": "Characters all tools returned",
        "seen_chars": "of them shown to the model",
        "returned_chars_memory": "Characters the memory tools returned",
        "seen_chars_memory": "shown to the model, calls of memory tools only",
        "seen_chars_mixed": "shown to the model, scripts with memory and other tools",
    }
    lines += ["", "| Sum over the runs | " + " | ".join(f"`{a}`" for a in result["arms"]) + " |"]
    lines.append("| --- |" + " ---: |" * len(result["arms"]))
    for key, label in names.items():
        row = [_n(d["from_session_files"].get(key)) for d in result["arms"].values()]
        lines.append(f"| {label} | " + " | ".join(row) + " |")
    lines.append("")
    if result["missing"]:
        lines.append("Runs of the list with no record: " + ", ".join(result["missing"]) + ".")
    if result["faults"]:
        lines.append("Harness faults: " + ", ".join(result["faults"]) + ".")
    if result["unknown_faults"]:
        lines.append("Named as faults, not in the results: " + ", ".join(result["unknown_faults"]))
    for title, key in (("All final runs", "declared"), ("Without faults", "without_faults")):
        if key not in result:
            continue
        lines += ["", f"## {title}", ""]
        for name in ("primary", "second"):
            test = result[key][name]
            state = "tested" if test["tested"] else "described only"
            lines += [f"**{name.capitalize()}: {test['what']}** ({state})", ""]
            lines += [*_token_lines(test), ""]
        passes = result[key]["passes"]
        lines += [
            f"**{passes['what'].capitalize()}** (described, not tested)",
            "",
            f"- {passes['first_passed']} and {passes['second_passed']} of {passes['pairs']}; only the "
            f"first {passes['first_only']}, only the second {passes['second_only']}",
            "",
        ]
        guard = result[key]["guard"]
        lines.append(
            f"Guard: {guard['fewer_passes']} fewer passes than the older version (limit "
            f"{guard['limit']}): {'holds' if guard['holds'] else 'broken'}."
        )
    if "reading" in result:
        lines += ["", "## What may be said", ""] + [f"- {x}" for x in result["reading"]]
    return "\n".join(lines) + "\n"
