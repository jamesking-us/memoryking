# A part of one session is not folded into a part of another, roadmap item P10-6 (offline, scripted readers, no agent): built, measured, kept

**What this is.** The second attempt at roadmap item P10-6. The first attempt spread the 256 candidates over more sessions and was not kept ([record](2026-12-05-offline-sessions-first-p10-6-2d982f6.md)). This attempt first counted, needle by needle, where the needles that *are* candidates are lost on a synthetic history of 2,000 long sessions, found that for the prompt hook most of them are folded away after ranking, changed that one step, and measured it with the same offline readers as the [P10-2 record](2026-12-05-offline-parts-p10-2-15cddaf.md) on development seeds 1 to 5 and on one fresh seed (33) scored once. Every figure here is an implementation measurement: scripted readers on seeded, synthetic histories, lexical search only, no agent and no model call of any kind. It says what was put in front of a model, not whether a real agent would use it, and it is not evidence of real-task quality.

**Outcome, plainly.** In a structured briefing (the form the prompt hook asks for) a part of one session is no longer taken to lie inside a part of another session. At 2,000 long sessions the prompt hook then carried 79 of 120 needles instead of 68 (14 gained, 3 lost), at 200 long sessions 110 instead of 88; `recall` (a text briefing) and the start briefing are unchanged in every cell, and so are the context-coverage figures and the gates. The prompt hook's lookup was not slower beyond the host's noise: paired against base its time had median ratio 1.016 at 2,000 long sessions (the spread of each code against itself is 0.54 to 1.14) and 0.98 at 2,000 short, and the stage the rule changes took about 5 ms more of a 1 s lookup. Fresh seed 33: the prompt hook carried 15 of 24 needles against 12 at 2,000 long sessions and 23 against 21 at 200, with `recall` again unchanged. **Kept.** Candidate selection, the pool and the first attempt's open question (more sessions among the candidates) are unchanged; this item does not close that.

Code measured: **base** is the checkout before the item (0.6.0, commit `393f52e`); **new** is the rule as built (commit `c25e463`). Each was run from its own exported tree and virtual environment.

## Where the needles are lost (diagnosis)

A replay of each reader's lookup on development seeds 1 to 5 at 2,000 long sessions (`--long-sessions 70`), with no deadline, kept for every needle the stage at which it left: not a candidate; a candidate folded into another item by `Retrieval._present` (`adapters/retrieval.py`, the "one answer per fact" stage); in the page but its record cut by the output budget; its record shown but the quote missing the needle's sentence; or beyond the page. The replay reproduces the P10-2 figures: prompt hook 68 shown and 87 candidates, careful `recall` 30 and 57, the two-step reader's query 33 and 71, median rank of a candidate needle 18, 23 and 24.

Needles of 120, base:

| | prompt hook | careful `recall` | two-step `recall` |
| --- | ---: | ---: | ---: |
| shown | 68 | 30 | 33 |
| candidate, not shown | **19** | 27 | 38 |
| of which folded: a part taken to lie inside a part of another session | **14** | 4 | 6 |
| of which folded: a duplicate | 0 | 2 | 2 |
| of which in the page, record cut by the budget | 3 | 7 | 13 |
| of which record shown, quote misses the needle | – | 8 | 8 |
| of which beyond the page | 2 | 6 | 9 |
| not a candidate | 31 | 61 | 47 |
| matched by no search | 2 | 2 | 2 |

