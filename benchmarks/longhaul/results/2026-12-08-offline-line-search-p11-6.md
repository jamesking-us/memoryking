# The store's own line search against a grep of the transcripts, roadmap item P11-6 (offline, scripted reader, no agent)

**What this is.** A measurement of roadmap item P11-6, the line search (`grep` in the lean tools, `memory_grep` in the full catalog, `memoryking grep` on the command line), on seeded long histories. Every figure here is an implementation measurement: a scripted reader on synthetic histories, no agent and no model call of any kind. It says what a search put in front of a reader, not whether a real agent would ask so or use it, and it is not evidence of real-task quality. A stage with real agents comes later and is not part of this item.

## The reader's rule, fixed before any result

This section was written and committed with the reader (`benchmarks/longhaul/grepprobe.py`, `searches`) before any measurement below was run or looked at.

**Searches, from the task prompt alone.**

1. The thing the prompt says to follow (the words after "settled for", up to the full stop), a leading article dropped. A phrase of one or two words is one search; a longer one is one search for each two consecutive words ("gateway retry policy" gives "gateway retry" and "retry policy").
2. Each function name the prompt gives, read as `careful_query` reads them (a backticked call `name(`, or a backticked name with an underscore), alone and as written (`write_orders`).

Each search is one phrase that must be on the line. Nothing from the history, a needle or an answer is used.

**What the reader reads.**

