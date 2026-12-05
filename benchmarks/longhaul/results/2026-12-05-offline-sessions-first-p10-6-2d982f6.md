# Candidates spread over sessions, roadmap item P10-6 (offline, scripted readers, no agent): built, measured, not kept

**What this is.** The P10-2 record found that on a synthetic history of 2,000 long sessions the needle a task needs is often not among the 256 candidates the search hands to the ranker ([P10-2 record](2026-12-05-offline-parts-p10-2-15cddaf.md)). This item located why in the code, built the smallest rule that spreads the candidates over more sessions, and measured it with the same offline readers on development seeds 1 to 5 and one fresh seed (32) scored once. Every figure here is an implementation measurement: scripted readers on seeded, synthetic histories, lexical search only, no agent and no model call of any kind. It says what was put in front of a model, not whether a real agent would use it, and it is not evidence of real-task quality.

**Outcome, plainly.** The rule helped on long histories (the prompt hook carried 75 of 120 needles against 68 at 2,000 long sessions) but it made the prompt hook's lookup slower, by about 3 % there and about 2 % on short histories where it changed no candidate at all, and on the fresh seed the prompt hook carried the same 15 of 24 needles with or without it. The task allowed no slower hook and no cost on short histories, so the product change was **reverted** (commit "Revert sessions-first candidate selection"); this record keeps the diagnosis and every figure. The product code after this item is the code before it.

Code measured: **base** is the checkout before the item (the P10-2 code, commit `5387656`); **tried** is the rule as finally built (commit `2d982f6`, on top of `774d99e`). Each was run from its own exported tree and virtual environment, so no run mixed the two.

## Where the needles are lost (diagnosis)

`Retrieval._select` in `src/memoryking/adapters/retrieval.py` (about lines 1150 to 1220 at `5387656`) chooses at most 256 candidate ids:

1. **Anchors first.** For each anchor found in the query (a file path, a function name) up to 257 matching records are read; the ids are sorted by how many anchors they name, then newest first, and at most 128 are kept.
2. **Tiered searches.** Then the conjunction of all query terms, dropping the most common one at a time down to the rarest, then single terms; each step reads `ORDER BY position DESC, id DESC LIMIT 257 + chosen`, its new ids are appended, and the steps stop once more than 256 ids are chosen.
3. The list is cut to 256 (one more marks that more matched).

Nothing in the rule knows that several records are parts of the same session. On 2,000 long sessions (7 to 8 parts each, 21,000 records a store) this has two effects, measured on every query of seeds 1 to 5 by replaying the searches step by step (the replay reproduced the real pools exactly: 87 and 57 needles of 120):

- **Prompt hook.** The prompt names files and functions, so anchors take all 128 anchor places, and they hold parts of only 13 to 15 sessions (13.9 on average). Of the 33 needles that were not candidates, 18 were lost because the window was full before their step ran, 9 were cut inside their step by newest-first order, and 6 matched no search.
- **Careful `recall`.** The first steps match 600 to 1,000 parts of 150 to 230 sessions; `LIMIT 257` newest first keeps parts of only about 60 to 90 of those sessions, and the needle stood at place 200 to 800 of its step. Of 63 needles not candidates, 61 were cut inside a step that ran, 2 matched no search.

The ranker loses some too (needle a candidate but not shown): 19 for the prompt hook, 27 for the careful query.

## The rule tried (`sessions-first-v1`)

A hook part's key (`hp-<session ident>-<start>-<fingerprint>`) names its session; a record without such a key (a note, the user's-turns record, whose key is hashed) counts as a session of its own. The tried rule:

- keeps the same steps and the same SQL (portable, both profiles), with the authorization filter before every limit as before;
- stops when the chosen ids cover more than 256 sessions (not records), or at 1,024 ids;
- reads a step again with `LIMIT 1024 + chosen` only when the step filled its limit, named hook parts, and fewer than 257 sessions are chosen, so a store without hook parts runs exactly the old queries;
- orders the result as the first part of each session in selection order, then the other parts in order, and cuts to 256;
- reports in the receipt's lexical trace (`sessions_first`: rule, sessions, sessions without the rule, parts moved out of the window) when it changed the window.

Purged and unreadable parts were never candidates (tests on SQLite and PostgreSQL pinned this: three of the four new tests failed on base and passed with the rule).

## What was tried before choosing it (seeds 1 to 5, simulated pool)

Each variant replayed on the recorded steps of every query; "in pool" is needles of 120 among the 256 candidates (prompt hook / careful `recall`).

