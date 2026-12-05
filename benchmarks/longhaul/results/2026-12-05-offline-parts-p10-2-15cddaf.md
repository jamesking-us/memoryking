# The long-history test on the store the hooks now produce, roadmap item P10-2 (offline, scripted readers, no agent)

**What this is.** The offline measures of [P2-11](2026-11-22-offline-hook-p2-11.md) and [P2-13](2026-11-22-offline-retrieval-p2-13.md) (scripted readers on seeded T1 and T2 histories, no agent and no model call of any kind) repeated on the two shapes the save hooks have produced: until 0.4.0 a session was two records (the newest 16,384 characters of the conversation, and the user's own turns); since 0.5.0 it is the whole conversation in parts of about 2,048 characters, plus the user's turns. It says what was put in front of a model, not whether a real agent would have used it, and it is not evidence of real-task quality or of any change in an agent's pass rate. The real-agent run at 2,000 sessions is not part of this item and has not been made (see the last section). Histories are generated and seeded as the benchmark does it (`tools/longhaul_benchmark.py seed`, through the hook path); the readers are `tools/longhaul_benchmark.py hookprobe` (T1) and `benchmarks/longhaul/preflight.py` (T2), and the pool diagnostic is `benchmarks/longhaul/poolprobe.py` and a variant of it that also counts sessions in the pool. Nothing in the product was changed by this item: the code measured is the checkout at `ba9b917` (0.5.0 and the roadmap), with the benchmark's two new options (commit `15cddaf`).

**The finding that shapes the whole record.** The benchmark's own sessions are six turns and about 400 characters (the longest of 2,000 is 628). The save hook stores such a session as **one part** whatever the shape, so on the histories every earlier record was measured on, the two shapes store the same text and every measure below is **identical** (the three columns of the first table are equal cell for cell). The risk the roadmap names (many small parts of the same sessions filling the candidate window and the items shown) cannot occur there. To test it at all, `--long-sessions N` was added to the generator: every session gets N more exchanges of plain work on its own subject (a request, an opening reply, a tool result, a report, a closing and a last reply, as the generator writes them, **no fact in any of them**), the session's original turns standing at a random place among them. With N = 70 a session is about 14,000 characters of conversation, which the 0.5.0 hook keeps in 7 to 8 parts (9.5 parts a session counting the whole history, 19,014 parts and 21,014 records at 2,000 sessions on seed 1) and the 0.4.0 hook in one record of the whole session plus the user's turns (4,000 records). The facts, their sessions, the tasks and the distractors are those of the default history; only the filler is added, from a random stream of its own (the default history is byte for byte what it was, a test pins its digest). It is a synthetic stand-in for long real sessions, denser in same-subject text than a real session is; it is described here, not claimed to be representative.

## How each shape was seeded, and with which code

| Name | Seeded by | Retrieval and hooks measured | Short sessions | Long sessions (N = 70) |
| --- | --- | --- | --- | --- |
| **new** | this checkout's session-end hook (`ingest = "hook"`: `host_hooks.save` on a Claude Code transcript of each session, the benchmark's default) | this checkout | one part and the user's turns | 7 to 8 parts and the user's turns |
| **0.4.0** (the earlier shape, as released) | the released package 0.4.0 in its own virtual environment (`/tmp/mk-lh-memoryking-0.4.0`, built by `tools/install_systems.py`), the same harness code run by that interpreter | 0.4.0's own retrieval, hooks and `memoryking-hook` command | one record and the user's turns | one record of the whole session, and the user's turns |
| **tail** (a control) | this checkout, `--ingest hooktail`: the 0.4.0 shape (the newest 16,384 characters, the user's turns) written with this checkout's own readers | this checkout | as 0.4.0 | as 0.4.0 |

The control separates the shape from the code: **new** and **tail** differ only in what the hook stored; **new** and **0.4.0** differ also in the retrieval (P9 changed passage selection and quoting after 0.4.0). Lexical search only (no embedding model, as P2-11 and P2-13). Each store is seeded under a clock moved to each session's start. The released 0.4.0 was used rather than a worktree at its tag because the benchmark's `memoryking_040` arm already runs it that way and the environment existed; `--version` and the imported package path were checked (0.4.0 under `/tmp/mk-lh-memoryking-0.4.0`).

**The readers**, as in the two earlier records: (a) the installed prompt hook on the task prompt with the harness's scope sentence in front, (b) the start briefing, (c) one `recall` with that prompt as the query, (d) one `recall` with the careful query, (e) the two-step reader (the hooks, then one `recall` built from the careful query and the words of the file the task names; then the next page, offset 32). A needle is *carried* when its own sentence is in the text.

**Data discipline.** Settings were to be chosen on development seeds 1 to 5 (T1: 12 tasks, 24 needles a seed and size, 120 on five seeds; T2: 8 tasks a seed, 40 on five). No product setting was changed, so nothing was chosen or tuned; the two session lengths (the default and N = 70) were fixed before any result was read. Seeds 7, 11, 12, 13, 14, 16, 17 and 18 were not used. **Seed 31** (used nowhere before in the repository) was generated, seeded and scored once, after all development runs, for the unchanged code.

## Needles carried, short sessions (the shapes store the same text)

T1, development seeds 1 to 5, needles carried of 120 (identical for new, tail and 0.4.0 at every seed):

| Size | prompt hook | start briefing | `recall`, whole prompt | `recall`, careful query | two-step, after step two | after the next page |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 200 sessions | 119 | 0 | 119 | 120 | 120 | 120 |
| 2,000 sessions | 89 (20, 21, 15, 15, 18 by seed) | 0 | 79 | 81 | 102 | 113 |

(P2-13's record, at the commit before the later phases: 83, 76, 81, 106 and 115 at 2,000 sessions. The code has moved since: the hook and the plain recall carry 6 and 3 more, the two-step reader 4 and 2 fewer.) T2, 8 tasks on each of five seeds, 40 tasks, at 2,000 sessions: the current value is shown by the prompt hook in 38 of 40 (first in 34; not shown in 2) and by `recall` with the task prompt in 40 of 40 (first in 32), the same for new and 0.4.0; at 200 sessions 37 and 40 of 40.

## Needles carried, long sessions (N = 70), the same histories on each shape

T1, development seeds 1 to 5, needles carried of 120:

| Size | Shape | prompt hook | `recall`, whole prompt | `recall`, careful | after step two | after the next page |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 200 | **new** | **88** | **74** | **71** | **103** | **103** |
| 200 | tail (control) | 21 | 40 | 54 | 70 | 70 |
| 200 | 0.4.0 | 21 | 35 | 53 | 68 | 68 |
| 2,000 | **new** | **68** | **44** | **30** | **74** | **75** |
| 2,000 | tail (control) | 10 | 9 | 31 | 45 | 58 |
| 2,000 | 0.4.0 | 10 | 6 | 27 | 41 | 54 |

By seed at 2,000 sessions, prompt hook / careful / after step two: new 15, 17, 11, 13, 12 / 6, 5, 7, 8, 4 / 15, 19, 12, 16, 12; tail 2, 1, 1, 3, 3 / 7, 6, 5, 7, 6 / 9, 9, 8, 8, 11; 0.4.0 2, 1, 1, 3, 3 / 7, 5, 4, 5, 6 / 8, 8, 6, 8, 11. The start briefing carried no needle in any cell.

**The new shape is not worse than the earlier shape on any measure in any of these cells, except** the careful `recall` at 2,000 sessions against the control (30 against 31 of 120; against the released 0.4.0 it is 30 against 27). Needle by needle, new against tail at 2,000 sessions: the prompt hook loses 4 needles and gains 62, the plain `recall` loses 5 and gains 40, the careful `recall` loses 12 and gains 11, the two-step reader after step two loses 14 and gains 43 and after the next page loses 16 and gains 33; at 200 sessions the plain `recall` loses 14 and gains 48 and the careful one 9 and 26. T2 at 2,000 sessions (40 tasks): the prompt hook shows the current value in 26 tasks with new (first in 23) and in 7 with 0.4.0 (first in 6); `recall` with the task prompt in 22 against 1; at 200 sessions 32 against 5 and 27 against 5.

Both earlier shapes carry fewer needles than they did on short sessions (0.4.0's prompt hook at 2,000 sessions: 89 on short sessions, 10 on long) because the whole session is one record of about 14,000 characters in which the needle's sentence is a few words, and the hook shows what its passage rule picks from it; the new shape is also lower than on short sessions (68 against 89) because a history of long sessions holds about ten times as many records about each component.

## The pool: where the new shape does lose something

The pool diagnostic, on long sessions at 2,000 sessions (the prompt hook's own query and the careful query; the pool is what the retrieval holds just before it cuts a list, at most 256 candidates, chosen newest first within each step of a search):

| | needle is a candidate (of 24 on seed 1) | of 120 on seeds 1 to 5 | candidates in the pool | different sessions among them | needle's own session's parts in the pool |
| --- | ---: | ---: | ---: | ---: | ---: |
| new, prompt hook | 18 | 88 | 254.7 | 136 | 1.2 |
| new, careful | 12 | 58 | 257 | 86 | 2.0 |
| tail, prompt hook | 23 | not run | 216 | 216 | 1.4 |
| tail, careful | 23 | not run | 241 | 241 | 1.5 |

Of the 120 needles on five seeds, the new shape's prompt hook carried 68, had 20 more among the candidates (median rank 15, none beyond 66) and did not have 32 among the candidates at all; the careful `recall` carried 30, had 28 more among the candidates (median rank 29) and did not have 62. So **the part that is lost is candidate selection**: the filler of a long session is on the session's own subject, so every part of every session about a component matches a query that names only the component, and the 256 newest matches of a step hold about 90 to 136 sessions where the earlier shape's window holds about 216 to 241 (one record a session). The earlier shape pays for its pool in the next stage (one 14,000-character record, of which the hook and the briefing can show a few passages: 2 of 24 needles carried by the hook on seed 1 with 23 of 24 among its candidates). Which part of a session holds the needle is not something the words of a query that does not name the attribute can tell, so a different order among equal matches would move needles from one place to another; no candidate or ranking rule was tried, because no measure fell below the earlier shape's (the roadmap's rule: when the new shape is not worse, document and do not tune).

## What was tried

No setting of candidate selection, spreading or packing was changed or tried. What was varied is the history, not the product: the default sessions, and N = 70 (about 14,000 characters; N = 12, 24 and 36 were generated and measured for length only, 2,700, 5,100 and 7,500 characters, and not scored). Nothing was dropped after a result was seen.

## Fresh seed 31 (scored once; the code unchanged)

T1, 24 needles, needles carried: prompt hook / `recall` whole prompt / careful / after step two / after the next page.

| Sessions | History | new | tail | 0.4.0 |
| --- | --- | --- | --- | --- |
| 200 | short | 24 / 24 / 24 / 24 / 24 | the same | the same |
| 2,000 | short | 17 / 16 / 19 / 21 / 23 | the same | the same |
| 200 | long (N = 70) | 19 / 13 / 13 / 21 / 21 | 5 / 12 / 12 / 17 / 17 | 5 / 10 / 12 / 16 / 16 |
| 2,000 | long (N = 70) | 16 / 11 / 6 / 17 / 17 | 4 / 1 / 6 / 8 / 9 | 4 / 1 / 4 / 7 / 8 |

T2 (8 tasks), the current value shown by the prompt hook, new against 0.4.0: 8 against 8 at 200 and 2,000 sessions on short sessions; on long sessions 6 against 4 at 200 and 7 against 2 at 2,000. The direction is that of the development seeds on every row; the careful `recall` at 2,000 sessions on long sessions is 6 for new and for the control, 4 for 0.4.0.

## Time and size

Per-task wall time of the installed commands on a shared four-core host (load average 1.1 to 4.6 during the runs, other jobs running; every cell is 12 tasks on each of five seeds, mean / median / slowest in seconds, and the spread of the five seeds' means). The hook figure is the whole command, interpreter start-up included; its hard deadline is 1.5 s.

| History | Shape | prompt hook | `recall`, whole prompt |
| --- | --- | --- | --- |
| 2,000, short | new | 0.406 / 0.401 / 0.521 (0.390 to 0.418) | 0.197 / 0.192 / 0.263 |
| 2,000, short | tail (same stored text) | 0.408 / 0.405 / 0.475 | 0.127 / 0.129 / 0.170 |
| 2,000, short | 0.4.0 | 0.456 / 0.402 / 1.376 (one seed 0.657 while the host was busy) | 0.228 / 0.199 / 1.298 |
| 200, short | new | 0.216 / 0.143 / 0.796 (one seed 0.496 while the host was busy) | 0.144 / 0.085 / 0.696 |
| 200, long | new | 0.787 / 0.784 / 1.038 | 0.408 / 0.411 / 0.491 |
| 200, long | tail | 0.369 / 0.347 / 0.735 | 0.476 / 0.457 / 1.019 |
| 2,000, long | new | **1.021 / 0.990 / 1.588** (0.935 to 1.168) | 0.586 / 0.566 / 0.821 |
| 2,000, long | tail | 1.399 / 1.379 / 1.741 (1.329 to 1.488) | 1.052 / 1.051 / 1.391 |
| 2,000, long | 0.4.0 | 1.432 / 1.450 / 1.708 | 1.057 / 1.046 / 1.433 |

On short sessions the shapes store the same text and cost about the same (a `recall` measured 0.07 s slower for new than for the control on identical text, which the host's load may explain; it was not investigated; the earlier records' quiet-host figures were 0.39 to 0.54 s for the hook and 0.085 s for a `recall`, so this host was busier). On long sessions the hook of the new shape at 2,000 sessions is near its deadline: 1.02 s on average and 1.59 s for the slowest of 60 runs, close to the lookup's 1.5 s deadline (a lookup not finished by then is abandoned and the prompt goes ahead without memory; start-up is about 0.15 s of every figure, so the slowest run's lookup took about 1.4 s and none of the runs can have been abandoned, which the carried counts do not contradict); the earlier shape's hook is slower still (1.4 s on average) because it reads one record of 14,000 characters for each candidate. That store is ten times larger than the benchmark's (218 MB against 15.5 MB at 2,000 sessions; 303 s against 48 s to seed, mean of five seeds; 47 s against 16 s at 200 sessions), so these are timings of a store of 21,000 records, not of the benchmark's. A history of 2,000 long sessions was not timed on a quiet host.

## What was not measured

* No agent and no model: nothing says whether an agent would use what is shown. The generator's long sessions are synthetic and denser in same-subject text than real ones; the real hooks' parts hold more varied text and tool output is not stored.
* Real sessions of intermediate lengths (2 to 6 parts) were not scored; only one session length besides the default.
* Tracks T2f, T3 and T4 on long sessions; T2 only for the prompt hook and `recall` with the task prompt and the subject (the views of the pre-flight), at 200 and 2,000 sessions.
* The pool diagnostic of the control was run on one seed (seed 1), not five.
* The context-coverage figures (`tools/context_coverage.py`: 196 / 211 / 190 of 216 on the turn shape, and the hooks-shaped figures), the stale-facts figure (0.889) and the evidence-recall gate were **not re-run for this item** because no product code, no setting and no constant changed (the `src/` tree is that of `ba9b917`); `tools/check.py`, which runs the retrieval and evidence gates, passes (below).
* Timings on a quiet host, and the time of the start briefing (it carried no needle at these sizes; its time is in the JSON, not tabulated).

## The real-agent run this item does not make

It would repeat [stage S2b](../RUNNING.md#stage-s2b-track-t1-at-2000-sessions-on-the-fixed-generator) (track T1 at 2,000 sessions, 12 tasks, one repetition each, a fresh seed) for two arms, `memoryking` at the commit and `memoryking_040`, seeded through each version's own hook: **24 real agent sessions** (2 arms x 12 tasks x 1), no model calls to seed. It needs sessions long enough to be stored in several parts, which the generator's are not unless `--long-sessions` is passed to `seed`; the run would pass the same value to both arms, and the harness's `run` and `hookprobe` need it as well. Adding the other three products of S2b would be 60 sessions. Nothing has been spent; it needs the owner's approval of a number of calls.

## Tests and checks

New tests: `tests/test_longhaul_hookprobe.py` `LongSessionTests` (the default digest is unchanged with the option at 0, every long session holds the original turns in order and is longer, the tasks and needle sentences are those of the default, the same options give the same history). The affected longhaul tests (hook probe, benchmark, pre-flight, pool probe; 99 tests) pass; `tools/check.py` (formatting, lint, types, the whole test suite, the documentation examples, the retrieval benchmark, stale-facts and evidence-recall gates, no threshold changed) passes on the commit that adds this record.