- `grep`: each search through MemoryKing's line search, its first page only, at the default budget (8,000 tokens), newest first. The reader is shown the union of those pages.
- `grep, every page`: the same searches, every page read (what the search can reach at all).
- `file grep`: the same searches as a fixed-string, case-insensitive grep over the `log` arm's files of the task's project, as `--content conversation` writes them (the user's and the assistant's turns and failed tool calls: what MemoryKing's session-end hook is given to keep). The newest file first, lines in file order, `path:line` lines taken while they fit the same budget (8,000 tokens at three characters a token, 24,000 characters).
- `file grep, every line`: every matching line of the files.

A needle is carried when its sentence is in the text the reader was shown, compared on letters and digits only (`hookprobe.carried`), exactly as `hookprobe` counts the hook and `recall`.

**Beside it**, from `hookprobe` on the same seeded stores with the product as committed here: the prompt hook as installed (`hook`), one `recall` with the whole prompt (`recall_prompt`) and one with the careful query (`recall_careful`).

**Cells.** Track T1, development seeds 1 to 5, generators 1 and 3, `--long-sessions 70`, histories of 200 and 2,000 sessions. If the line search's every-page carry is below the file grep's every-line carry, that is reported as it is and the reader is not changed.

## Outcome, plainly

**Read to the end, the line search finds what `grep` over the transcripts finds; one page of it does not, and one page of it reaches about half as far back as one page of `grep` because every line the user typed is stored twice.** Reading every page, the search carried 120 of 120 needles on generator 3 at both sizes and 118 of 120 on generator 1 at both sizes, against 120 for every line of the files; the two it missed are not in the store in full (below). Reading the first page of each search only, at the same budget, it carried 5 of 120 at 2,000 long sessions on both generators, as `grep` did, and 12 and 8 of 120 at 200 long sessions, where `grep` carried 24 and 21. So the search does not match `grep` page for page; this is reported as it is, and the reader was not changed. With the same words neither reader comes near what the prompt hook already shows (40 and 76 at 2,000 long sessions): the task's own subject words match thousands of lines, newest first, and the needed sentence is old.

Code measured: the product at commit `547498a` (this branch before the merge of `main` that brought the change to `_beside` in text briefings; the `recall` columns would be measured again after it), track T1, development seeds 1 to 5, `--long-sessions 70`, generators 1 and 3, 200 and 2,000 sessions. Commands: `tools/longhaul_benchmark.py seed` (arm `memoryking`), then `hookprobe` and `grepprobe` on the same store, one cell at a time on a shared four-core machine. Nothing here used a model, an agent or the network.

## Needles carried

Needles carried of 120 a cell (60 tasks, 2 needles each), summed over seeds 1 to 5. "First page" is the reader's rule above; "every page" and "every line" are what the search and the files can reach at all.

| Cell | line search, first page | `grep` of the files, same budget | line search, every page | `grep`, every line | prompt hook | `recall`, whole prompt | `recall`, careful query |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| generator 3, 2,000 long sessions | 5 | 5 | 120 | 120 | 40 | 21 | 19 |
| generator 1, 2,000 long sessions | 5 | 5 | 118 | 120 | 76 | 44 | 30 |
| generator 3, 200 long sessions | 12 | 24 | 120 | 120 | 94 | 45 | 46 |
| generator 1, 200 long sessions | 8 | 21 | 118 | 120 | 113 | 74 | 71 |

What each reader was shown, mean characters a task: the first pages about 40,000 to 42,000 for the line search and 40,000 to 41,000 for `grep` (two to five searches a task); every page about 1.5 million at 2,000 long sessions (up to 79 pages for one search) against about 1.0 million for every line of the files; the prompt hook about 5,800; one `recall` about 17,800. The `recall` and hook columns are `hookprobe`'s `recall_prompt`, `recall_careful` and `hook` on the same stores.

The searches: 180 a cell. The function names the prompts give (`write_orders`, `round_amount`, …) matched nothing in 63 to 75 of them, since the conversation never names them; the subject phrases matched a median of about 8,000 lines at 2,000 long sessions (up to 24,314) and about 1,300 at 200.

## Why the first page reaches half as far

On every search with more than 20 matching lines the store matched between 1.14 and 2.00 times the lines `grep` found in the files, median 1.99. A diagnostic replay (seed 2, generator 1, 200 long sessions, `client settings`, every page read) counted 1,292 matching lines: 644 in conversation parts (`claude-session`, speaker user), 644 in the records of the user's turns (`user-claude`), 3 said by the assistant, 1 in a tool record; the files had 647. The save hooks keep the user's turns of a session twice: in the conversation parts and in a record of the user's own turns (which the start briefing and the preference reader use). So a page of the line search holds each user line twice and reaches half as many sessions back as a page of `grep` at the same budget. At 2,000 long sessions both readers' first pages hold only the newest few sessions, so the doubling makes no difference there (5 and 5); at 200 it does (12 against 24, 8 against 21). In the same replay the 1,292 lines held only 16 distinct texts: the filler repeats its user turns.

A fix would show a line of the user's-turns record only when no conversation part of the same session holds it, or leave those records out of the line search. It was not made: it would be a change to the product chosen after looking at these results, and it needs its own rule and a fresh seed.

## The two needles the search never finds

Both are the same needle, `t1-port-config` on generator 1 (seeds 2 and 3, at 200 and at 2,000 long sessions): "Hard requirement from the partner: prefix of the environment variable overrides of the gateway client settings = GWC_." In the replay the store holds it only as a tool record, "Quoted by the user: prefix of the environment variable overrides of the gateway client settings = GWC": the save hook moved the run of words the user's turn copied from a tool result into a `<host>-tool` record, without the sentence's opening and without the trailing underscore, and kept the rest of the turn in the part. The line search returns that line (labelled as untrusted), but it is not the needle sentence, and no reader of the store carries it: the prompt hook and every `recall` miss it too. It is a capture effect, not a search effect.

## Lookup time

**Through the socket, as the reader called it** (`hooks.grep`, the local daemon, first page, default budget), per search: at 2,000 long sessions median 0.13 s and at most 0.30 s on both generators (180 searches each); at 200 median 0.04 s, at most 0.09 s.

**In process, SQLite**, on the store of generator 3, seed 1, 2,000 long sessions (project `ledger-sync`), three runs each, the machine shared with other jobs:

| Words | seconds (three runs) | lines matched | records | candidates read | lines shown |
| --- | --- | ---: | ---: | ---: | ---: |
| `orders`, `export` (both on the line) | 0.18, 0.21, 0.18 | 11,327 | 942 | 951 | 303 |
| `orders export` (the phrase) | 0.16, 0.17, 0.20 | 11,322 | 942 | 951 | 303 |
| `the` | 0.63, 0.64, 0.82 | 66,968 | 3,512 | 3,512 | 295 |
| `delimiter` | 0.02, 0.02, 0.03 | 40 | 40 | 40 | 40 |
| `write_orders` | 0.01 | 4 | 4 | 26 | 4 |
| `Order#` | 0.02, 0.03, 0.03 | 6 | 6 | 99 | 6 |

Every one read all its candidates (`complete`), well inside the search's own limits (20,000 candidates, 2.5 s). **PostgreSQL**: the same search passes the same fifteen cases on PostgreSQL 16 (the cases run on both databases; the reference version is 18.6, which this machine does not have), but its time on a store of 2,000 long sessions was not measured: the benchmark seeds SQLite stores only.

**The prompt hook.** It now names `grep` when its page is partial, a sentence of text; it does not search lines. Its time in `hookprobe` on these stores: at 2,000 long sessions median 0.85 s and at most 1.05 s on generator 3, median 0.89 s and at most 1.12 s on generator 1; at 200 at most 1.03 s; no lookup reached its 1.5-second deadline. Its needle counts at 2,000 long sessions (40 and 76) are those P11-5 reported for the hook as kept (40 and 76).

## What this does not show

- Whether an agent would ask this way, read the lines, page on, or narrow with a word it saw; a real agent may well do better than one page of the task's subject words (as the `log` arm's agents did in stage T10 with `grep`). A stage with real agents comes later, declared on new seeds; it is not part of this item and was not run.
- The reader is one fixed rule. Other rules (the property the task needs, a word from the code, oldest first) were not tried and would give other numbers; trying them after seeing these would be tuning the reader.
- The `recall` columns were measured before the merge of the change to text briefings that `main` received meanwhile.
- PostgreSQL lookup time on a large store; `tools/local_ci.py` on a clean checkout of the final commit (see the final report of the change).
- Everything is synthetic and lexical: no agent, no model, no real task, no evidence of real-task quality.

