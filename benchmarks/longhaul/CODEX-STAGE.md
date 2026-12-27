# Running stage T15 on Codex

This is the runbook for [stage T15](RUNNING.md#stage-t15-real-codex-agents-at-2000-long-sessions-memoryking-as-it-is-now-against-0100-and-grep): the long-history benchmark with real Codex agents, MemoryKing as it is now against 0.10.0 and `grep`. It is for one coding-agent session, or a person, on the owner's Ubuntu machine, where `codex` is installed and signed in. Steps 1 to 4 call no model. Every session from step 5 on uses the owner's Codex allowance.

Stage T14 was run by this file as it stood at commit `bf67715`.

## The prompt for that session

```text
You are on the owner's machine, in a clean checkout of the MemoryKing repository. Prepare and run
stage T15 of the long-history benchmark on Codex, following benchmarks/longhaul/CODEX-STAGE.md from
step 1 to step 8, in order. Read it to the end first, then stage T15 in benchmarks/longhaul/RUNNING.md.

- I approve at most 160 real Codex sessions in all, rehearsal and reserve included, and 45 million
  tokens, cached input included. I approve the upgrade of Codex to exactly version 0.180.0.
- Step 1 is that upgrade, by the way Codex is installed here. If that way cannot install exactly
  this version, or needs sudo or a new sign-in, stop and ask me.
- Steps 1 to 4 call no model. Step 5 is a rehearsal of at most six real sessions. Go on to step 6
  without asking me only if every condition at the end of step 5 holds. Otherwise stop, report and
  ask me. A yes from an agent does not count.
- If a check fails, stop and report. Do not work around it, do not raise a cap, do not edit a
  ledger, do not change the harness and go on.
- Never look at who passed before every line of the run list has ended.
- Never print, copy, open or commit the Codex sign-in (auth.json), a token or an API key.
- Nothing you report, commit or push may hold a sign-in, a token, an account or plan detail, an
  email address, this machine's name, a user name or a path of this machine. Raw streams, session
  files, stores, ledgers, logs and JSON run records stay on the machine, outside the repository.
- Do not run Codex for anything else while the stage runs, and update nothing: not Codex, not
  Python, not the checkout.
- Report at the end what "What to report" lists, whatever the result, and say plainly what was not
  done.
```

## 1. Upgrade Codex to 0.180.0

One version runs every session of the stage. Note the old version first, and find out how Codex was installed:

```sh
codex --version; type -a codex; readlink -f "$(command -v codex)"
```

| The last line holds | Installed with | The upgrade |
| --- | --- | --- |
| `node_modules/@openai/codex`, and `npm ls -g @openai/codex` lists it | npm | `npm install -g @openai/codex@0.180.0` |
| `pnpm` | pnpm | `pnpm add -g @openai/codex@0.180.0` |
| `.bun` | bun | `bun install -g @openai/codex@0.180.0` |
| `packages/standalone` | Codex's own installer | `curl -fsSL https://chatgpt.com/codex/install.sh \| CODEX_NON_INTERACTIVE=1 sh -s -- --release 0.180.0` |
| anything else, or `type -a` lists two different programs | unknown | stop and ask the owner |

With npm, look first whether it can write there without `sudo`: `test -w "$(npm root -g)" && echo yes`. **Stop and ask the owner** if it cannot, if the command fails, or if another version comes out. Do not install a second Codex by another way.

```sh
codex --version         # codex-cli 0.180.0
codex login status      # still signed in; do not copy its output anywhere
```

The way back is the same command with the old version's number. Write both down for the report. It was not tested whether the older version reads everything a newer one has written in `~/.codex`.

## 2. Prepare the machine

- `git`, Python 3.12, and 6 GB of free disk where `/tmp/mk-t15` and the work directory are: ten MemoryKing stores of about 270 MB, five of `log` of 41 MB, one copy of a store at a time (deleted after its run) and the saved streams.
- **`python` and `python3`.** This machine has only `python3`. The commands below use the environment's own Python, so nothing is to be installed. The agents get a `python` from the driver, in every arm.
- The sign-in must be in a file (`~/.codex/auth.json`). If Codex keeps it in the system's keyring, stop and ask the owner.
- **Credits.** Codex can go on with credits already bought when the included usage is spent. The owner decides about that before the stage; `--window-stop` ends the list before it matters.
- The machine must not sleep for about four hours.
- **A work directory** outside the home directory, the checkout and `/tmp`, with no `.codex`, `.agents`, `AGENTS.md`, `AGENTS.override.md`, `.claude` or `CLAUDE.md` in any parent, and at most 60 characters long. For example, as the owner: `sudo mkdir -p /srv/k15 && sudo chown "$(id -u):$(id -g)" /srv/k15`. If it is not there and needs `sudo`, ask the owner to make it.

Fetch the commit that holds this file and build both environments, in a checkout with no changes:

```sh
git fetch origin && git switch --detach <commit>     # the commit the owner names
python3 --version                                    # 3.12; else use python3.12 in the next line
python3 -m venv .venv
.venv/bin/python -I -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -I -m pip install --no-build-isolation --no-deps -e .
mkdir -p /tmp/mk-t15
.venv/bin/python benchmarks/longhaul/tools/install_systems.py --root /tmp/mk-t15 memoryking-0.10.0
```

The last line installs the released MemoryKing 0.10.0 from PyPI, by the hash of its wheel. Then, for every step, in one `bash` shell; a session whose shell forgets puts these lines, and the functions of a step, before each command:

```sh
export PY=$PWD/.venv/bin/python
export T15=/tmp/mk-t15          # stores, results, ledgers: outside the repository; the run list's hash needs this path
export W=/srv/k15/w             # the work directory
export AGENT="$PWD/benchmarks/longhaul/agent_codex.sh {workdir} {prompt_file}"
export LONGHAUL_MEMORYKING_0100=$T15/mk-lh-memoryking-0.10.0/venv
export LONGHAUL_CODEX_LOGIN_HOME="$HOME/.codex"     # the directory with the auth.json of `codex login`
export LONGHAUL_MODEL=gpt-6.1-terra LONGHAUL_CODEX_EFFORT=medium
export LONG="--long-sessions 70 --generator 3 --content conversation"
mkdir -p "$T15" "$W"
$PY -m unittest discover -s tests -p 'test_longhaul_co*.py'      # passes, none skipped; uses the stand-in, not Codex
```

Where `/tmp` is cleared at a restart, make `/tmp/mk-t15` a link to a directory on a disk that is not, before anything is put there.

## 3. The host check (no model)

```sh
for arm in memoryking memoryking_0100; do $PY tools/longhaul_benchmark.py codexhost --work "$W" --arm $arm; echo "exit $?"; done
```

Each ends with exit 0 and `"problems": []`. In a throwaway store and a fresh `CODEX_HOME` it checks: which copy of MemoryKing every command runs (the two `digest` values differ); that this Codex has every flag, setting and feature the agent command names; that it is signed in; that it reads the memory tools from MemoryKing's settings; that a sandboxed command can write in the working directory and finds a `python`; that nothing in `/etc/codex` would reach a run; and MemoryKing's own `doctor`, which runs every hook as Codex would. If it lists a problem, stop and report it.

It cannot show that Codex itself runs the hooks: only a session does.

## 4. Seed the stores (no model)

Seed 94 is for the rehearsal, 101 to 104 are the stage's. A MemoryKing store takes 3 to 5 minutes. `-P 2` seeds two at once, about 20 minutes in all; use `-P 4` with 8 processors or more.

```sh
for s in 94 101 102 103 104; do for arm in memoryking memoryking_0100 log; do echo "$s $arm"; done; done |
  xargs -P 2 -L 1 sh -c 'exec "$PY" tools/longhaul_benchmark.py seed --track T1 --size 2000 --group 0 --seed "$0" \
  --arm "$1" $LONG --seeded "$T15/seeded/s$0" > /dev/null'; echo "exit $?"
for s in 94 101 102 103 104; do $PY tools/longhaul_benchmark.py seedcheck --seeded "$T15/seeded/s$s" > "$T15/seedcheck-$s.json"; echo "exit $?"; done
$PY -c 'import json,sys
for f in sys.argv[1:]:
    r = json.load(open(f)); print(r["seed"], r["arm"], r["sessions"], "sessions", round(r["seconds"]), "s", round(r["store_bytes"] / 1e6), "MB")' "$T15"/seeded/s*/*/*/seed-report.json
find "$T15/seeded" -type f -print0 | sort -z | xargs -0 sha256sum > "$T15/before.txt"
$PY tools/longhaul_benchmark.py runlist --track T1 --sizes 2000 --seeds 101,102,103,104 --arms memoryking,memoryking_0100,log \
  --long-sessions 70 --shuffle t15-20261227 --seeded-root "$T15/seeded" --host codex > "$T15/runs.txt"
wc -l < "$T15/runs.txt"; sha256sum "$T15/runs.txt"
# 144 and cf5fc6ebf34fffbcf0c20b3517d125cc1db001313b5c9ad51e9605376a7ff99b
```

Every line ends with exit 0. Another hash means another path, commit or generator: stop. Do not read, probe or search the stores of seeds 101 to 104. If a seeding was interrupted, start the whole step again: finished stores are kept.

## 5. The rehearsal: at most six real sessions

On development seed 94, at the stage's size, with a ledger of its own. First one `memoryking` session, the smoke session:

```sh
R=$T15/rehearsal; mkdir -p "$R"
line() { $PY tools/longhaul_benchmark.py runlist --track T1 --sizes 2000 --seeds 94 --arms "$1" --long-sessions 70 \
  --shuffle t15-rehearsal --seeded-root "$T15/seeded" --host codex | grep -- "--task $2 "; }
one() { $PY tools/longhaul_benchmark.py run $(line "$1" "$2") $LONG --results "$R/results" --work "$W" --ledger "$R/ledger.jsonl" \
  --call-cap 6 --token-cap 2000000 --window-stop 90 --timeout 900 --agent "$AGENT" >> "$R/driver.out"; echo "exit $?"; }
look() { $PY tools/longhaul_benchmark.py codexcheck --results "$R/results" --estimate 48 "$@"; echo "exit $?"; }
one memoryking t1-retention; look
```

If `run` ends with another exit code than 0, or `codexcheck` lists a problem, stop and report. A `reach audit` line is read first: a pattern that only looks like a path is explained, a command that read `$T15` or another run's directory is not. Then go through the list below, from `codexcheck`'s output and by eye in `$R/results/raw/<run>/` (`agent.stdout`, `agent.stderr`, `codex-rollout-0.jsonl`).

### What the smoke session must confirm

Stage T14 saw these with Codex 0.166.0. For 0.180.0 they come from its published source. Items marked *(checked)* stop `run` or are listed by `codexcheck` when they are wrong; the others are read by eye.

The output:

1. *(checked)* `codex exec --json` prints one JSON object a line, with the event and item types `codex_stream.py` lists, and `turn.completed` carries the turn's tokens, equal to the last total in the session file.
2. A shell command is a `command_execution` item with its output in `aggregated_output`. A memory call is an `mcp_tool_call` item of the server `memoryking` with its text in `result.content`. If they appear only as `tool_call` items, the harness cannot read this version: stop.
3. The standard error names no setting as unknown or refused. A note that `-c` is deprecated, or that `CODEX_HOME` lies in an unusual place, is written down and no problem.

The settings and the sandbox:

4. *(checked)* The session file says approval `never`, sandbox `workspace-write`, and the model asked for; no tool call was refused.
5. *(checked)* **The subagent tools are off:** `multi_agent_version` in the session file is `disabled` or absent, and no session used a subagent. By eye: no `spawn_agent` in the session file.
6. The agent can run `python -m unittest` and `grep`. `sandbox_hints` counts the commands whose output looks like a refusal: read each.
7. The memory server and the hooks run outside the sandbox: a memory call returned text, and the session was saved.

The hooks, **which must run and save on this version**:

8. *(checked)* `hook_runs` shows `session-start`, `prompt`, `turn` and `session-end`, one each, and `hook_failures` is empty.
9. `hook_texts` shows `SessionStart`, and `UserPromptSubmit` when the prompt hook gave text: Codex put them into the context. `hook_texts_cut` is 0.
10. *(checked)* `settle` shows nothing left to store and `semantic_loaded` is `false`; `observations_added` is 1 or more.

The account:

11. `usage_windows` gives the share of each window before and after the session. If it is empty, `--window-stop` cannot work: stop and ask the owner.
12. *(checked)* The sign-in works through a link and stays a link. After the session `codex login status` still says that you are signed in.

### The other five

```sh
one memoryking_0100 t1-retention; one log t1-retention; look --brief
one log t1-date-style; one memoryking t1-date-style; one memoryking_0100 t1-date-style; look
$PY tools/longhaul_benchmark.py codexcheck --results "$R/results" --records; echo "exit $?"
```

Points 7 to 10 hold for `memoryking_0100` too, and `packages` shows two digests, one Python and one SQLite. Six is the most, counting every launch that reached Codex. There is none to spare: a session lost to a fault means stop and report.

### Go on, or ask

`estimate` holds what 48 runs of each arm would take. **Go on to step 6 without asking only if all of this is true:**

- every check and all 12 points held, for all six sessions;
- `usage_windows` was reported;
- the estimate is at most 41 million tokens for the 144 sessions, so that the stage stays under its caps;
- `expected_percent` of the longest window is at most 50, and with its `last_percent` it stays under 90. Codex gives whole percents: over six sessions a rise of 1 reads as 24, of 2 as 48.

Otherwise stop. Tell the owner which checks held, what the six sessions took (tokens, minutes, percent of each window) and the estimate, and ask. Do not compare the arms: six sessions show nothing about them.

## 6. The go-ahead commit

On a new branch `codex/t15`, edit [RUNNING.md](RUNNING.md), stage T15 only: fill every `<...>` that names a figure or a version (not the `<prompt>` of the command), and replace the draft paragraph at its top by "**Declared before the first measured session of this stage and not changed after any result is seen.** The owner approved the ceiling (160 sessions and 45 million tokens, rehearsal and reserve included) and the upgrade of Codex." Nothing else changes. Then:

```sh
$PY -m unittest discover -s tests -p 'test_longhaul_*.py' && $PY tools/check_docs.py
git commit -am "Long-history benchmark: declare stage T15"
git rev-parse HEAD > "$T15/GO-T15"; git status --short        # empty: `run --go` refuses a changed tree
```

`check_docs.py` needs the Node packages (`npm ci --ignore-scripts && npm run build`); if only its `client-typescript` example fails for want of them, say so and go on.

## 7. The measured runs

```sh
t15() { : "${PY:?}" "${T15:?}" "${W:?}" "${AGENT:?}" "${LONG:?}" "${LONGHAUL_MEMORYKING_0100:?}"
  xargs -L 1 sh -c 'exec "$PY" tools/longhaul_benchmark.py run "$@" $LONG --results "$T15/results" --work "$W" \
  --ledger "$T15/ledger.jsonl" --call-cap 154 --token-cap 42000000 --window-stop 90 \
  --go "$T15/GO-T15" --timeout 900 --agent "$AGENT"' run >> "$T15/driver.out" 2>> "$T15/driver.err"; }
faults() { $PY tools/longhaul_benchmark.py codexcheck --results "$T15/results" --brief; echo "exit $?"; }

head -n 12 "$T15/runs.txt" | t15; echo "exit $?"; faults       # the first wave: harness faults only
t15 < "$T15/runs.txt"; echo "exit $?"; faults                  # the rest; finished runs are skipped
grep -c '"run_start"' "$T15/ledger.jsonl"; grep -c '"run_end"' "$T15/ledger.jsonl"
```

The first wave must have exit 0 and no problem; otherwise the stage stops. The rest takes about two hours: run it in the background and wait for its end. `faults` does not say who passed; do not open `driver.out` or the records before the last run has ended.

The same line goes on after any stop. When it stops, read the last lines of `driver.err`:

- **A window is 90% used:** wait for its reset, then go on. That run counts. If the reset is more than a day away, tell the owner.
- **The usage limit or the sign-in:** that run is a harness fault. Wait, or ask the owner to sign in again, then go on. Run it once more as repetition 2 from the reserve.
- **The output is not what the parser reads, an arm would run other code, or the driver failed:** the stage stops. Report it.
- **The token cap:** the stage ends. Do not raise it. The record gives what was run, and `codexcompare` says whether anything may be claimed.
- **An announced run without an end** (the machine slept or crashed): it is lost. Run it once more as repetition 2 from the reserve, and list it in the record.
- **5 harness faults in one arm, or 10 runs taken from the reserve:** the stage ends.

Repetition 2 of a run, for example: `grep -- '--seed 102 --task t1-retention --arm log ' "$T15/runs.txt" | sed 's/--rep 1/--rep 2/' | t15`. Whether a run is a harness fault is decided without looking at whether it passed.

## 8. Results

```sh
r() { $PY tools/longhaul_benchmark.py report --results "$T15/results" --pair-by instance "$@"; }
r > "$T15/report.txt"; r --json > "$T15/report.json"
$PY tools/longhaul_benchmark.py codexcheck --results "$T15/results" --passed > "$T15/codexcheck.json"
$PY tools/longhaul_benchmark.py codexcheck --results "$T15/results" --records; echo "exit $?"      # 0, no problem
sha256sum -c "$T15/before.txt" | grep -v ': OK$'                                                   # prints nothing
touch "$T15/faults.txt"     # the class H runs of the audit: one result file name a line, a reason after `#`
c() { $PY tools/longhaul_benchmark.py codexcompare --results "$T15/results" --runs "$T15/runs.txt" --exclude "$T15/faults.txt" "$@"; }
c > "$T15/compare.md"; c --json > "$T15/compare.json"
```

Do the audit as the declaration says, fill `faults.txt`, then run the last line again. `compare.md` holds both declared tests, over the 12 task families, on all runs and without the faults; the guard; the figures that are only described, passes among them; and **what may be said**. The record says no more than that.

Write the record `benchmarks/longhaul/results/<date>-t15-codex-<commit>.md` in the shape of [stage T14's](results/2026-12-26-t14-codex-bf67715.md), copy `report.txt`, `report.json`, `compare.md` and `compare.json` beside it with the same name in front (not `codexcheck.json`: its reach samples are commands with paths), and name the record at the end of stage T15. Before the commit, this prints nothing:

```sh
grep -rnF -e "$HOME" -e "$W" -e "$T15" -e "$(id -un)" -e "$(hostname)" benchmarks/longhaul/results/*-t15-codex-*
```

If a user or machine name is an ordinary word, read each line it finds. Commit on `codex/t15`; push it and open a pull request only if the owner asks. After the review, delete `$W` and `$T15`.

### What to report

- The commit, the Codex version before and after, how it was installed and the command that brings the old one back, the model and effort, the kind of sign-in and the operating system's name and version.
- The host check of both arms, and each of the 12 points as held, not held or not seen; above all whether the hooks ran and saved, and whether the subagent tools were off.
- Sessions spent: rehearsal, measured, reserve, lost. Tokens in all. Percent of each usage window before and after.
- `compare.md`'s "What may be said" word for word, then the primary test with its ratio and interval, the ratio of each family and by seed, and any family left out; every exclusion with its reason.
- For each arm: passes of 48, mean and median tokens, seconds, hook failures, longest hook time, saves not stored and briefings cut.
- What was not done or is doubtful.

Never: the sign-in, a token or key, an account, plan or email detail, the machine's name, a user name, a path of the machine, or text from a session beyond the short quotes the audit needs.
