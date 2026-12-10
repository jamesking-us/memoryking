# The prompt hook shows the lines that hold the prompt's own words, roadmap item P12-1 (offline, scripted readers, no agent)

**What this is.** A measurement of roadmap item P12-1 on seeded long histories. After its pages, the prompt hook now runs one line search (`grep`) for the prompt's own words and shows the best of its lines below the page. Every figure here is an implementation measurement: synthetic histories, scripted readers, no agent and no call to a language model or a paid provider (the context-coverage arbiter below indexes its stores with the product's local embedding model, as it always does). It says what the hook put in front of a model, not whether a model would use it, and it is not evidence of real-task quality. A stage with real agents is P12-3 and is not part of this item.

## Outcome, plainly

Kept. Below its page, the prompt hook now shows up to 1,000 tokens of lines from one line search for the prompt's own words, run after the page inside the same 1.5-second deadline. With the hook as installed on development seeds 1 to 5 it carried, of 120 needles a cell: on generator 3, **66 instead of 40** at 2,000 long sessions and 103 instead of 94 at 200; on generator 1, 77 instead of 76 at 2,000 and 115 instead of 113 at 200; on short histories 101 instead of 97 at 2,000 sessions and 120 instead of 119 at 200. One needle was lost, on generator 1 at 2,000 long sessions, where the page itself differed between the two runs under load. The cost: about 2,800 more characters a prompt at 2,000 long sessions (mean 8,614 against 5,786), and the hook's median time there rose from 1.34 s to 1.56 s as a separate process on a busy machine (its lookups never pass the 1.5-second deadline; the rest is starting Python and rendering, as in base). Timed again back to back under the same load (one-minute load 3 to 4.5), the medians were 1.58 s new against 1.56 s base as a separate process, and 1.39 s against 1.21 s in process. T2's "current value first" was not lower. Fresh seed 39, scored once at commit `505aa39`, met the rule written before it: 13 against 9 at 2,000 long sessions of generator 3 and 121 against 109 over the six cells, no cell lower. The LongMemEval context-coverage arbiter was not lower (every needed turn shown for 24.4 % of questions against 22.2 %).

## What was built

- **The search.** After the hook's pages (and only while at least 0.15 s of its 1.5-second deadline are left), one `grep` under the hook's own credential, so the same authorization, project scope, corrections screen (deleted, held, replaced and retired records), fencing of third-party text and receipt as any line search. It runs in a thread and is given up at the deadline; any failure of it leaves the page as it is.
- **The words.** Judged against the records the pages returned (up to 64), which stand for what the store holds about the prompt's subject; the store's own word counts are never shown to a reader, so they are not used. The topic is the pair of neighbouring prompt words (no function words, three letters or more) that at least half of those records hold side by side, else the single word the most of them hold. The particular words are the prompt's words that at least one of those records holds and fewer than a quarter of them, rarest first, at most 16. A word is looked for as the part it shares with its stem (`settled` as `settl`). The search asks for lines with the topic and any one particular word (`words` = the topic, `any_words` = the particular words). No topic or no particular word: no search.
- **Common words.** The line search gained `max_records` (retrieval protocol only; not offered by the tools or `memoryking grep`): when more records than that hold the words, none is read and the reply gives their number as a floor. The hook asks for 500, so a common topic costs one index lookup instead of the search's own limit (20,000 records or 2.5 s). The search also got cheaper for everyone: a line is skipped by a substring test before its patterns are tried, and a page that fits whole is rendered once instead of by halving. Its results are unchanged (`grepprobe`, below).
- **The lines shown.** Of the lines the search returns (up to 40,000 tokens), the hook takes first those that hold the most of the prompt's words (the prompt words the returned records hold), newer first among equals; a text once; none the page already shows or that repeats the prompt; each cut to 300 characters. They fill 1,000 tokens of their own (`--lines-budget`; `0` or `MEMORYKING_HOOK_LINES=off` leaves them out) and are listed newest first with their day, record id and speaker, under a heading that gives the count matched and the receipt and names `grep`. Third-party lines are left out unless `--third-party`, and then fenced and labelled.
- **Tests.** `tests/test_prompt_pages.py` (`PromptLinesTests`, `LineWordsTests`): the lines follow the page with their receipt and never repeat it; a record the reader may not read, another project's, a held, a replaced and a purged record never show a line; third-party lines are left out by default and fenced when asked; a purge of a shown record retires the hook's receipt; a search that takes 5 s does not delay the hook past its deadline, and a failing or malformed one leaves the page as it is; `--lines-budget 0`, `MEMORYKING_HOOK_LINES=off` and too little time left run no search; the lines stay within their budget. `tests/test_line_search.py`: `max_records`, a case that runs on SQLite and on PostgreSQL (the PostgreSQL run is skipped on this machine, where the tests run as root).