For the prompt hook, 14 of the 19 candidate needles that were not shown were lost in step 2b of `_present`, which collapses an excerpt that lies inside another (`domain/duplicates.py`, `holders` and `contained`: at least 90 % of the shorter excerpt's paragraphs found word for word in the longer). In every one of those 14 cases, on all five seeds, the excerpt was a whole hook part (about 2,000 characters) holding the needle, and the excerpts it was taken to lie inside were parts of one or more *other* sessions that did not hold it: the generated sessions about one component repeat most of their text, and the paragraph that differs is the needle. At 200 long sessions the same fold took 23 of the hook's 27 candidate needles not shown. The careful and two-step queries ask for text briefings, where the needle is lost mostly elsewhere (budget, quote, page) and the fold accounts for 4 and 6. Same-session repeats above the needle in the page were few (0 to 5 a query), so the second idea of the roadmap paragraph, a session key that groups parts, was not what limited the hook on these histories.

## The rule

In `holders` (`domain/duplicates.py`) an excerpt that a save-hook key names as a part of a session (`hp-<session>-...`, matched by `domain.provenance.HOOK_PART`, together with the principal) is never taken to lie inside a part of another session. It can still lie inside a part of its own session, and a record that no session key names (the user's-turns record, whose key is hashed; a note; a part of the earlier shape) folds exactly as before, into a part or into anything else. The rule applies to structured results only (`format` other than `"text"`, the form the prompt hook asks for); a text briefing (`recall`, the session start) folds as before. When the rule acted, the trace's `one_answer_per_fact` stage counts the parts it kept apart (`parts_kept_apart`); when it did not, the receipt is as before. It is plain Python on records already read: no query, no SQL and no storage profile is involved, and authorization, scoping, history, holds and forgetting are untouched (every collapsed record was already a dependency of the receipt; now fewer are collapsed).

The rule has no numeric constant. What was chosen on the development seeds is where it applies.

## What was tried before choosing it (seeds 1 to 5, 2,000 long sessions, the replay)

Needles shown of 120:

| Variant | prompt hook | careful `recall` | two-step `recall` | note |
| --- | ---: | ---: | ---: | --- |
| base | 68 | 30 | 33 | |
| parts of different sessions never fold, every form | 79 | 25 | 34 | a text briefing spends its budget on near-copies: careful loses 5 |
| the same, and the kept-apart part's quote steered to the text it does not share | 79 | 25 | 34 | no difference; removed |
| **the same, structured results only (chosen)** | **79** | **30** | **33** | hook +14 −3; the text briefings identical to base |
| the first attempt's candidate rule (`sessions-first`, seeds 1 and 2 only) | 35 of 48 (base 32) | 13 of 48 (base 11) | | its extra candidates ranked low (median 93); not pursued |

## Needles carried (120 on seeds 1 to 5; `hookprobe`)

Columns: prompt hook / start briefing / `recall` with the whole prompt / careful `recall` / two-step reader after step two / after the next page. Each run alone on the host, base and new alternating.

| History | base | new | gained / lost (new against base) |
| --- | --- | --- | --- |
| 200 short | 119 / 0 / 119 / 120 / 120 / 120 | the same | none |
| 2,000 short | 89 / 0 / 79 / 81 / 102 / 113 | 90 / 0 / 79 / 81 / 104 / 115 | hook +2 −1, step two +2, next page +2 |
| 200 long (N = 70) | 88 / 0 / 74 / 71 / 103 / 103 | **110** / 0 / 74 / 71 / **112** / **112** | hook +23 −1, step two +9, next page +9 |
| 2,000 long (N = 70) | 68 / 0 / 44 / 30 / 74 / 75 | **79** / 0 / 44 / 30 / **82** / **83** | hook +14 −3, step two +10 −2, next page +10 −2 |

By seed at 2,000 long sessions, prompt hook / careful / after step two: base 15, 17, 11, 13, 12 / 6, 5, 7, 8, 4 / 15, 19, 12, 16, 12 (cell for cell the P10-2 figures); new 18, 20, 12, 15, 14 / the same / 18, 20, 13, 17, 14. At 2,000 short sessions the hook moved on two seeds (seed 4: 15 to 17; seed 5: 18 to 17). The base figures of every cell equal the P10-2 record's.

The earlier shape (the P10-2 "tail" control, one record of the newest 16,384 characters a session, 2,000 long sessions) has no hook-part keys, so the rule never acts on it; its replay was identical for the two codes (prompt hook 11, careful 31, two-step 39; no needle differs). The released 0.4.0 column of P10-2 is a released version, not this code, and was not run again.

## The pool at 2,000 long sessions

The rule acts after candidates are chosen and ranked, so the pool is the same by construction, and the replay confirmed it: needle a candidate 87 (prompt hook), 57 (careful), 71 (two-step) for both codes, median rank 18, 23 and 24, sessions in the pool 81.8 and 44.3 (counted by project and minute observed, against about 108.5 real sessions). What changed is what the hook shows from it: of the hook's 19 candidate needles not shown, 8 remain (6 in the page but cut by the budget, 2 beyond the page; none folded).

## A corrected fact (track T2, `preflight.py`, 40 tasks)

The current value first (shown, and before any earlier value) / the current value shown at all, of 40:

| History | reader | base | new |
| --- | --- | ---: | ---: |
| 2,000 long | prompt hook | 22 / 25 | **27 / 31** |
| | `recall`, task | 20 / 22 | 20 / 22 |
| 200 long | prompt hook | 32 / 32 | **37 / 38** |
| | `recall`, task | 26 / 27 | 26 / 27 |
| 2,000 short | prompt hook | 34 / 38 | 35 / 39 |
| | `recall`, task | 32 / 40 | 32 / 40 |
| 200 short | prompt hook | 36 / 37 | 36 / 37 |
| | `recall`, task | 38 / 40 | 38 / 40 |

The other views of the pre-flight (start briefing, `recall` with the subject, a broad `recall`) are identical for the two codes in every cell. Task by task the prompt hook lost one each at 2,000 and 200 long sessions (current value first before, earlier value first after) and at 200 long sessions showed an earlier value in one task where it showed nothing; every other change was a gain. One base lookup at 2,000 long sessions (seed 3) crossed the 1.5 s deadline and showed nothing; run once more, that lookup finished in time and showed the current value first, which makes base 23 first and 26 shown of 40 against new's 27 and 31 (the other seven tasks of that seed gave the same labels). (The P10-2 record's T2 figures at 2,000 long sessions, 26 shown and 23 first, were at 0.5.0; the base here is 0.6.0.)

## Time

**In-process A/B** on copies of the development stores at 2,000 sessions, the two codes alternating in each store and round, order swapped between rounds, caches cleared before every lookup (the prompt hook's lookup, 12 a store; seconds):

| History | rounds (lookups a code) | code | wall mean / median / p95 | CPU mean |
| --- | --- | --- | --- | ---: |
| 2,000 long | 6 (360) | base | 1.160 / 1.119 / 1.439 | 1.118 |
| | | new | 1.192 / 1.141 / 1.506 | 1.135 |
| 2,000 short | 3 (180) | base | 0.432 / 0.425 / 0.527 | 0.414 |
| | | new | 0.428 / 0.415 / 0.531 | 0.409 |

New against base, each ratio the mean of a store's 12 lookups in one round: at 2,000 long sessions the wall ratio has median 1.016 (range 0.80 to 1.66, 17 of 30 above 1), CPU 1.018 (17 of 30); round by round the medians were 0.97, 0.99, 1.05, 0.99, 1.02 and 1.03. At 2,000 short sessions wall 0.979 and CPU 0.977 (7 of 15 above 1). The noise, the same code against its own first round in each store, spans 0.69 to 1.14 for base and 0.54 to 1.13 for new at 2,000 long sessions, and 0.87 to 1.20 at 2,000 short. Lookup by lookup (the median over rounds 2 to 6 of each code), new's CPU was above base's in 39 of 60 lookups at 2,000 long sessions, median ratio 1.016: a difference of about 1 to 2 % may be there, smaller than the host's noise and smaller than the first attempt's (about 3 %, 8 of 10 above 1). Taken apart by stage on the store of seed 1 (thread CPU a lookup, two runs of each code, 12 lookups twice each): the whole server request 1,026 and 1,029 ms for base against 1,021 and 1,024 for new; the one-answer-per-fact stage (`_present`) 157 and 153 against 162 and 158; candidate selection, scoring and `holders` the same within 11 ms. The rule's own cost is therefore about 5 ms of a 1 s lookup, in the stage it changes. Without the deadline, lookups at 1.5 s or more numbered 11 (base) and 19 (new) of 360, of which 8 and 12 in the first round, which ran while other work loaded the host; in the hook runs with the deadline no output was empty.

**The whole hook command** (`hookprobe`, each run alone; seconds, mean / median / max): 2,000 long base 1.397 / 1.413 / 1.735, new 1.368 / 1.370 / 1.679; 200 long 1.113 / 1.069 / 1.605 and 1.109 / 1.100 / 1.517; 2,000 short 0.585 / 0.588 / 0.772 and 0.593 / 0.589 / 0.732; 200 short 0.217 / 0.209 / 0.380 and 0.213 / 0.214 / 0.285. No hook output was empty in any T1 run of either code. In the T2 runs the median prompt lookup was 1,268 and 1,247 ms at 2,000 long sessions, 539 and 557 ms at 2,000 short.

The host is shared and its noise is larger than a few per cent (a first batch run three at a time crossed the deadline often enough to lower base's hook from 68 to 65 and was discarded; those runs are not counted anywhere here).

## Context coverage and gates

`tools/dates_coverage.py --default-briefing` on development seeds 1 to 5 (the default briefing, text, a 12,000-character budget), identical for the two codes: turn shape, 216 of 226 questions scored, all evidence 0.907, any 0.977, strict 0.880; hooks shape (`--unit hooks --limit 12`), 45 of 51 scored, 0.889, 0.978, 0.778. Those briefings are text, where the rule does not act, so identical figures are expected; they show that nothing else moved. `tools/check.py` passes with no threshold changed (see the last section).

## Fresh seed 33 (scored once, the code frozen; 24 needles)

Seed 33 is the next number not used anywhere in the repository (the first attempt used 32; P10-2 used 31). It was generated, seeded and scored once for both codes after every development run and after the rule was fixed.

Needles carried of 24: prompt hook / start briefing / `recall` whole prompt / careful / after step two / after the next page.

| History | base | new | gained / lost |
| --- | --- | --- | --- |
| 200 short | 24 / 0 / 24 / 23 / 24 / 24 | the same | none |
| 2,000 short | 17 / 0 / 17 / 14 / 21 / 24 | the same | none |
| 200 long | 21 / 0 / 14 / 8 / 21 / 21 | **23** / 0 / 14 / 8 / **23** / **23** | hook +2, step two +2 |
| 2,000 long | 12 / 0 / 8 / 4 / 13 / 14 | **15** / 0 / 8 / 4 / **16** / **16** | hook +4 −1, step two +4 −1, next page +3 −1 |

The replay at 2,000 long sessions: the prompt hook had 16 needles among its candidates with both codes; base showed 12 and folded 4 into a part of another session, new showed 15 (one in the page cut by the budget). The careful and two-step queries were identical (shown 4 and 4; 9 and 12 candidates). The fresh seed agrees with the development seeds on every row.

## What it does not show

- An agent of any kind, or real long sessions: the long history is the P10-2 synthetic stand-in (`--long-sessions 70`), whose sessions about one component repeat most of their text by construction. Real sessions may repeat less, and then the fold this rule prevents happens less often and the rule acts less.
- Whether a model given two near-copies (now shown side by side, each by what is particular to it) reads them better than one.
- The semantic arm on long histories (`hookprobe` drives the lexical arm only).
- Candidate selection: the needles that are not candidates (31 of 120 for the prompt hook at 2,000 long sessions, 61 for the careful query) are untouched, and the careful and two-step `recall` are unchanged. The first attempt's question remains open.
- Timings on a quiet host. The A/B pairs reduce, but do not remove, the noise of a shared host.
- T2 on the fresh seed (its stores were not generated).

## Tests and checks

New tests: `tests/test_passages.py`, `RepeatSearchTests.test_a_part_of_one_session_is_never_held_by_a_part_of_another` (the domain rule) and, in `PassageCases` (run on SQLite and on PostgreSQL), a part of one session is not folded into a part of another in a structured result and the trace counts `parts_kept_apart` while a text briefing folds as before; records that no session key names fold as before; the user's turns still fold into the part that holds them and purging either record still retires the briefing. Three of these fail on base and pass with the rule. With PostgreSQL required, `tests/test_passages.py` (124 tests), `test_lexical_search.py` (37), `test_retrieval.py` (30), `test_dense_retrieval.py` (13) and `test_briefing_dates.py` (61) pass. `tools/check.py` passed every step with no threshold changed: contracts and error codes, ruff, formatting, mypy, the TypeScript build and tests, the unit tests, conformance, the documentation and examples, and the evidence-recall, retrieval-benchmark and stale-facts gates.