## What follows

- The line search reaches every needle the store holds, within 0.3 s at 2,000 long sessions; whether an agent finds it in time is for the real-agent stage.
- The doubled user lines halve how far back a page reaches. That was changed after this measurement (next section).
- The save hook's moving of copied words to a tool record cut one needle out of the conversation in two seeds; it is recorded for the hook, not for this item.

## Changed after this measurement

Every figure above is from the product at commit `547498a` and stays as measured. Two things were changed afterwards, both before any stage with real agents:

- **A user's line is listed once.** A matching line of a record of the user's own turns (`user-<host>`) is left out when the same line matched as the user's in a conversation part, one copy for each conversation line, and the reply counts the copies left out (`matched.repeats`). This is not the measurement "under a rule written first and with a fresh seed" that the measurement above asked for: it was checked on one cell of the development seeds only (seed 2, generator 1, 200 long sessions, the reader unchanged). There the search `orders export` matched 1,496 lines, the number the files hold, with 1,488 copies left out (2,984 before); the first page of each search carried 6 of 24 needles, as the file grep's page did (2 before), and every page 23 of 24 as before. The other cells were not run again. The measurement on fresh seeds is the stage with real agents.
- **The lean tool takes its words as plain text**, words separated by spaces and a phrase in double quotes, after a probe with real agents on a development seed in which each session's first call, written as text where a list was asked, was refused by the host ([stage T11's declaration](../RUNNING.md#stage-t11-real-agents-at-2000-long-sessions-memoryking-with-its-line-search-against-plain-grep-and-against-060)).
- **The `memoryking` arm allows `grep`** (`benchmarks/longhaul/systems/memoryking.py`), so an agent in a stage can call it.

