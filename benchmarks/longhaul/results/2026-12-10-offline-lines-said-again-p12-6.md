# A line said again is listed once, and the prompt hook's lines follow the subject, roadmap item P12-6 (offline, scripted readers, no agent)

**What this is.** The cause of two findings of the stage T12 audit, the change made for each, and offline measurements of it. Every figure here is an implementation measurement: synthetic histories, scripted readers, no agent and no call to a language model or a paid provider. It says what the line search and the prompt hook put in front of a model, not whether a model would use it, and it is not evidence of real-task quality. **Base** is commit `8a85c7b` (the code the stage ran); **new** is commit `4eb25ae` (its product code is that of the item's last commit, which adds a test and this record; `aca674d` was a variant tried and not kept, reverted in `76cf842`, below).

## Outcome, plainly

- **The prompt hook's lines searched for the wrong words.** Stage T12 ran every agent with the scope sentence of `run --read-saved-results`, which ends "(read only, nothing else there)". A closing sentence the history generator writes into many long sessions is "Finished for now: small cleanup in edge/limiter.py, nothing else touched." The hook chose as its topic the pair of prompt words that most of its records hold side by side, and that pair was `nothing else`: on the stage's seed 82, for 18 of the 20 tasks of tracks T1 and T2 at 200 sessions. Its line search then returned the few lines that end with that sentence, among them an old value, and not the current one. Neither the 500-record cap, the token budget nor the order of the lines was the cause: in every case measured, a needed line the search returned was shown.
- **The line search's first page filled with one repeated request.** The generator's user turns repeat a few requests ("Please review the edge rate limiter before the end of the week.") in most sessions. In the stage's store, a search for `edge rate limiter` matched 987 lines, of which 19 are different; its first page held 275 lines and 7 different texts, and the needed line was on a later page.
- **Kept.** The hook's topic is now the pair the records hold in the most different sentences, and never a pair they hold in one repeated sentence alone. The line search lists a line said word for word more than once once, at its newest copy, with how many times and the day it was first said. On development seeds 1 to 5, with the scope sentence of a plain `run`, the hook carried what base carried at 200 sessions (103, 115 and 120 of 120 needles) and 67 instead of 65 at 2,000 long sessions; with the stage's scope sentence it carried 98 instead of 69 and 106 instead of 90 at 200 long sessions and 43 instead of 24 at 2,000, losing 2 needles in all against 68 gained. A scripted reader's first page of `grep` carried 120 instead of 30 needles of 120 (generator 3) and 118 instead of 23 (generator 1), at about a quarter of the characters, and every needle the search can reach at all was still reached.

## The two runs, reproduced

The seeded store the runs used (stage T12, seed 82, track T2, 200 sessions, 70 exchanges added to each, generator 3, group 1) was copied and opened with each code; the hook was called in process with the stage's prompt (its scope sentence and the task) and a 5-second deadline, and `grep` with the words the agents asked for. The base hook output was 7,211 characters for `t2-rate-limit`, the length the run record gives for the hook in the run.

`T2-200-L70g3-s82-t2-rate-limit-memoryking-r1` (the run used 7, superseded; the current value is 12):

| | base | new |
| --- | --- | --- |
| Hook: topic of its line search | `nothing else` | `rate limiter` |
| Hook: lines matched, shown | 4, 4 | 13, 13 |
| Hook: "settled on 12 ... replacing 7" shown | no | yes |
| `grep edge rate limiter` (8,000 tokens): lines listed on page one / matched | 275 / 987 | 19 / 19 (968 copies counted on them) |
| page one: different texts | 7 | 19 |
| page one: both needed sentences | no | yes |
| characters of the reply | 23,828 | 4,775 |

`T2-200-L70g3-s82-t2-trace-header-memoryking-r1` (the run missed the client header):

| | base | new |
| --- | --- | --- |
| Hook: topic of its line search | `nothing else` | `request headers` |
| Hook: lines matched, shown | 3, 2 | 15, 12 |
| Hook: the X-Gwc-Client sentence shown | no | yes |
| `grep header gateway` (4,000 tokens): lines listed on page one / matched | 122 / 1,203 | 26 / 26 (1,177 copies counted on them) |
| page one: different texts | 8 | 26 |
| page one: both needed sentences | no | yes |

In the runs the first `grep` reply showed 329 and 159 lines; the reproduction, through the hooks' own call rather than the agent's MCP bridge, fitted 275 and 122 to the same budgets. The counts matched are the same.

## The stage's seed, every task at 200 sessions (diagnosis, not a score)

The same reproduction for every task of tracks T1 and T2 at 200 sessions of seed 82 (the stage's stores, copied), with the stage's scope sentence: for each needle, whether the hook's line search returned a line holding its sentence and whether the hook showed it.

| Groups | needles | returned by the search, base / new | shown, base / new | returned and not shown |
| --- | ---: | ---: | ---: | ---: |
| T1, groups 0 and 1 | 24 | 5 / 19 | 5 / 19 | none |
| T2, groups 0 and 1 | 16 | 2 / 14 | 2 / 14 | none |

Base chose `nothing else` for 18 of the 20 tasks; new chose the component's name for all 20 (`orders export`, `rate limiter`, `request headers` and so on). `grepprobe` on the same stores (its reader's searches come from the task prompt alone): page one carried 24 of 24 needles instead of 5 on T1 and 16 of 16 instead of 4 on T2, at 10,876 characters instead of 40,424 and 12,618 instead of 48,317; every page together carried 24 and 16 with both codes. Seed 82 is the stage's seed, read here to find the cause; the rule was not tuned on it, and these figures are not a fresh-seed score.

## Development seeds 1 to 5: the P12-1 measurement again

As in the [P12-1 record](2026-12-09-offline-hook-lines-p12-1.md): track T1, `hookprobe` with the hook as installed (a separate process, the real 1.5-second deadline), each cell seeded once a seed and probed with base and new alternately. "Plain" puts the scope sentence of a plain `run` in front of the prompt, as P12-1 did; "stage" puts the sentence of `run --read-saved-results`, as stage T12 did (`hookprobe --read-saved-results`). Needles of 120 a cell, with what new gained and lost:

| Cell | plain: base | new | gained / lost | stage: base | new | gained / lost |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| generator 3, 200 long sessions | 103 | 103 | none | 69 | **98** | +30 −1 |
| generator 1, 200 long sessions | 115 | 115 | none | 90 | **106** | +16 −0 |
| short, 200 sessions | 120 | 120 | none | 115 | 115 | none |
| generator 3, 2,000 long sessions | 65 | 67 | +2 −0 | 24 | **43** | +20 −1 |

The plain figures at 200 sessions are those P12-1 recorded for its new code (103, 115, 120); at 2,000 long sessions P12-1 recorded 66, and the two runs here differ by load. Two needles were lost. At 200 long sessions (stage sentence, seed 2, `t1-retention`) the topic was the same in both runs; the new run took 1.55 s and showed no lines at all, so its line search did not return by the deadline (one-minute load 1 to 7 during these runs, with other jobs on the machine). At 2,000 long sessions (stage sentence, seed 4, `t1-log-format`) the topic changed from `proxy log` to `log lines`, both names of the subject, which the records hold in more different sentences; the search matched 55 lines instead of 38, and the 11 shown held one of the two needed sentences instead of both. The ranking by different sentences changed the topic of two tasks that had no fault, `t1-log-format` (`proxy log` to `log lines`) and `t1-retry-policy` (`gateway retry` to `retry policy`), on 20 task runs over the eight cells; that loss is the only needle it changed. Mean characters of the hook a prompt rose by at most about 160 with the plain sentence (7,999 to 8,059, 7,338 to 7,431, 5,446 to 5,459, and 8,868 to 9,032 at 2,000) and by about 850 to 1,400 on long sessions with the stage's (7,067 to 7,927, 7,059 to 7,903, 7,536 to 8,929; short 5,751 to 5,763), where the lines now hold the subject. The hook's median time moved by at most 0.09 s in any cell (1.29 to 1.38 s at 2,000 with the stage's sentence), and the largest was 1.78 s against 1.72 s (the time includes starting Python; the lookups are joined at the 1.5-second deadline).

`grepprobe`, the line search's own reader, development seeds 1 to 5, needles of 120 on page one and on every page, and the characters of page one summed over the tasks:

| Cell | page one, base | new | every page, base | new | characters, base | new |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| generator 3, 200 long sessions | 30 | **120** | 120 | 120 | 202,213 | 49,041 |
| generator 1, 200 long sessions | 23 | **118** | 118 | 118 | 201,452 | 43,756 |
| short, 200 sessions | 120 | 120 | 120 | 120 | 42,380 | 40,737 |

The base figures are exactly those of the P11-6 and P12-1 records. Every page together reaches the same needles with both codes: collapsing repeated lines left no needle out.

## Tried and not kept

**Keep P12-1's ranking of topics and refuse only a pair held in a single sentence** (commit `aca674d`, reverted in `76cf842`). It changes nothing where no pair was a repeated sentence's: with the plain sentence it gave base's output to the character at 200 sessions (103, 115, 120 needles; mean characters equal). With the stage's sentence it carried 99 instead of 69 on generator 3 and 101 instead of 90 on generator 1, against 98 and 106 for the rule kept. On generator 1 the closing sentence names whichever file was touched, so the records hold `nothing else` in a few different sentences, not one, and it was still the topic of five task runs that the rule kept gets right. At 2,000 long sessions of generator 3 it carried 67 against base's 67 with the plain sentence and 44 against 25 with the stage's (+19 −0; base run again alongside it, 2 more needles than in the first base run, the difference of load), about what the rule kept carried there. A test now holds that case (`varied` in `tests/test_prompt_pages.py`).

## What was built

- **The line search.** A matching line whose text (each run of white space made one space; case and every other character kept) and speaker are those of a newer matching line, in a record of the same source, scope and labels, is left out and counted on the newer one, which gets `times` (how many lines it stands for) and `first_observed_at_ms`; `matched.identical` counts the copies left out and `matched.lines` the lines listed. The newest copy (the last of a record that holds it more than once) stays in its own record, so newest first and oldest first both hold and a line said again later stands where it was said last. The text form adds "(N times in all, first on DAY)" to the line and one sentence to the reply's last paragraph. The records of the copies are dependencies of the receipt, since the count and the first day come from them: a purge of any of them retires the page. The removal of user's-turns copies (`matched.repeats`) runs first and is unchanged.
- **The hook's topic.** Of the pairs of neighbouring prompt words that at least half of the returned records hold side by side, the one they hold in the most different sentences (then the most records, then the longest); a pair held in one sentence alone is never the topic; a single word, when no pair qualifies, is chosen the same way. The particular words and the choice of lines are unchanged. Where a repeated sentence varies in one place (a file name), the subject wins as long as the records hold it in more different sentences than that sentence has forms.
- **`hookprobe --read-saved-results`**, so the offline probe can put the stage's scope sentence in front of the prompt.
- **Tests.** `tests/test_line_search.py`: 300 copies of a request and its variants (another case, another character, another speaker, white space) on SQLite (the PostgreSQL case is skipped on this machine, where tests run as root): the copies collapse to one line at the newest copy with its count and first time, every variant stays listed, the order holds both ways, the text says so, and a purge of the oldest copy retires the page. `tests/test_prompt_pages.py`: a pair held in one repeated closing sentence is not the topic, nor when that sentence names one of three files, and with no other pair a single word is.

## How it was measured

- **The two runs and seed 82**: copies of the stage's seeded stores of seed 82 (the `memoryking` arm, T1 and T2 at 200 sessions, both groups), each code in its own environment, the daemon started by the benchmark's MemoryKing adapter; the hook called in process (`host_hooks.prompt`, 5-second deadline) and the line search with the hook's own arguments; needles matched as `hookprobe` matches them.
- **Development seeds**: `tools/longhaul_benchmark.py seed` then `hookprobe` (plain, then with `--read-saved-results`) and, separately, `grepprobe` for each seed, base and new alternating, the base first on odd seeds; T1, 200 sessions with `--long-sessions 70 --generator 3` and `--generator 1` and short histories, and 2,000 long sessions of generator 3. The variant tried and not kept was measured the same way afterwards, alternating with base again; that second base run carried the same needles as the first in every 200-session cell. The machine was shared with other jobs.

## What this does not show

- Whether a real agent now answers the two tasks; no agent was run.
- Other histories than the benchmark's generators. A repeated sentence with more forms than the records have different sentences about the subject can still be chosen as the topic.
- PostgreSQL: the line search's PostgreSQL case was skipped on this machine.
- The generator-1 and short cells at 2,000 sessions, and a fresh seed: not run.