## How it was measured

Track T1, development seeds 1 to 5, six cells: generator 3 and generator 1 at 200 and 2,000 long sessions (`--long-sessions 70`), and short histories of 200 and 2,000 sessions. Each cell was seeded once (`tools/longhaul_benchmark.py seed`, the `memoryking` arm) and probed many times. **Base** is commit `b7c42a4` (the code before this item); **new** is commit `505aa39`. The machine was shared with other jobs throughout (load average 7 to 18 on four cores), so times are high for both.

- **Choosing the settings** used a screen in one process (the hook called directly, the variants alternating task by task on one copy of each store) with a 5-second deadline, so that the load did not decide which page arrived, and then the same with the real 1.5-second deadline.
- **The figures below** are from `hookprobe` with the hook as installed: the command `memoryking setup claude-code` writes, run as a separate process (its time includes starting Python), base and new alternating seed by seed.
- **`grepprobe`** checked that the line search's own results did not change.

## Needles carried by the hook as installed

Needles of 120 a cell (24 a seed), base against new, with the needles new gained and lost:

| Cell | base | new | gained / lost |
| --- | ---: | ---: | --- |
| generator 3, 2,000 long sessions | 40 | **66** | +26 −0 |
| generator 3, 200 long sessions | 94 | 103 | +9 −0 |
| generator 1, 2,000 long sessions | 76 | 77 | +2 −1 |
| generator 1, 200 long sessions | 113 | 115 | +2 −0 |
| short, 2,000 sessions | 97 | 101 | +4 −0 |
| short, 200 sessions | 119 | 120 | +1 −0 |
| **the six cells** | **539** | **582** | +44 −1 |

The base counts are the ones P11-5 and P11-6 recorded for the hook as kept (40, 94, 76, 113, 97, 119). The one needle lost (generator 1, 2,000 long sessions, seed 4, `t1-cache-ttl`) was on the page in base and not in new, and the two pages differ: the base run said 131 records matched, the new run 152. The page is the same code in both; which of its lookups arrive by the deadline depends on the load, which was at its highest (load average 14 to 18) during that cell.

No output was empty. The page is the same code in both; every gain is a line below it.

## The hook's time

`hookprobe`, the installed command as a separate process, 60 runs a cell, seconds:

| Cell | base median | p95 | max | new median | p95 | max | runs of 1.5 s or more, base / new |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| generator 3, 2,000 long sessions | 1.34 | 1.70 | 1.99 | 1.56 | 1.79 | 1.84 | 12 / 36 |
| generator 1, 2,000 long sessions | 1.70 | 1.91 | 1.98 | 1.78 | 1.91 | 2.00 | 48 / 58 |
| short, 2,000 sessions | 0.71 | 0.89 | 0.93 | 0.74 | 0.92 | 1.06 | 0 / 0 |
| generator 3, 200 long sessions | 1.07 | 1.37 | 1.60 | 1.15 | 1.34 | 1.40 | 2 / 0 |
| generator 1, 200 long sessions | 1.20 | 1.58 | 1.83 | 1.28 | 1.49 | 1.66 | 7 / 2 |
| short, 200 sessions | 0.34 | 0.43 | 0.49 | 0.34 | 0.49 | 0.57 | 0 / 0 |

The generator-1 cell at 2,000 long sessions was measured while the machine was busiest, and both codes are slow there.

The line search waits for the deadline when it is slow, so at 2,000 long sessions of generator 3 the hook now usually takes most of its 1.5 seconds: its median rose by about 0.2 s. The lookups never run past 1.5 s (the deadline is counted from their start); what a run shows beyond it is starting Python (about 0.2 s) and turning the replies into text. The same overrun is in base, whose second page waits for the deadline too. In process, alternating with the lines off on one store copy (generator 3, 2,000 long sessions, 60 runs each): median 1.06 s and at most 1.39 s with the lines off, median 1.32 s and at most 1.67 s with them; a smaller fetch (20,000 or 10,000 tokens instead of 40,000) did not make it faster.

The table above was not taken under one load: the base and new runs of a cell were hours apart, and the one-minute load average of the four-core machine then ranged from about 7 to 18 (read from `/proc/loadavg`, not logged run by run). So the decisive cell was timed again, back to back under the same load (a one-minute load of about 3 to 4.5). Generator 3, 2,000 long sessions, seeds 1 and 2 seeded afresh, `hookprobe` in the order base, new, new, base for each seed, the load read before and after every run:

| Run (seeds 1 and 2, 24 runs each) | one-minute load, before to after | median | p95 | max | runs of 1.5 s or more | needles carried, of 48 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| base, first | 3.54 to 4.48; 4.05 to 3.83 | 1.58 | 1.78 | 1.82 | 17 | 15 |
| new, first | 4.48 to 3.69; 3.83 to 4.03 | 1.60 | 1.74 | 1.75 | 19 | 24 |
| new, second | 3.69 to 3.41; 4.03 to 3.54 | 1.56 | 1.74 | 1.80 | 15 | 24 |
| base, second | 3.41 to 4.05; 3.54 to 3.17 | 1.43 | 1.79 | 1.82 | 11 | 15 |
| base, both (48 runs) | 3.17 to 4.48 | 1.56 | 1.79 | 1.82 | 28 | 30 of 96 |
| new, both (48 runs) | 3.17 to 4.48 | 1.58 | 1.74 | 1.80 | 34 | 48 of 96 |

Under the same load the medians differ by about 0.03 s, and the two base runs differ from each other by more (1.58 and 1.43 s). Right after, in process on the same two stores, the lines off and on alternating task by task (24 runs each, load 3.18 to 3.92, mean 3.5): median 1.21 s, p95 1.50 s and at most 1.51 s with the lines off; median 1.39 s, p95 1.61 s and at most 1.61 s with them; 15 against 27 needles carried. In process the lines cost about 0.2 s at the median; as a separate process the cost is lost in the noise of starting Python under load. The lookups are joined at the deadline; the time past 1.5 s is rendering and, for `hookprobe`, process start.

## Characters injected

Mean characters of the hook's output a run (largest in brackets):

| Cell | base | new |
| --- | ---: | ---: |
| generator 3, 2,000 long sessions | 5,786 (5,895) | 8,614 (9,236) |
| generator 1, 2,000 long sessions | 5,743 (5,893) | 7,103 (9,238) |
| short, 2,000 sessions | 5,772 (5,891) | 8,443 (9,199) |
| generator 3, 200 long sessions | 5,806 (5,894) | 7,999 (9,171) |
| generator 1, 200 long sessions | 5,191 (5,893) | 7,390 (8,959) |
| short, 200 sessions | 4,240 (5,843) | 5,446 (7,802) |

The lines add at most about 3,350 characters (1,000 tokens at three characters a token, and the heading).

## The line search itself, unchanged

`grepprobe` on the three 200-session cells, seeds 1 to 5, base against new: the same needles (`grep` 30, 23 and 120; every page 120, 118 and 120) and the same characters in total (202,213, 201,452 and 42,380); the slowest search took 0.25 s against 0.18 s with base, both on a loaded machine. It was not run at 2,000 sessions.

## T2 and the arbiter

**T2 pre-flight** (`benchmarks/longhaul/preflight.py`, the scripted readers of T2; 200 sessions, seeds 1 to 5, 40 tasks a cell, each code seeding its own store), tasks whose current value the prompt hook shows first (`current_first`), base against new: generator 3 at 200 long sessions 24 and 25; short histories of 200 sessions 36 and 37. Tasks where the hook showed nothing fell from 6 to 4 and from 1 to 0; tasks where an earlier value came first rose from 3 to 4 and from 1 to 2. The T2 cells at 2,000 sessions were not run (each code seeds its own store there).

**The arbiter, from neither generator.** `tools/context_coverage.py --form prompt-hook --unit hookproduct`, the first 12 questions of each LongMemEval development draw (seeds 1 to 5; 51 distinct questions, 45 with an answer turn), no reader and no judge, as in P11-5. The stores were seeded once and read with the lines off (base), then with them on (new). Every needed turn shown: 22.2 % for base (the P11-5 figure) and 24.4 % for new; at least one: 46.7 % and 48.9 %; lenient 33.3 % and 60.0 % for both. The hook's output grew from 2,088 to 2,134 characters on average: on haystacks of about 50 sessions the hook seldom has a crowd of records, so the search seldom finds a topic and a particular word. The hook's time there (median 155 and 102 ms) says more about the load during each run than about the code: base was read while its stores were being seeded.

The gates of `tools/check.py` (evidence recall, retrieval, stale facts) measure briefings and recall, which this item does not change; they passed in `tools/check.py` at commit `4aee257` with the rest of its steps (the whole unit suite, conformance scenarios, the docs check).

