# Harness changes for a comparison on long sessions, roadmap item P11-4 (offline, scripted readers, no agent): built, measured, no stage declared

**What this is.** The audit of [stage T9](2026-12-07-t9-long-sessions-1ca718e.md) found that the harness, not the products, decided most outcomes of the other memory products on long sessions. Roadmap item P11-4 fixes each fault it named, in the harness only (no product code changed), as seven options described in the [running guide](../RUNNING.md#harness-changes-for-a-comparison-on-long-sessions-t10) (T10-1 to T10-7). This record gives what those changes do offline: the new filler's repetition and its amendment 11 check, the shapes of the Knowledge Graph Memory server 2.2.1 store and what its search returns, MemoryKing's scripted readers on the old and the new filler (this checkout and the released 0.6.0), and the baseline. Every figure here is an implementation measurement on synthetic histories (development seeds 1 to 5, track T1, sessions of about 70 exchanges): no agent ran and no model was called. It says what a product's search would put in front of a model, not what a real agent would do with it, and it is not evidence of real-task quality. **No stage is declared**: a new stage on long sessions, on new seeds, is declared after review.

**Outcome, plainly.** The new filler (generator 3) brings the share of a needle session's sentences that also occur in another session of its project from 0.96 (stage T9's filler) to 0.81 to 0.87, near the short sessions' 0.76 to 0.86, and no lengthened session of generators 2 and 3 states a task's current value as a draft, a TODO or a rejected value (generator 1: about 3,800 such lines a history at 200 sessions and 20,700 at 2,000). On the less repetitive history MemoryKing's prompt hook carries far fewer needed sentences than on stage T9's (78 of 120 instead of 110 at 200 long sessions, 38 instead of 79 at 2,000), and its lead over 0.6.0 shrinks to 4 and 5 needles (from 22 and 11): stage T9's histories flattered the P10-6 change, as its record warned. A real stage on generator 3 should expect MemoryKing to pass fewer tasks than in stage T9. For the Knowledge Graph Memory server, the rule fixed in advance chose one entity a turn (`turn`), the only shape whose limited search stays small enough for the host at 2,000 sessions; but these fixed queries found a needed sentence through that limited search for 5 of 120 needles at 200 sessions and none at 2,000, and its unlimited results are far too large for the host at 2,000. A fairer shape does not make this product's search find the fact on long histories with these queries.

Code measured: **current** is this checkout (the code of stage T9, `src/memoryking` unchanged by this item); **0.6.0** is the released package, run from its own virtual environment against the same stores (the store format has not changed since 0.6.0).

## Repetition (T10-6)

The share of a needle session's distinct sentences found in another session of the same project (`repetition`), median over the 24 needle sessions of each seed, seeds 1 to 5:

| History | 200 sessions, conversation | 2,000, conversation | 200, with tool output | 2,000, with tool output |
| --- | --- | --- | --- | --- |
| Short sessions | 0.83, 0.83, 0.86, 0.76, 0.83 | 0.86 on every seed | 0.70, 0.75, 0.76, 0.71, 0.75 | 0.80, 0.80, 0.82, 0.79, 0.81 |
| Long, generator 1 (stage T9) | 0.96 on every seed | 0.96 on every seed | 0.66, 0.65, 0.66, 0.67, 0.66 | 0.89, 0.89, 0.90, 0.89, 0.88 |
| Long, generator 2 | 0.96 on every seed | 0.96 on every seed | 0.67, 0.66, 0.66, 0.66, 0.67 | 0.88, 0.89, 0.89, 0.88, 0.88 |
| **Long, generator 3** | **0.81, 0.82, 0.84, 0.82, 0.81** | **0.87, 0.86, 0.85, 0.83, 0.84** | 0.59, 0.58, 0.62, 0.59, 0.60 | 0.80, 0.80, 0.79, 0.81, 0.80 |