| Variant | in pool, hook | in pool, careful | note |
| --- | ---: | ---: | --- |
| base | 87 | 57 | matches the real pool |
| sessions-first, 1 part a session before a second, up to 1,024 rows (**chosen**) | 101 | 89 | gained 15 and lost 1 (hook); gained 39, lost 7 (careful) |
| the same, up to 512 rows | 101 | 82 | |
| 2 parts a session first, 1,024 rows | 99 | 90 | |
| 2 parts, 512 rows | 99 | 82 | |
| 3 parts, 1,024 rows | 100 | 83 | |
| 3 parts, 512 rows | 100 | 81 | |
| read 257 a step only (no reading on) | 99 to 101 | 54 to 70 | careful loses |
| spread inside each step only (1, 2 or 3 parts, earlier steps counted or not) | 86 to 87 | 82 to 91 | hook not helped |
| sessions-first without extra searches (stop at 256 records) | 94 | 91 | |

The chosen variant was then made to run the old SQL unchanged on stores without hook parts (commit `2d982f6`), which changed no figure.

## Needles carried (120 on seeds 1 to 5; `hookprobe`)

Columns: prompt hook / `recall` with the whole prompt / careful `recall` / two-step reader after step two / after the next page. Start briefing 0 in every cell, both codes.

| History | base | tried | gained / lost (tried against base) |
| --- | --- | --- | --- |
| 200 short | 119 / 119 / 120 / 120 / 120 | the same | none |
| 2,000 short | 89 / 79 / 81 / 102 / 113 | the same | none |
| 200 long (N = 70) | 88 / 74 / 71 / 103 / 103 | 89 / 74 / 71 / 104 / 104 | hook +1, careful +1 -1, step two +1 |
| 2,000 long (N = 70) | 68 / 44 / 30 / 74 / 75 | **75 / 45 / 34 / 80 / 80** | hook +11 -4, prompt +4 -3, careful +6 -2, step two +12 -6, next page +11 -6 |

By seed at 2,000 long sessions: prompt hook base 15, 17, 11, 13, 12, tried 18, 17, 13, 14, 13; careful base 6, 5, 7, 8, 4, tried 8, 5, 6, 8, 7; step two base 15, 19, 12, 16, 12, tried 18, 18, 14, 15, 15. The base figures equal the P10-2 record cell for cell.

## The pool at 2,000 long sessions (`poolprobe`, seeds 1 to 5)

| | needle a candidate | shown | median rank of the needle when a candidate | sessions in the pool (parts keyed by session) |
| --- | ---: | ---: | ---: | ---: |
| base, prompt hook | 87 | 68 | 18 | 136 |
| tried, prompt hook | 101 | 75 | 19 | 210 |
| base, careful | 57 | 30 | 23 | 85 |
| tried, careful | 89 | 34 | 42 | 241 |
| base, two-step | 71 | 33 | 24 | |
| tried, two-step | 98 | 36 | 34.5 | |