## How the settings were chosen

Simulations first, on the generator's text for generator 3 at 2,000 long sessions, seed 1 (no store): one search for each of the rarest prompt words, pairs among the rarest, the rarest word as a required anchor with the others as alternatives, and several scores for the lines (count of prompt words, a pool-based rarity weight, parts of a phrase). A single-word topic fetched far more lines (at most 319 to 431 a task) than a phrase (at most 66), and taking the newest lines without ranking them carried almost nothing. The rule above came out of that; then, on the seeded stores:

| Setting (generator 3, 2,000 long sessions, 120 needles) | 5 s screen | real deadline |
| --- | ---: | ---: |
| lines off (the page alone) | 40 | 40 |
| particular words under 40 % of the records, 1,000 tokens | 62, 61 | 59 |
| the same, 500 tokens | 51 | |
| **under a quarter**, 1,000 tokens | 67 | 65 |
| under 15 %, 1,000 tokens | 70 | 64 |
| under a quarter, fetching 20,000 tokens | | 65 |
| under a quarter, fetching 10,000 tokens | | 60 |

On the 200-session cells with the 5 s screen (120 needles each; off, 40 %, a quarter, 15 %): generator 3 94, 103, 102, 103; generator 1 113, 115, 115, 115; short 119, 120, 120, 119 (15 % lost the one needle the others' lines carried, on seed 4). A quarter was chosen: the best with the real deadline at 2,000 long sessions of generator 3, no 200-session cell worse than the page alone, and fewer characters than 40 % on short histories. The two runs of the 40 % setting with the 5 s screen differ by one needle; the variants of one run share a store copy, so the deliveries of one may count towards the salience of the next (not checked).

## The fresh-seed rule, written before the seed was scored

The code is frozen at commit `505aa39`; this paragraph is committed before the seed is scored. One fresh seed, **39** (no seed the repository's records use), is scored once with `hookprobe`, base against new, the hook as installed, in the same six cells. **The change is kept only if, on seed 39, new carries more needles than base at 2,000 long sessions of generator 3, and the six cells together are not below base.** A cell with fewer needles is reported as it is. Otherwise the product change is reverted and this record says what was measured.

## Fresh seed 39, scored once

At commit `505aa39` (the record's rule committed in `aaf376a` before scoring), base against new, `hookprobe` with the hook as installed, once. Needles of 24 a cell:

| Cell | base | new | gained / lost |
| --- | ---: | ---: | --- |
| generator 3, 2,000 long sessions | 9 | **13** | +4 −0 |
| generator 3, 200 long sessions | 20 | 23 | +3 −0 |
| generator 1, 2,000 long sessions | 15 | 17 | +2 −0 |
| generator 1, 200 long sessions | 22 | 23 | +1 −0 |
| short, 2,000 sessions | 19 | 21 | +2 −0 |
| short, 200 sessions | 24 | 24 | none |
| **the six cells** | **109** | **121** | +12 −0 |

No output was empty. The hook's time at 2,000 long sessions of generator 3, 12 runs: median 1.11 s, at most 1.40 s for base; median 1.32 s, at most 1.54 s for new (two runs of 1.5 s or more). Mean characters there 5,787 and 9,070. By the rule written before it, the change is kept. The seed is small (24 needles a cell); it agrees with the development result and adds little to it.

## Caveats

- **The benchmark's own words help.** In generators 2 and 3 the filler never names a needle's attribute words, so a prompt word that few records hold is very indicative of the needle, partly by construction. The harness's prompt also says "the conventions this team has already settled", and its needle sentences share `settl` and `team` with that line. Real histories will be less kind.
- **Many lines shown are distractors.** The search finds every line with the topic and a particular word, including the ones the generator writes to mislead ("A colleague suggested ... did not adopt"); the lines are evidence for a model to weigh, newest first, not answers.
- **Cost.** Up to 1,000 tokens more on each prompt that finds something (about 2,800 characters more on average at 2,000 long sessions), and at 2,000 long sessions the hook now usually uses most of its deadline.

## What this does not show

- Whether a real agent reads the lines or acts on them; that is for the stage of P12-3.
- Histories other than the benchmark's generators, real repositories, other languages.
- PostgreSQL: the benchmark seeds SQLite stores, and the line search's PostgreSQL cases, `max_records` among them, were skipped on this machine (tests run as root); they were not run for this item.
- A quiet machine: every time here was measured on a shared, busy one.
- The T2 cells at 2,000 sessions were not run.