The two shares of generator 3 (1.5% of conversation turns and 10% of tool results written from the session's own functions, tests, people and ticket) were set on these seeds to bring the conversation figure near the short sessions'. A long session's length is unchanged (a median of about 14,300 characters of conversation with generator 1 and 14,400 with 3; about 24,000 with tool turns).

## Amendment 11 (T10-2)

Lines of a history that state a task's current value as a draft, a TODO, a value tried and reverted or one suggested and not adopted (`gen.rejected_current`), seeds 1 to 5:

| History | 200 sessions | 2,000 sessions |
| --- | --- | --- |
| Short sessions | 0 on every seed | 0 on every seed |
| Long, generator 1 (stage T9) | 3,686, 3,726, 3,877, 3,770, 3,842 | 20,350, 21,078, 20,743, 20,313, 20,813 |
| Long, generators 2 and 3 | 0 on every seed | 0 on every seed |

## MemoryKing on the old and the new filler (`hookprobe`)

The `memoryking` arm seeded through its hooks (whole sessions, as in stage T9) on each history, then the scripted readers of `hookprobe` with this checkout and with 0.6.0 on the same store. Needles carried of 120 (24 a seed). Columns: prompt hook / start briefing / `recall` with the whole prompt / careful `recall` / two-step reader after step two / after the next page.

| History | 0.6.0 | current | gained / lost by the prompt hook (current against 0.6.0) |
| --- | --- | --- | --- |
| 200 long, generator 1 (stage T9) | 88 / 0 / 74 / 71 / 103 / 103 | 110 / 0 / 74 / 71 / 112 / 112 | +23 −1 |
| 200 long, generator 2 | 85 / 0 / 60 / 68 / 99 / 99 | 108 / 0 / 60 / 68 / 115 / 115 | +26 −3 |
| **200 long, generator 3** | 74 / 0 / 45 / 46 / 90 / 94 | **78** / 0 / 45 / 46 / **93** / **98** | +9 −5 |
| 2,000 long, generator 1 (stage T9) | 68 / 0 / 44 / 30 / 74 / 75 | 79 / 0 / 44 / 30 / 82 / 83 | +14 −3 |
| **2,000 long, generator 3** | 33 / 0 / 21 / 19 / 46 / 50 | **38** / 0 / 21 / 19 / **49** / **53** | +6 −1 |

Prompt hook by seed: at 200 sessions, generator 1 current 21, 20, 23, 24, 22 and 0.6.0 13, 17, 21, 19, 18; generator 3 current 12, 18, 20, 16, 12 and 0.6.0 11, 16, 19, 17, 11. At 2,000 sessions, generator 1 current 18, 20, 12, 15, 14 and 0.6.0 15, 17, 11, 13, 12; generator 3 current 9, 6, 8, 9, 6 and 0.6.0 7, 6, 6, 8, 6. Generator 2 was measured at 200 sessions only.

Generator 1 reproduces the [P10-6 record](2026-12-06-offline-parts-apart-p10-6-c25e463.md) cell for cell at both sizes. Generator 2 (amendment 11 alone) changes little: the prompt hook carries 108 instead of 110, and the readers that send the prompt or a careful query to `recall` lose 14 and 3. Generator 3, the filler that repeats less, is what moves the figures: needle by needle the current prompt hook gains 4 and loses 36 against generator 1 at 200 sessions, and gains 5 and loses 46 at 2,000; 0.6.0 gains 13 and loses 27, and gains 8 and loses 43. On stage T9's filler a session about a component was mostly a copy of the other sessions about it, so the part that held the needle was nearly the only one that differed; the P10-6 rule kept that part, and the rest of the briefing was near-copies that cost little. On a history that repeats as much as short sessions do, the hook has more distinct parts competing for the same budget, and the lead of the current code over 0.6.0 is 4 to 5 needles of 120 rather than 11 to 22. These are scripted readers and lexical search only.

## The Knowledge Graph Memory server's shape (T10-4)

Knowledge Graph Memory server 2.2.1 seeded with the conversation (T10-1) of generator 3, in each of the three shapes, then `kgprobe`: 52 `search_nodes` queries a seed (for each task the subject its prompt names, each word of it longer than three letters, and "settled"), each sent with no options ("unlimited") and with the product's own `limit` of 5 entities. "Taken" is a result of at most 40,000 characters (stage T9's host took 47,491 and refused 58,506 and more). A needle counts as in a result when a sentence stating its value is in it. Seeds 1 to 5, 260 queries and 120 needles a cell, except `turn` at 2,000 sessions: seed 1 only (one such store took 4,896 seconds to seed; seed 2 was stopped unfinished by the measuring job's time limit, and seeds 3 to 5 were not started).

| Size | Shape | Seeding, seconds a group | Store MB | Unlimited: median / 90th percentile / largest characters | taken | needles in a taken result | Limit 5: median / 90th percentile / largest | taken | needles in some result |
| --- | --- | --- | ---: | --- | ---: | ---: | --- | ---: | ---: |
| 200 | session | 0.4 to 0.6 | 3.8 | 827k / 1.92M / 2.18M | 0% | 0 | 112k / 114k / 115k | 0% | 34 |
| 200 | part | 0.5 to 0.9 | 4.0 | 467k / 1.03M / 2.16M | 0% | 0 | 16.2k / 20.1k / 21.1k | 100% | 11 |
| 200 | turn | 29 to 41 | 15.2 | 370k / 1.20M / 3.91M | 23% | 29 | 1.5k / 8.5k / 11.3k | 100% | 5 |
| 2,000 | session | 21 to 23 | 38.1 | 7.24M / 11.0M / 21.9M | 0% | 0 | 112k / 122k / 131k | 0% | 3 |
| 2,000 | part | 28 to 30 | 40.5 | 2.63M / 6.37M / 22.7M | 0% | 0 | 16.3k / 51.3k / 60.5k | 86% | 2 |
| 2,000 | turn | 4,896 (seed 1) | 152 | 2.08M / 6.92M / 38.6M | 0% | 0 | 1.5k / 39.8k / 51.6k | 98% | 0 |

**The rule**, written in the running guide (T10-4) after the first design was seen on seed 1 at 200 sessions and before any other seed or the 2,000-session stores were measured: the coarsest shape (session, then part, then turn) for which at least 90% of the limited results are taken at both sizes; if none, the shape with the smallest 90th percentile of unlimited results. Whether a needle is in a result does not enter it. `session` is taken in no case. `part` qualifies at 200 (100%) and fails at 2,000 (86%): a limited search that returns the project's entity also returns every relation that touches it, one for each of the 2,000 sessions. `turn` qualifies at 200 (100%) and at 2,000 (98%: 51 of 52 queries, seed 1 only; three of the taken results are 39,818 to 39,822 characters, just under the line). **Chosen: `turn`.** The choice is recorded here and in the guide, and is not to be revisited after a real run.

What this means for the product, without an agent: with the product's own limit, at 2,000 sessions no shape put a needed sentence in a result of these queries more than 3 times in 120, and `turn` none; unlimited, a result holds the needles but is at least a million characters at the median for every shape, which the host refuses (with T10-3 the agent may read the saved file, about 2 to 7 million characters at the median). At 200 sessions the `turn` shape put 29 needles in an unlimited result small enough to be taken. Searching a few words of a task's subject is what these queries are; an agent may search otherwise. A `turn` store is the slowest to seed by far: 4,896 seconds for one 2,000-session store, against about 22 for `session`.

The first design of `part` and `turn` (each piece naming the project and holding a relation to it) was measured on seed 1 at 200 sessions only: a search for a word of the project's name then returned every piece. It was replaced by the design above before the rule was applied; its figures are not in the table.

## The baseline (T10-5)

The `log` arm with the stub agent that reads memory (`MEMORYKING_STUB_READ`, no model), conversation seeding, generator 3, seed 2: 12 of 12 tasks passed at 200 long sessions and 12 of 12 at 2,000, every needed fact found by `grep` over the task project's transcripts (about 1 MB of conversation at 200 sessions and 5 MB at 2,000). This shows the files hold the facts and the stub can reach them; it says nothing about how a real agent searches them. The notes arm is refused on long sessions of generators 2 and 3 unless `--allow-notes-on-long-sessions`, because its file then holds only the newest one or two sessions of a project.

## Seeding time for a new stage

As far as it can be told without seeding a stage (this host, two jobs at a time, generator 3). `memoryking` (through its hooks, unchanged by these options): 72 to 123 seconds for the two groups at 200 sessions, 330 to 536 at 2,000. The Knowledge Graph Memory server with the conversation: about half a second a group at 200 and 21 to 23 seconds at 2,000 as `session`, 0.5 to 0.9 and 28 to 30 as `part`, 29 to 41 seconds a group at 200 and 4,896 seconds for one store (seed 1) at 2,000 as `turn` (the server reads and rewrites its whole file on every write, and a turn is many more writes into a much larger file). Basic Memory and MCP Memory Service were not seeded: stage T9's times, with the whole session, were 6,487 to 17,686 seconds a group at 200 for Basic Memory (2,000 not started) and 406 to 1,013 at 200 and about 12,900 at 2,000 for MCP Memory Service; the conversation is about 60% of a long session's text, so something like 0.6 of those times is to be expected, an estimate and not a measure. `log` and `notes` take seconds.

## What this does not show

No agent ran and no model was called. Whether the host honours the read permission for saved tool results (T10-3), and whether an agent uses it, is not shown. The products' own capture of a session (what Basic Memory or MCP Memory Service would keep if their agent wrote it) was not measured; T10-1 gives every product the same conversation instead. Basic Memory 1.0.0 and MCP Memory Service 13.0.0 were not seeded here: their seeding is the long step of a stage, and this item seeds no stage. The repetition shares were set on the development seeds they are reported on. The `turn` shape at 2,000 sessions was measured on one seed. The generated histories are synthetic.

## Commands

```
python tools/longhaul_benchmark.py repetition --track T1 --sizes 200,2000 --seeds 1,2,3,4,5 --long-sessions 70 --generator 3
python tools/longhaul_benchmark.py seed --track T1 --size 200 --group 0 --arm memoryking --seed 1 --long-sessions 70 --generator 3 --seeded STORE
python tools/longhaul_benchmark.py hookprobe --track T1 --size 200 --seed 1 --long-sessions 70 --generator 3 --seeded STORE --work WORK --json
python tools/longhaul_benchmark.py seed --track T1 --size 200 --group 0 --arm mcp_memory --seed 1 --long-sessions 70 --generator 3 --content conversation --kg-shape part --seeded STORE
python tools/longhaul_benchmark.py kgprobe --track T1 --size 200 --seed 1 --long-sessions 70 --generator 3 --seeded STORE
```

At 200 sessions each of groups 0 and 1 is seeded; at 2,000 there is one group. The 0.6.0 figures run the same `hookprobe` command from 0.6.0's own virtual environment on the same store.