(The P10-2 record counts 88 and 58 in the pool; it counted a needle whose part was the 257th id, the marker. Counted by project and minute observed, the pool reaches 81.8 against 108.5 real sessions for the hook, 44.3 against 108.8 for the careful query.) Most of the extra candidates did not reach what was shown: the ranker placed them lower (the careful query's median rank went from 23 to 42). The tried pool also held more user's-turns records (42.7 against 80.7 for the hook, 35.5 against 111 for the careful query), which are long and cost passage scoring; this is where the extra time comes from.

## Fresh seed 32 (scored once, the code frozen; 24 needles)

| History | base | tried |
| --- | --- | --- |
| 200 short | 24 / 24 / 24 / 24 / 24 | the same |
| 2,000 short | 21 / 15 / 15 / 23 / 23 | the same |
| 200 long | 14 / 10 / 15 / 19 / 19 | 14 / 11 / 14 / 19 / 19 |
| 2,000 long | 15 / 10 / 10 / 15 / 16 | 15 / 10 / 11 / 16 / 17 (hook +1 -1, prompt +2 -2, careful +2 -1, step two +1) |

Pool at 2,000 long sessions (base against tried): needle a candidate for the prompt hook 20 against 21 (shown 15 and 15), careful 14 against 17 (shown 10 and 11), two-step 16 against 18 (shown 8 and 9). The fresh seed does not confirm a gain for the prompt hook.

## A corrected fact (track T2, `preflight.py`, 40 tasks; current value first / current value shown at all)

Prompt hook and `recall` with the task, current value first (of 40), base:

| History | prompt hook | `recall`, task |
| --- | ---: | ---: |
| 200 short | 36 | 38 |
| 2,000 short | 34 | 32 |
| 200 long | 30 | 24 |
| 2,000 long | 19 | 15 |

With the tried rule every short-history T2 cell (all seven readers, both sizes) was identical to base. The long-history T2 run with the tried rule (it had finished seeds 1 and 2 and seed 3 at 200 sessions, with no summary yet) and the T2 runs on seed 32 (not started) were **stopped**, not finished, after the change had been reverted, and give no figure; the decision did not depend on them, since the rule was already slower.

## Time

In-process A/B on the same stores, the two codes alternating, caches cleared before every lookup (the prompt hook's lookup and a `recall` with the whole prompt; seconds, mean / median / p95 / max):

| History | Code | prompt hook | CPU (mean) | `recall` mean |
| --- | --- | --- | ---: | ---: |
| 2,000 long (5 seeds × 2 rounds, 120 lookups) | base | 0.865 / 0.844 / 1.051 / 1.303 | 0.829 | 0.553 |
| | tried | 0.883 / 0.880 / 1.105 / 1.215 | 0.857 | 0.597 |
| 2,000 short (5 seeds, 60 lookups) | base | 0.327 / 0.318 / 0.413 / 0.476 | 0.302 | |
| | tried | 0.341 / 0.329 / 0.427 / 0.560 | 0.310 | |

Paired by store and round, tried against base: at 2,000 long sessions the hook's wall time ratio has median 1.027 (8 of 10 above 1, range 0.90 to 1.13), CPU 1.036 (8 of 10), `recall` 1.098; at 2,000 short sessions CPU 1.021 (5 of 5 above 1), wall 1.010, `recall` 1.035. No lookup reached the 1.5 s deadline with either code. The whole `hookprobe` command (a shared host, other load) gave hook mean / median / p95 of 1.086 / 1.022 / 1.573 s for base and 1.090 / 1.097 / 1.663 and 1.009 / 1.013 / 1.448 s for two runs of the tried code: too noisy to judge 3 %, which is why the A/B above was made.

## Context coverage and gates

Hooks-shaped coverage with parts (`tools/context_coverage.py --unit parts2u --limit 20`, seeds 1 to 5, 80 questions, 73 scored), identical for the two codes: all evidence 0.904, any 0.973, strict 0.836, lenient 0.932 (the rule never acts there, the parts' keys are not hook keys). The same tool's turn shape has no hook keys either, so the tried code runs base's queries on it unchanged. The runs on the real-hook unit (`hookproduct`) and the full turn shape were **stopped**, not finished, after the change had been reverted: the base run on `hookproduct` was near its end (about 78 of 80 questions) with no summary written, and the tried-code `hookproduct` run and both turn-shape runs had not started. They give no figure; the decision did not depend on them.

`tools/check.py` passed with the rule in place (commit `774d99e`), no threshold changed; the evidence-recall, retrieval-benchmark and stale-facts gate figures were identical for the two codes except seconds. The PostgreSQL suites passed with the rule (the lexical-search tests, 45, and the PostgreSQL test files, 380). After the revert `tools/check.py` passes again (see the last section).

## Why it was not kept

- Slower: about 3 % on the prompt hook's lookup at 2,000 long sessions and about 2 % CPU on short histories, where it changed no candidate (the extra cost there is the session bookkeeping and the reading on). The task allowed no slower hook.
- The gain is modest and not confirmed: +7 hook needles of 120 on the development seeds (11 gained, 4 lost) but none on the fresh seed; most extra candidates were ranked below what is shown.
- A large part of the pool growth was user's-turns records, which the rule counts as sessions of their own because their key cannot be tied to the session they came from.

## What was not measured

- An agent of any kind, and real long sessions; the long history is the P10-2 synthetic stand-in (`--long-sessions 70`).
- The semantic arm on long histories (`hookprobe` drives the lexical arm only); no embedding run was made for the long-history tables.
- A capture-side session key for the user's-turns record (a possible follow-up: if that record named its session, a rule could keep it beside its parts instead of counting it apart).
- A rule inside the ranker instead of candidate selection, and cheaper bookkeeping that might remove the 2 % on short histories.
- Timings on a quiet host; the A/B pairs reduce, but do not remove, the noise of a shared host.
- The 78-question coverage set of the reference figures could not be reproduced exactly (`--limit` gives 77 or 80 questions); the coverage comparison uses one fixed set for both codes.

## Tests and checks

The four tests and the unit tests of the rule were removed with it. After the revert the source and test trees are identical to `5387656`, and `tools/check.py` passed every step (unit tests, conformance, docs, evidence-recall, retrieval-benchmark and stale-facts gates); its last step flagged only that these documentation files were being edited while it ran.
