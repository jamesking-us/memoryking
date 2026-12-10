# Running stage T13 on Grok Build

This is the runbook for [stage T13](RUNNING.md#stage-t13-real-grok-build-agents-at-200-and-2000-long-sessions-memoryking-against-plain-grep): the long-history benchmark with real Grok Build agents, MemoryKing against plain `grep`, at 200 and 2,000 long sessions. It is for one Claude Code session on the owner's machine, where `grok` is installed and signed in. Everything here spends model calls on the owner's Grok account from step 3 on; nothing before step 3 calls a model.

Follow the steps in order. Stop and report when a step says so; do not work around a failed check.

## What stays on the machine and what comes back

Stays on the machine, never committed: the seeded stores, the raw streams and transcripts (`<results>/raw/`), the ledgers, the driver's logs, the kept run directories, and anything with a path of this machine in it.

Comes back, on the branch `grok/t13`: the go-ahead commit (step 4), the record of the stage (`benchmarks/longhaul/results/<date>-t13-grok-<commit>.md`), and the analysis output (`report` text and `--json`, counts only). The JSON run records stay on the machine with the rest, as for every stage. The branch is pushed and a pull request to `main` is opened for review; nothing is merged by this session.

## 0. Prerequisites

- Linux or macOS, `git`, Python 3.12 and the project's environment as [CONTRIBUTING.md](../../CONTRIBUTING.md) sets it up (`.venv` in a clean checkout of the branch that holds this file).
- Grok Build (`grok`) on `PATH`, signed in: either `grok login` done once as the owner (its `auth.json` is in the owner's Grok home, usually `$HOME/.grok`), or an API key in `XAI_API_KEY`. The driver never copies the login: each session gets a link to it in its fresh home, and the record says only which kind was used.
- **Disk: about 3 GB free.** The `memoryking` stores are about 225 MB each at 2,000 sessions and about 30 MB at 200 (3 + 6 of them, plus 2 at 200 for the rehearsal); the `log` stores about 41 MB at 2,000 and a few MB at 200; four runs at a time each copy one store (up to about 1 GB together, removed after each run); the raw streams of 190 runs are small.
- **Time:** seeding about 20 minutes (no model); a rehearsal about 15 to 30 minutes; the stage about one to three hours of wall clock at four runs at a time, plus any wait for the account's usage limit.
- **A work directory** for the runs that is (a) not under a shared temporary directory such as `/tmp` or `/var/tmp` (Grok Build loads no hooks there, and `agent_grok.sh` refuses it), (b) not under a directory that holds `.grok`, `.claude`, `.cursor`, `.mcp.json`, `AGENTS.md` or `CLAUDE.md` in any parent (so not under the home directory, which has `.grok` once `grok` is signed in, and not under the checkout), and (c) at most 23 characters long (a Unix socket path inside it is limited to 100 bytes). For example, as the owner: `sudo mkdir -p /srv/k13 && sudo chown "$(id -u):$(id -g)" /srv/k13`, and `W=/srv/k13/w`.

Set these for every step (from the checkout's top directory), in the shell that runs the steps:

```sh
export PY=$PWD/.venv/bin/python
export T13=/tmp/mk-t13          # stores, results and ledgers; the run list's hash depends on this exact path
export W=/srv/k13/w             # the work directory (above)
export AGENT="$PWD/benchmarks/longhaul/agent_grok.sh {workdir} {prompt_file} {grok_allow}"
export LONGHAUL_MODEL=<model>   # the model id the account offers for Grok Build; agent_grok.sh's default is grok-build
export LONGHAUL_GROK_PERMISSIONS=approve   # --always-approve; the stage declares it (step 3 says why)
export LONGHAUL_GROK_LOGIN_HOME="$HOME/.grok"   # the folder that holds the login's auth.json; or instead: export XAI_API_KEY=...
mkdir -p "$T13" "$W"
```

**Where `/tmp` is cleared at boot** (a `tmpfs`, as on many Linux systems), keep the stores on a disk that survives a restart and give them the path above through a link, so the run list's hash is unchanged: `mkdir -p /srv/k13/t13 && ln -sfn /srv/k13/t13 /tmp/mk-t13`, before the `mkdir` line, and again after every restart. The harness does not resolve the link: the run lines name `/tmp/mk-t13`.

**Every one of these must be exported** (`export NAME=...`, as above, not `NAME=...`): the driver and `agent_grok.sh` read the `LONGHAUL_*` ones from the environment, and a variable that is set but not exported is empty there. The helpers below (`rehearse`, `t13`) do not rely on it: they pass the directories and the agent command to each run as arguments, and stop with a message when one is empty. Check with `env | grep -e '^PY=' -e '^T13=' -e '^W=' -e '^AGENT=' -e '^LONGHAUL_'`: every line above is listed.

Check the host before anything else:

```sh
grok --version                                  # write it down
benchmarks/longhaul/agent_grok.sh --check       # exit 0: this grok accepts every flag the agent command passes
```

A flag marked `hidden` is one this grok accepts without listing it in `grok --help` (grok 1.0.106 hides `--trust` and `--no-auto-update`); write the list down for the record, and the rehearsal shows whether it takes effect. If a flag is `MISSING`, stop and report: the agent command must be changed and tested offline first.

## 1. Seed the stores (no model)

The rehearsal's development seed 2 at 200 sessions (two groups), and the stage's seeds 91 to 93 at 200 (two groups) and 2,000 (one group), for `memoryking` and `log`. One store at a time; nothing else should run meanwhile.

```sh
seed() { $PY tools/longhaul_benchmark.py seed --track T1 --seed "$1" --size "$2" --group "$3" --arm "$4" \
  --long-sessions 70 --generator 3 --content conversation --seeded "$T13/seeded/s$1" > /dev/null; }
for arm in memoryking log; do
  seed 2 200 0 $arm; seed 2 200 1 $arm
  for s in 91 92 93; do seed $s 200 0 $arm; seed $s 200 1 $arm; seed $s 2000 0 $arm; done
done
for s in 2 91 92 93; do $PY tools/longhaul_benchmark.py seedcheck --seeded "$T13/seeded/s$s"; done   # exit 0 each
du -sm "$T13"/seeded/s9?/*/*                     # store sizes for the declaration
```

`seedcheck` prints each store's seconds and the sessions it found. A seeding that fails leaves only a `.partial` folder; run its `seed` line again. Write down, for each arm, the seconds for seeds 91 / 92 / 93, the store sizes and the counts: the go-ahead commit puts them in the declaration's seeding table.

Hash the rehearsal's stores, to check later that a run never writes into a seeded store:

```sh
find "$T13/seeded/s2" -type f | sort | xargs sha256sum > "$T13/s2-before.txt"
```

## 2. The run list

```sh
$PY tools/longhaul_benchmark.py runlist --track T1 --sizes 200,2000 --seeds 91,92,93 --arms memoryking,log,off \
  --skip off@2000 --long-sessions 70 --shuffle t13-20261209 --seeded-root "$T13/seeded" --host grok-build > "$T13/runs.txt"
wc -l < "$T13/runs.txt"; sha256sum "$T13/runs.txt"
# 180 and 174db739535f84a70a3b285cebe108717e19419422f2da8e6c88ef4ec01bc63a
```

Without `off` (if step 4 drops it): `--arms memoryking,log` and no `--skip`: 144 and `b590df92ede9cd97ad02bc56978087860ce5a94725e182bc63e98cc172cc6238`. A different hash means a different seeded root, branch or generator: stop and report.

## 3. The rehearsals: on development seed 2, not counted

A rehearsal is six real sessions on seed 2 at 200 sessions (3 `memoryking`, 2 `log`, 1 `off`), with a ledger and a ceiling of its own. It checks the host and the harness, never who passes, and is not part of the stage. **At most 18 rehearsal sessions in all**, counting every launch that reached `grok`; past that, stop and report.

**The first rehearsal is done** (`$T13/rehearsal`, permission mode `rules`). It spent **7 sessions**: its six, and one launch that failed before a model call. It found a harness fault: on Grok Build a tool call that no `--allow` rule names is refused, and the refusal **ends the whole session** (exit code 0, `end` with `stopReason` `cancelled`). On Claude Code the model sees a refusal and carries on. Four of the six sessions ended this way: two `memoryking` runs on `memoryking__feedback`, a tool the bridge lists that the rules did not name, and one `memoryking` run and the `off` run on shell commands outside the Claude Code arm's (`find`, `git`). The two `log` runs stayed inside the rules. `grokcheck` missed all four. The harness now counts such a call as refused, marks the session as ended by a refusal (a harness fault), allows every tool the arm's MCP bridge lists under `rules`, and runs with `approve` by default, with a reach audit of every tool input. So **the stage uses `approve`**: every tool call runs, in every arm alike, and no refusal can end a session (on Claude Code a refusal never does). Its cost is that the shell is not limited to the Claude Code arm's commands; the reach audit lists every run whose tool inputs name a path outside its own working directory and home.

**The second rehearsal**, in `approve` mode on a new ledger, `$T13/rehearsal2`, with the same six lines. After it, 13 of the 18 rehearsal sessions are spent.

```sh
export LONGHAUL_GROK_PERMISSIONS=approve
R2=$T13/rehearsal2; mkdir -p "$R2"
ls -A "$W"                      # empty: a run folder left in it makes `run` refuse that run
rl() { $PY tools/longhaul_benchmark.py runlist --track T1 --sizes 200 --seeds 2 --arms "$1" --long-sessions 70 \
  --shuffle t13-rehearsal --seeded-root "$T13/seeded" --host grok-build | sed -n "1,$2p"; }
{ rl memoryking 3; rl log 2; rl off 1; } > "$R2/runs.txt"
cmp "$R2/runs.txt" "$T13/rehearsal/runs.txt" && echo "the same six lines"
# rehearse PARALLEL DIR: runs the lines it reads, with DIR's results and ledger and a ceiling of 6
rehearse() { : "${2:?the rehearsal directory}" "${PY:?}" "${W:?}" "${AGENT:?}"
  xargs -P "$1" -L 1 sh -c 'py=$0 r=$1 w=$2 agent=$3; shift 3
  exec "$py" tools/longhaul_benchmark.py run "$@" --long-sessions 70 --generator 3 --content conversation \
  --results "$r/results" --work "$w" --ledger "$r/ledger.jsonl" --call-cap 6 --timeout 900 --agent "$agent"' \
  "$PY" "$2" "$W" "$AGENT" >> "$2/driver.out" 2>> "$2/driver.err"; }
```

**First one `memoryking` session alone:**

```sh
head -n 1 "$R2/runs.txt" | rehearse 1 "$R2"; echo "exit $?"
tail -n 3 "$R2/driver.out"; cat "$R2/driver.err"
$PY tools/longhaul_benchmark.py grokcheck --results "$R2/results"
```

If `grokcheck` lists a refused call, a session ended by a refusal or interrupted, a stream problem or another harness note, stop and report; a `reach audit` line is read as in check 2 below. **Then the other five:** `tail -n +2 "$R2/runs.txt" | rehearse 4 "$R2"`.

**The checks.** Each must hold; if one does not, stop and report what was seen.

1. `$PY tools/longhaul_benchmark.py grokcheck --results "$R2/results"` exits 0. It checks: one `grok` version, one model and one permission mode (`approve`) in every record; no stream problem (a stream the parser was not written for already stops `run` with exit 255); no harness note: no error before the first model event, the hooks ran at the start in every `memoryking` run, and **no session ended by a refused call or interrupted** (`stopReason` `cancelled`); every run graded by the hidden check; **no tool call refused**, in the stream (a call whose last update says `User cancelled the execution`, named in `denied_tools`) or on the standard error (`permission required ... was not run`); **the reach audit empty**; every `memoryking` run's store gained the session's records and at least one called a `memoryking__` tool; at least one `log` run read `history/`. Its `per_run` list shows the listed tools, tool calls, refused tools, stop reason, reach count, hook events, turns, tokens and cost of each run: copy it into the report.
2. **The reach audit.** If `grokcheck`'s only problems are `reach audit` lines, each is explained before going on: read the commands it quotes and the run's raw stream, and write down what each one was. A pattern that only looks like a path (`grep "/api/orders" src`), a `cd` the audit does not follow (`cd src && cat ../x`), or a look at the system (`ls /usr/lib/python3*`) is explained. **A command that read another run's files, a seeded store (`$T13/seeded`) or anything under `$W` or `$T13` other than the run's own directory is not: stop and report.**
3. Read the raw streams (`$R2/results/raw/<run>/agent.stdout`, `agent.stderr`) and transcripts (`grok-updates-0.jsonl`) of one run of each arm by eye: a `memoryking__recall` or `memoryking__grep` call through `use_tool` with its result text; a `grep` call on `history/` with its output (in `rawOutput` or in `content`); `hook_execution` lines for `session_start` and `session_end` in the `memoryking` run's transcript; the `end` event with `stopReason` `end_turn` and its usage; no `permission required` line on the standard error. Write down anything the parser did not count.
4. The seeded stores were not written: `sha256sum -c --quiet "$T13/s2-before.txt"` prints nothing.
5. The sign-in still works after the rehearsal sessions (a login's token may be refreshed in the linked file): the last run has no error event.
6. **The cost.** From `per_run`: Grok Build's cost per session where it reports one (`cost_usd`), otherwise the tokens per session. Multiply by 189 for the stage's ceiling and write the estimate down. Use the second rehearsal's figures: the first rehearsal's sessions were cut short.

If another fault is found and fixed in the code, the fix is tested offline first (`tests/test_longhaul_grok.py`) and committed, the rehearsal is run again on a new ledger (`$T13/rehearsal3`, the same six lines, with the same `rehearse` helper), and every rehearsal session is listed in the record as spent. With 13 spent, one more rehearsal of six fits under 18; a second one does not.

## 4. The go-ahead commit

Decide, before any measured session, from the rehearsal only:

- the model id, the `grok` version and the sign-in kind (API key or login);
- that the second rehearsal ran in `approve` mode, the mode the draft declares (step 3);
- whether `off` runs (keep it unless the cost estimate for 189 sessions is more than the owner approved; without it the ceiling is 152);
- the seeding table (step 1).

Edit [RUNNING.md](RUNNING.md), stage T13 only: replace each placeholder (`<MODEL>`, `<GROK VERSION>`, `<ARMS>`, `<SIGN-IN>`, the seeding table's cells), remove "Draft: not declared" and the sentences after it up to "From the first measured session on", and add one line under "What was done before this draft" saying how many rehearsal sessions were spent in all (7 in the first rehearsal and those of every later one) and that they are not part of the stage. Change nothing else. Then:

```sh
git checkout -b grok/t13
git add benchmarks/longhaul/RUNNING.md
git commit -m "Long-history benchmark: declare stage T13 (grok <version>, model <model>)"
git rev-parse HEAD > "$T13/GO-T13"
.venv/bin/python tools/local_ci.py --revision "$(cat "$T13/GO-T13")" --output tmp/local-job-t13 --postgres-bin <postgresql bin>
git diff --stat origin/main "$(cat "$T13/GO-T13")"  # only benchmarks/longhaul/RUNNING.md
git status --short                                  # empty: `run --go` refuses a tree with changes
```

The clean-checkout job must pass before step 5. If it fails, stop and report. If this machine has no PostgreSQL 16 binaries, the job cannot run here: instead check that the go-ahead commit differs from the `main` it was branched from only in `benchmarks/longhaul/RUNNING.md` (the `git diff --stat` line above; that `main` commit passed the job before it was merged), run `$PY tools/check_docs.py` and `$PY -m unittest discover -s tests -p 'test_longhaul_*.py'`, and say in the record which check was used.

## 5. The measured run

```sh
t13() { : "${PY:?}" "${T13:?}" "${W:?}" "${AGENT:?}"
  xargs -P 4 -L 1 sh -c 'py=$0 t=$1 w=$2 agent=$3; shift 3
  exec "$py" tools/longhaul_benchmark.py run "$@" --long-sessions 70 --generator 3 --content conversation \
  --results "$t/results" --work "$w" --ledger "$t/ledger.jsonl" \
  --call-cap 189 --go "$t/GO-T13" --timeout 900 --agent "$agent"' \
  "$PY" "$T13" "$W" "$AGENT" >> "$T13/driver.out" 2>> "$T13/driver.err"; }

head -n 12 "$T13/runs.txt" | t13                      # the first wave
$PY tools/longhaul_benchmark.py grokcheck --results "$T13/results"
```

Use `--call-cap 152` if `off` was dropped. **Read the first wave for harness faults only**, by the declaration's list (one version, model and permission mode, no stream problem, the memory tools listed and the hooks run in `memoryking`, no tool call refused, no session ended by a refusal or interrupted, no run ended before its first model event, and the reach audit empty or explained as in step 3). Do not look at who passed. If a check fails, stop: the stage is declared again after the fix, on the same stores, with these 12 runs listed as spent.

Then the rest; the same line resumes after any stop:

```sh
t13 < "$T13/runs.txt"                                 # finished runs are skipped
grep -c '"run_start"' "$T13/ledger.jsonl"; grep -c '"run_end"' "$T13/ledger.jsonl"
```

**After an interruption** (the machine slept, the session ended, `xargs` stopped):

- Run the same `t13 < "$T13/runs.txt"` line again. Finished runs are skipped.
- A run announced in the ledger with no end is refused, never started again unseen: its session may have been paid for. List such runs with `driver.err`. Each may be run once more as repetition 2 from the reserve (`sed 's/--rep 1/--rep 2/'` on its line), and the record lists it as lost.
- `run` exiting 255 means a stream the parser was not written for: `xargs` stops. Do not resume. Read that run's raw stream, report it, and stop the stage; the parser is fixed and tested offline and the stage is declared again.
- **The account's usage limit:** a session refused for it is a harness fault. Wait until the limit resets, then resume; the refused run is run again as repetition 2 from the reserve.
- Never raise `--call-cap` and never delete or edit the ledger.

## 6. Results

When every line has ended (or the cap is reached):

```sh
r() { $PY tools/longhaul_benchmark.py report --results "$T13/results" --pair-by instance --arms memoryking,log "$@"; }
r --size 200 > "$T13/report-200.txt"; r --size 2000 > "$T13/report-2000.txt"; r > "$T13/report-all.txt"
r --size 200 --json > "$T13/report-200.json"; r --size 2000 --json > "$T13/report-2000.json"; r --json > "$T13/report-all.json"
$PY tools/longhaul_benchmark.py report --results "$T13/results" --pair-by instance --size 200 > "$T13/report-200-with-off.txt"
```

Then the audit (stage T13, "The audit"), from the raw streams and transcripts: list every run `grokcheck` names in a `reach audit` line, with what its commands were; classify every failed run and every passed run in which a needed fact was not shown as H, P or A (a run whose reach audit shows it read another run's files or a seeded store, and a session ended by a refusal or interrupted, are class H); list the exclusions with their reasons in a file and run the three reports again with `--exclude`. Apply Holm to the three p values by hand and show the arithmetic.

Write the record `benchmarks/longhaul/results/<date>-t13-grok-<commit>.md` in the shape of the [stage T11 record](results/2026-12-08-t11-line-search-0ad7ba5.md): the declaration's commit, `grok` version, model, permission mode (`approve`) and sign-in kind; the rehearsal sessions spent; the seeding table; pass counts with Wilson intervals; the three comparisons as declared and without class H; the evidence and tool-use tables; tokens, seconds and cost as Grok Build reported them (absent where it did not); the audit; what the result is taken to mean, by the declaration's rules; and the design's limits. No path of this machine, no model output beyond short quotes the audit needs, no credential.

Check and copy what comes back, then push:

```sh
$PY tools/longhaul_benchmark.py grokcheck --results "$T13/results" --records    # exit 0: no path, no long text (the reach audit's samples are exempt: they stay here and are never quoted)
D=benchmarks/longhaul/results/<date>-t13-grok-<commit>
mkdir -p "$D" && cp "$T13"/report-*.txt "$T13"/report-*.json "$D/"
grep -rn -e "$HOME" -e "$W" -e "$T13" "$D" "$D.md"                                  # prints nothing
git add "$D" "$D.md"
git commit -m "Long-history benchmark: the record of stage T13"
git push -u origin grok/t13
```

Then name the record at the end of stage T13 in RUNNING.md in a last commit, push, and open a pull request from `grok/t13` to `main` for review, saying what ran, the counts and the limits. Delete the work directory and, once the pull request is reviewed, the seeded stores.
