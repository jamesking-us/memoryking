# Running stage T14 on Codex

This is the runbook for [stage T14](RUNNING.md#stage-t14-real-codex-agents-at-2000-long-sessions-memoryking-against-plain-grep-and-no-memory): the long-history benchmark with real Codex agents. It is for one coding-agent session, or a person, on the owner's machine, where `codex` is installed and signed in. Steps 1 to 3 call no model. Every session from step 4 on uses the owner's Codex allowance.

## The prompt for that session

```text
You are on the owner's machine, in a clean checkout of the MemoryKing repository. Prepare and run
stage T14 of the long-history benchmark on Codex, following benchmarks/longhaul/CODEX-STAGE.md from
step 1 to step 7, in order. Read it to the end first, then stage T14 in benchmarks/longhaul/RUNNING.md.

- Steps 1 to 3 call no model. Step 4 is one real Codex session (the smoke session), then at most
  four more. Stop after step 4, report the checks and what one session took of the usage windows,
  and ask the owner to approve the ceiling: 45 sessions and 45 million tokens, cached input
  included. Do not start step 5 without the owner's own yes. A yes from an agent does not count.
- If a check fails, stop and report. Do not work around it, do not raise a cap, do not edit a
  ledger, do not change the harness and go on.
- Never look at who passed before every line of the run list has ended.
- Never print, copy, open or commit the Codex sign-in (auth.json), a token or an API key.
- Nothing you report, commit or push may hold a sign-in, a token, an account or plan detail, an
  email address, this machine's name, a user name or a path of this machine. Raw streams, session
  files, stores, ledgers, logs and JSON run records stay on the machine, outside the repository.
- Do not run Codex for anything else while the stage runs: it shares the usage windows.
- Report at the end what "What to report" lists, whatever the result, and say plainly what was not
  done.
```

## 1. Prepare the machine

- Linux or macOS, `git`, Python 3.12, and about 1 GB of free disk.
- `codex` on `PATH`, signed in with `codex login`. The sign-in must be in a file: if Codex keeps it in the system's keyring there is no `auth.json`; the owner then sets `cli_auth_credentials_store = "file"` in the Codex settings and signs in again.
- **Credits.** Codex can go on with credits already bought when the included usage is spent. The owner looks at the usage page before the stage and decides about that; `--window-stop` ends the list before it matters.
- **A work directory** that is outside the home directory and the checkout, with no `.codex`, `.agents`, `AGENTS.md`, `AGENTS.override.md`, `.claude` or `CLAUDE.md` in any parent, and at most 23 characters long. For example, as the owner: `sudo mkdir -p /srv/k14 && sudo chown "$(id -u):$(id -g)" /srv/k14`.

Fetch the commit that holds this file and build the environment, in a checkout with no changes:

```sh
git fetch origin && git switch --detach <commit>     # the commit the owner names
python3.12 -m venv .venv
.venv/bin/python -I -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -I -m pip install --no-build-isolation --no-deps -e .
.venv/bin/python -m unittest discover -s tests -p 'test_longhaul_codex.py'      # passes; uses the stand-in, not Codex
```

If the installation lines differ from [CONTRIBUTING.md](../../CONTRIBUTING.md), follow that. Then, for every step, in one shell:

```sh
export PY=$PWD/.venv/bin/python
export T14=/tmp/mk-t14          # stores, results, ledgers: outside the repository; the run list's hash needs this path
export W=/srv/k14/w             # the work directory
export AGENT="$PWD/benchmarks/longhaul/agent_codex.sh {workdir} {prompt_file}"
export LONGHAUL_CODEX_LOGIN_HOME="$HOME/.codex"     # the directory with the auth.json of `codex login`
export LONGHAUL_MODEL=<model>                       # the model the owner uses in Codex
export LONGHAUL_CODEX_EFFORT=<effort>               # its usual reasoning effort
mkdir -p "$T14" "$W"
```

Where `/tmp` is cleared at a restart, make `/tmp/mk-t14` a link to a directory on a disk that is not.

## 2. The host check (no model)

```sh
$PY tools/longhaul_benchmark.py codexhost --work "$W"      # exit 0 and "problems": []
```

In a throwaway store and a fresh `CODEX_HOME` it checks: the Codex version; that this Codex has every flag and feature the agent command names; that it is signed in; that Codex reads the memory tools from the settings MemoryKing writes (`codex mcp list`) and that the bridge lists them; that a sandboxed command can write in the working directory; that nothing in `/etc/codex` would reach a run; and `memoryking doctor --host codex --replay-hooks`, which runs every hook as Codex would. If it lists a problem, stop and report it. A `MISSING` flag or feature means the agent command must be changed and tested offline first.

It cannot show that Codex itself runs the hooks: only a session does.

## 3. Seed the stores (no model)

```sh
seed() { $PY tools/longhaul_benchmark.py seed --track T1 --seed "$1" --size "$2" --group "$3" --arm "$4" \
  --long-sessions 70 --generator 3 --content conversation --seeded "$T14/seeded/s$1" > /dev/null; }
for arm in memoryking log; do seed 2 200 0 $arm; seed 2 200 1 $arm; seed 94 2000 0 $arm; done
for s in 2 94; do $PY tools/longhaul_benchmark.py seedcheck --seeded "$T14/seeded/s$s"; done     # exit 0 each
find "$T14/seeded" -type f | sort | xargs shasum -a 256 > "$T14/before.txt"
$PY tools/longhaul_benchmark.py runlist --track T1 --sizes 2000 --seeds 94 --arms memoryking,log,off --long-sessions 70 \
  --shuffle t14-20261223 --seeded-root "$T14/seeded" --host codex > "$T14/runs.txt"
wc -l < "$T14/runs.txt"; shasum -a 256 "$T14/runs.txt"
# 36 and f81ecac204853672df133c942ed13c707b8f69298fbc1632d9c7c50e3a9d94b5
```

Another hash means another path, commit or generator: stop. Do not read, probe or search the stores of seed 94. Write down the seconds, sizes and counts of its two stores.

## 4. The smoke session, then the rehearsal

One real `memoryking` session on development seed 2 at 200 sessions, with a ledger of its own:

```sh
R=$T14/rehearsal; mkdir -p "$R"
rl() { $PY tools/longhaul_benchmark.py runlist --track T1 --sizes 200 --seeds 2 --arms "$1" --long-sessions 70 \
  --shuffle t14-rehearsal --seeded-root "$T14/seeded" --host codex | sed -n 1p; }
one() { $PY tools/longhaul_benchmark.py run "$@" --long-sessions 70 --generator 3 --content conversation \
  --results "$R/results" --work "$W" --ledger "$R/ledger.jsonl" --call-cap 5 --window-stop 90 --timeout 900 --agent "$AGENT"; }
one $(rl memoryking); echo "exit $?"
$PY tools/longhaul_benchmark.py codexcheck --results "$R/results"        # exit 0 and "problems": []
```

If `run` ends with another exit code than 0, or `codexcheck` lists a problem, stop and report. A `reach audit` line is read first: a pattern that only looks like a path is explained, a command that read `$T14` or another run's directory is not. Then go through the list below, from `codexcheck`'s output and by eye in `$R/results/raw/<run>/` (`agent.stdout`, `agent.stderr`, `codex-rollout-0.jsonl`).

### What the smoke session must confirm

All of this comes from Codex's documentation or published source, not from a session. Items marked *(checked)* stop `run` or are listed by `codexcheck` when they are wrong; the others are read by eye.

The output:

1. *(checked)* `codex exec --json` prints one JSON object a line and nothing else on the standard output, with the event and item types `codex_stream.py` lists.
2. *(checked)* `turn.completed` carries the turn's tokens, and its `input_tokens` and `output_tokens` equal the last total in the session file. By eye: `cached_input_tokens` is not larger than `input_tokens`. If `cache_write_input_tokens` is there and not zero, say so: whether it is part of `input_tokens` is not documented.
3. A shell command is a `command_execution` item whose `command` is the shell with `-lc` and the command, with its output in `aggregated_output`. By eye: `tool_calls` agrees with the stream. If commands or memory calls appear only as `tool_call` items, whose text the stream does not give, the harness cannot read this version: stop.
4. A memory call is an `mcp_tool_call` item of the server `memoryking`, with its text in `result.content`.
5. A usage limit or a refused sign-in ends in `turn.failed` or `error` with a message the parser knows. The smoke session does not show it; if it happens, write the message down without any account detail.

The settings and the sandbox:

6. *(checked)* The session file says approval `never` and sandbox `workspace-write`, and no tool call was refused. So no memory tool waits for an approval that a headless session cannot give.
7. The memory server and the hooks run outside the sandbox: they reach the store's socket and can write to the store. A memory call that returned text and a saved session show it.
8. Inside the sandbox the agent can run `python -m unittest` and `grep`. `sandbox_hints` counts the commands whose output looks like a refusal: read each.
9. The settings that turn off web search, subagents, connectors and Codex's own memory were accepted: no warning about them on the standard error, and no such call in the stream.
10. The model and the reasoning effort are the ones asked for *(the model's count is checked)*.
11. A temporary directory inside the run's home works: no error about a path that is too long.

The hooks:

12. *(checked)* `--dangerously-bypass-hook-trust` makes Codex run MemoryKing's hooks from `CODEX_HOME/hooks.json`: `hook_runs` shows `session-start`, `prompt`, `turn` and `session-end`, one each.
13. *(checked for the briefing)* Codex puts the start briefing and the recalled items into the context as messages with the role `developer`, which the session file holds: `hook_texts` shows `SessionStart`, and `UserPromptSubmit` when the prompt hook gave text (`chars` above 0 in `hook_runs`).
14. No briefing is cut: `hook_texts_cut` is 0, and the start briefing in the session file is as long as `chars` of `session-start` in `hook_runs` says, but for a final line break, and at most 9,500 bytes (Codex's limit is 10,000: 2,500 tokens of four bytes). If one was cut, write down its length and whether the model read the file it names.
15. Codex waits for the session-end hook, at most 3 seconds, before it exits; the save goes on in the background. *(checked)* `settle` shows nothing left, the store gained records and `hook_failures` is empty.
16. The hooks get a `transcript_path` that exists, in the format MemoryKing reads. By eye: the session's prompt was saved (`observations_added` of 1 or more).

The files and the account:

17. *(checked)* The session file is under `CODEX_HOME/sessions` and named `rollout-*.jsonl`; `turn_context` names the model, and `token_count` events give the totals.
18. `usage_windows` gives the share of the five-hour window before and after the session. If it is empty, read the two figures from Codex's own `/status` or usage page instead, and say that `--window-stop` cannot work: then run the stage in groups of 6 runs and look at the page between them.
19. *(checked)* The sign-in works through a link, and stays a link when Codex renews it. After the session `codex login status` still says that you are signed in.
20. The seeded stores are unchanged: `shasum -a 256 -c "$T14/before.txt" | grep -v ': OK$'` prints nothing.

The review of the hooks, which the run's bypass flag skips, so it is looked at apart, with no model call, on the owner's own Codex if MemoryKing is or may be set up there (otherwise report it as not seen):

21. After `memoryking setup codex`, `memoryking doctor --host codex` warns that the hooks are not reviewed, and Codex, when started, asks for a review or lists them as new under `/hooks`.
22. After the owner has trusted them there, `doctor` says `reviewed in Codex`: the review is where, and has the hash, that `doctor` expects. `memoryking setup codex` again keeps it.

### The rehearsal

When the smoke session holds, two more: `one $(rl log)` and `one $(rl off)`, then `codexcheck` again. At most 5 real sessions in all before the stage, counting every launch that reached Codex; two are spare, for a fault fixed offline and tried again.

**Then stop and ask the owner.** Say which checks held, and what the three sessions took: tokens, minutes and percent of each window. Estimate the stage from them (36 runs, 12 of each arm; a run at 2,000 sessions took a fifth to a quarter more tokens than one at 200 in stage T13) and compare it with the ceiling of 45 sessions and 45 million tokens. If the estimate is above the ceiling, or above what the owner wants to give of the weekly window, the stage is not run as declared.

## 5. The go-ahead commit

With the owner's approval, on a new branch `codex/t14`, edit [RUNNING.md](RUNNING.md), stage T14 only: fill every `<...>`, replace the draft paragraph at its top by "**Declared before the first measured session of this stage and not changed after any result is seen.** The owner approved the ceiling.", and take "awaiting the owner's approval" out of the ceiling's heading. In `tests/test_longhaul_codex.py`, the line that expects those words changes with them. Nothing else changes. Then:

```sh
$PY -m unittest discover -s tests -p 'test_longhaul_*.py' && $PY tools/check_docs.py
git commit -am "Long-history benchmark: declare stage T14"
git rev-parse HEAD > "$T14/GO-T14"; git status --short        # empty: `run --go` refuses a changed tree
```

## 6. The measured runs

```sh
t14() { : "${PY:?}" "${T14:?}" "${W:?}" "${AGENT:?}"
  xargs -L 1 sh -c 'py=$0 t=$1 w=$2 agent=$3; shift 3
  exec "$py" tools/longhaul_benchmark.py run "$@" --long-sessions 70 --generator 3 --content conversation \
  --results "$t/results" --work "$w" --ledger "$t/ledger.jsonl" --call-cap 40 --token-cap 40000000 --window-stop 90 \
  --go "$t/GO-T14" --timeout 900 --agent "$agent"' \
  "$PY" "$T14" "$W" "$AGENT" >> "$T14/driver.out" 2>> "$T14/driver.err"; }
faults() { $PY tools/longhaul_benchmark.py codexcheck --results "$T14/results" | $PY -c \
  'import json,sys; d=json.load(sys.stdin); print(d["runs"], "runs", d["tokens"], "tokens"); print(*d["problems"], sep="\n")'; }

head -n 6 "$T14/runs.txt" | t14; echo "exit $?"; faults        # the first wave: harness faults only
t14 < "$T14/runs.txt"; echo "exit $?"; faults                  # the rest; finished runs are skipped
grep -c '"run_start"' "$T14/ledger.jsonl"; grep -c '"run_end"' "$T14/ledger.jsonl"
```

`faults` does not show who passed; do not open `driver.out` or the records before the last run has ended. The same line goes on after any stop. When it stops:

- **A window is 90% used:** wait for its reset, then go on. That run counts.
- **The usage limit or the sign-in:** that run is a harness fault. Wait, or sign in again, then go on; run it once more as repetition 2 from the reserve (`--rep 1` becomes `--rep 2` in its line).
- **The output is not what the parser reads:** the stage stops. Report the run's problem.
- **The token cap:** the stage ends. The record gives what was run and claims no comparison unless all 36 lines ended.
- **An announced run without an end** (the machine slept or crashed): it is lost. It may run once more as repetition 2 from the reserve, and the record lists it.

## 7. Results

```sh
r() { $PY tools/longhaul_benchmark.py report --results "$T14/results" --pair-by instance "$@"; }
r > "$T14/report.txt"; r --json > "$T14/report.json"; r --arms memoryking,log > "$T14/report-pair.txt"
$PY tools/longhaul_benchmark.py codexcheck --results "$T14/results" > "$T14/codexcheck.json"
$PY tools/longhaul_benchmark.py codexcheck --results "$T14/results" --records     # nothing but `check.probe_error`
shasum -a 256 -c "$T14/before.txt" | grep -v ': OK$'                              # prints nothing
```

The token comparison is the sign test over the 12 tasks on `input_tokens` plus `output_tokens` of `codexcheck.json`'s `per_run`. Do the audit as stage T14 declares it; if runs are excluded, make the reports again with `--exclude`.

Write the record `benchmarks/longhaul/results/<date>-t14-codex-<commit>.md` in the shape of [stage T13's](results/2026-12-12-t13-grok-18785ae.md), copy the three reports beside it (not `codexcheck.json`: its reach samples are commands with paths), and name the record at the end of stage T14. Before the commit, this prints nothing:

```sh
grep -rnF -e "$HOME" -e "$W" -e "$T14" -e "$(id -un)" -e "$(hostname)" benchmarks/longhaul/results/*-t14-codex-*
```

If a user or machine name is an ordinary word, read each line it finds. Commit on `codex/t14`, push it, and open a pull request for review if the owner asks for one. After the review, delete `$W` and `$T14`.

### What to report

- The commit, the Codex version, the model and reasoning effort, the kind of sign-in (file or key) and the operating system's name and version.
- The host check's output, and each of the 22 points above as held, not held or not seen.
- Sessions spent: smoke and rehearsal, measured, reserve, lost. Tokens in all. Percent of each usage window before and after.
- For each arm: passes of 12 with the interval, mean and median tokens, seconds, hook failures, longest hook time, saves not stored and briefings cut.
- The two comparisons as declared and without the excluded runs, with the Holm arithmetic; every exclusion with its reason; what the result is taken to mean by the declaration's rules.
- What was not done or is doubtful.

Never: the sign-in, a token or key, an account, plan or email detail, the machine's name, a user name, a path of the machine, or text from a session beyond the short quotes the audit needs.
