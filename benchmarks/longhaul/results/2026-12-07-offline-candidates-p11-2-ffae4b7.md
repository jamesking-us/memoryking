# At most four parts of one session a search step, roadmap item P11-2 (offline, scripted readers, no agent): built, measured, not kept

**What this is.** An attempt at roadmap item P11-2: on a history of 2,000 long sessions a third of the needles the prompt hook needs are never candidates, because each step of the candidate search keeps its newest 257 matches, which there are parts of only some 60 to 90 sessions. The rule below was chosen by measurement on development seeds 1 to 5 with the long-session filler of stage T9 (generator 1), then measured again, after the [P11-4 record](2026-12-07-offline-long-sessions-generator-p11-4.md) appeared, on the less repetitive filler (generator 3), and scored once on fresh seed 34 with both. Every figure here is an implementation measurement: scripted readers (`hookprobe`) on seeded, synthetic histories, lexical search only, no agent and no model call of any kind. It says what a search put in front of a model, not whether a real agent would use it, and it is not evidence of real-task quality.

**Outcome, plainly.** On generator 1 the rule did what it was built for: at 2,000 long sessions the prompt hook carried 86 of 120 needles instead of 79 (7 gained, none lost), the two-step reader 89 instead of 82, and every other cell (short histories, 200 long sessions, `recall`, careful `recall`, the start briefing, the context-coverage figures) was unchanged or one better; the hook's lookup time was not measurably different (paired ratio 0.996 and 1.023 in two runs, inside the spread of the code against itself). On generator 3, which repeats about as much as short sessions do and is where the product is weakest, it did not help: 78 of 120 either way at 200 long sessions (5 gained, 5 lost) and **35 instead of 38 at 2,000** (2 gained, 5 lost). There the needle's session is rarely crowded out by parts of a few sessions (the pool already spans about 100 sessions), and the change in the pool reshuffles what the briefing's spreading step puts on the page. Fresh seed 34 showed no clear gain either way (its section). **Not kept**: the product code is reverted (commit after `ffae4b7`); the rule is in the history at `ffae4b7`. Where the needles are lost on generator 3 is counted below; the main cause other than candidate selection is the spreading step of the briefing, recorded as a new roadmap item.

Code measured: **base** is the product as at commit `fabfa74` (the same `src/` as `6da630d`, 0.6.0 plus P10-6), run from its own exported tree and virtual environment; **new** is commit `ffae4b7`, the rule as frozen. The harness of `fabfa74` (with `--generator`) was used for both.

## The cause of the first attempt's cost

The first attempt (`sessions-first`, [record](2026-12-05-offline-sessions-first-p10-6-2d982f6.md)) read up to 1,024 rows a step and filled the pool by session. Its pool held about 24 % more characters at 2,000 long sessions (about 863k against 698k), mostly long user's-turns records (81 a pool against 43; they average about 6,600 characters, a part about 1,900). A profile by stage (thread CPU of `_select`, `_candidates`, `_present`) showed the lookup's time follows the characters scored in `_candidates`, not the SQL. So the rule sought here had to leave the pool's size and make-up nearly as they were, and to read further only when parts of few sessions had filled a step.

## The rule (as built, not kept)

In `Retrieval._select` (`adapters/retrieval.py`), for a structured result only (any `format` but `"text"`, the form the prompt hook asks for): a session the save hooks kept in parts (a key `hp-<session>-...`, matched by `domain.provenance.HOOK_PART`, together with the principal) gives at most `SESSION_PARTS` = 4 of the anchors' 128 places and at most 4 records to each step of the search; a step whose 257-row window such parts filled reads on, newest first, up to `SESSION_READ` = 1,024 rows, for records of other sessions; the parts passed over fill whatever places are left at the end, so a history whose window has room for every match keeps every record it held. Where no session has more than four matching parts in a step, every query, limit and candidate is exactly as before. Records no session key names (the user's-turns record, notes) count as before. Portable SQL (the same statement with a larger `LIMIT`); authorization, scoping, history and forgetting untouched (every row still comes through the same filtered query). Seven tests in `tests/test_lexical_search.py` (three fail on base), run on SQLite and on PostgreSQL.

## What was tried before choosing it (seeds 1 to 5, 2,000 long sessions, generator 1)

From replays of each reader's lookup (no deadline) and simulations on their recorded step lists. Needles of 120 among the candidates / shown by the prompt hook:

| Variant | candidates | shown | note |
| --- | ---: | ---: | --- |
| base | 87 | 77 | pool 694k characters, 42.7 user's-turns records, parts of 93 sessions |
| first part of every session first, 1,024 rows (the first attempt) | 101 | | pool 863k characters: the cost |
| a cap for the whole pool | | | the anchors used up a session's places; needle parts dropped |
| a cap a step without filling the places left | | | lost needles at 200 long sessions (careful and two-step) |
| caps on the anchors only | 94 | | careful pool 58 |
| cap 3 a step, every form | 95 | 85 | text `recall` lost: whole prompt 44 → 40, careful at 200 long 71 → 68 |
| cap 3 a step, structured only | 95 | 85 | lookup about 3.3 % slower (paired, 240 pairs), +20 to 30 ms in `_candidates` |
| **cap 4 a step, structured only (chosen)** | **92** | **86** | **+9 −0; pool 704k, 46.5 user's-turns records, 106 sessions** |
| cap 5 a step, structured only | 89 | 83 | |

## Needles carried, generator 1 (120 on seeds 1 to 5; `hookprobe`)

Columns: prompt hook / start briefing / `recall` with the whole prompt / careful `recall` / two-step reader after step two / after the next page.

| History | base | new | gained / lost |
| --- | --- | --- | --- |
| 200 short | 119 / 0 / 119 / 120 / 120 / 120 | the same | none |
| 2,000 short | 90 / 0 / 79 / 81 / 104 / 115 | the same | none |
| 200 long (N = 70) | 110 / 0 / 74 / 71 / 112 / 112 | 111 / 0 / 74 / 71 / 112 / 112 | hook +1 |
| 2,000 long (N = 70) | 79 / 0 / 44 / 30 / 82 / 83 | **86** / 0 / 44 / 30 / **89** / **90** | hook +7 −0, step two +7, next page +7 |

Base reproduces the [P10-6 record](2026-12-06-offline-parts-apart-p10-6-c25e463.md) cell for cell. By seed at 2,000 long sessions, prompt hook: base 18, 20, 12, 15, 14; new 19, 20, 13, 19, 15.

## Needles carried, generator 3 (120 on seeds 1 to 5; `hookprobe`)

| History | base | new | gained / lost |
| --- | --- | --- | --- |
| 200 long, generator 3 | 78 / 0 / 45 / 46 / 93 / 98 | 78 / 0 / 45 / 46 / 94 / 98 | hook +5 −5, step two +4 −3, next page +3 −3 |
| 2,000 long, generator 3 | 38 / 0 / 21 / 19 / 49 / 53 | **35** / 0 / 21 / 19 / **46** / **51** | hook +2 −5, step two +1 −4, next page +1 −3 |

Base reproduces the P11-4 record's "current" figures. By seed, prompt hook at 2,000: base 9, 6, 8, 9, 6; new 9, 8, 5, 7, 6; at 200: base 12, 18, 20, 16, 12; new 13, 17, 17, 18, 13. The text readers are identical by construction (the rule does not act on a text result).

## Where the needles are lost on generator 3 (replay, seeds 1 to 5, base)

Each needle's holding records followed through the lookup: matched by a search; among the 256 candidates; in the ranked list; in the page `_present` returned (the hook's page is 32 items, of which the hook shows what fits its budget); folded into another item; moved behind the page by the briefing's ordering steps. The replay gives the prompt hook 38 at 2,000 and 43 of 60 at 200 (seeds 1 to 5 at 2,000; the first group of each seed at 200).

| Needles | hook, 200 (of 60) | hook, 2,000 | careful, 2,000 | two-step, 2,000 |
| --- | ---: | ---: | ---: | ---: |
| shown | 43 | 38 | 19 | 22 |
| **not a candidate** | 4 | **44** | 65 | 56 |
| candidate, not in the ranked list | 1 | 0 | 0 | 0 |
| **moved behind the page by the ordering steps** | 8 | **30** | 15 | 8 |
| ranked below the page | 0 | 0 | 8 | 9 |
| folded into another item | 0 | 0 | 4 | 4 |
| in the page, not shown (budget or quote) | 4 | 8 | 9 | 21 |

The pool at 2,000 long sessions held parts of about 100 sessions for the hook (base) and 114 with the rule; the needle was a candidate for 76 and 77 of 120. So on this history the 257-row window is not mostly filled by a few sessions, and a cap a session barely changes which needles are candidates. Following the 13 needles moved behind the page on seeds 4 and 5 through the three ordering steps of `_present` (`_diversify`, `_spread`, `_later_first`): `_diversify` moved them by 0 to 12 places and `_later_first` by none, while `_spread` moved every one of them back by 15 to 27 places (for example from 6th to 33rd and from 14th to 36th): four from inside the page of 32 to behind it, the rest from just behind the page to further back while items ranked as far down as 180th were placed on it. `_spread` gives the places of the page, among near-equal matches, to the items whose words are most new; a 2,000-character part of a generator-3 session shares most of its words with parts of other sessions about the same component, and the sentence that holds the needle is a small share of them, so the part is placed after near-equal parts that look newer. On generator 1 the near-copies were close to identical and the needle's part was the one that differed, which `_spread` favoured. The losses of the rule on generator 3 are of this kind: the needle's part stayed a candidate (pool 76 → 77) but moved between the page and behind it as the pool changed (for example from the 5th place of the page to rank 38, behind it).

Two causes remain, then, on the history the next real-agent stage will use: the needle's part is not a candidate (44 of 120 for the hook at 2,000, with the pool already spread over about 100 sessions: the newest-first window itself, not crowding by a few sessions), and `_spread` places it behind the page (30 of 120). Neither is fixed here. The second is recorded as roadmap item P11-5.

## Time (generator 1, 2,000 sessions)

**In-process A/B** of the prompt hook's lookup on copies of the development stores, the two codes alternating in each store and round, order swapped between rounds, caches cleared before every lookup; 5 seeds × 4 rounds × 12 lookups, 240 pairs a cell; seconds; the host shared with other work (load average about 2 to 5).

| History | run | base wall mean / median / p95 | new | paired wall ratio, median (above 1) | CPU ratio | store-round ratios |
| --- | --- | --- | --- | --- | --- | --- |
| 2,000 long | first | 1.119 mean | 1.118 mean | 0.996 (118 of 240) | 0.998 | 0.93 to 1.10, 8 of 20 above 1 |
| 2,000 long | second (frozen code) | 1.032 / 1.019 / 1.299 | 1.053 / 1.042 / 1.320 | 1.023 (132 of 240) | 1.022 | 0.95 to 1.12, 11 of 20 above 1 |
| 2,000 short | second | 0.373 / 0.366 / 0.483 | 0.368 / 0.362 / 0.461 | 0.989 (114 of 240) | 0.991 | 0.90 to 1.06 |
| 2,000 long | same code against itself | | | 0.991 | 0.995 | 0.92 to 1.05 |
| 2,000 short | same code against itself | | | 1.027 | 1.021 | 0.89 to 1.12 |

No lookup took 1.5 s or more and none was empty. By stage (thread CPU, seeds 1, 3 and 5, 4 rounds): `_select` 87/80/93 ms base against 88/82/98 new, `_candidates` 539/523/543 against 541/529/564, `_present` 142/140/141 against 135/134/140, whole lookup 1,001/970/1,002 against 993/964/1,030. Cap 3 had cost +20 to 31 ms in `_candidates`; cap 4 costs at most a few per cent, within the host's noise. The whole hook command in `hookprobe` (generator 3, runs not isolated from other work): 2,000 long mean 1.027 s base, 1.106 new; 200 long 0.912 and 0.968; no output empty.

## Context coverage and gates

`tools/dates_coverage.py --default-briefing --unit hooks --limit 12`, development seeds 1 to 5, base and new: identical figures (45 of 51 scored, all evidence 0.889, any 0.978, strict 0.778); only the latencies differ. Those briefings are text, where the rule does not act, and the hooks shape of that tool has no part keys, so identical figures are expected; the turn shape was not re-run for the same reason. The fresh-seed score and the reverted tree's gates are in the sections below.

## Fresh seed 34 (scored once, the code frozen at `ffae4b7`; 24 needles)

Seed 34 is not used anywhere else in the repository (seeds 41 to 43 and 61 to 63 are reserved for real-agent stages). It was generated, seeded and scored once for both codes after the code was frozen and committed, with generator 1 and generator 3.

Needles carried of 24: prompt hook / start briefing / `recall` whole prompt / careful / after step two / after the next page.

| History | base | new | gained / lost |
| --- | --- | --- | --- |
| 200 short | 24 / 0 / 24 / 24 / 24 / 24 | the same | none |
| 2,000 short | 20 / 0 / 19 / 15 / 23 / 23 | the same | none |
| 200 long, generator 1 | 21 / 0 / 13 / 15 / 24 / 24 | 22 / 0 / 13 / 15 / 24 / 24 | hook +1 |
| 2,000 long, generator 1 | 21 / 0 / 8 / 4 / 21 / 21 | 20 / 0 / 8 / 4 / 20 / 20 | hook −1, step two −1, next page −1 |
| 200 long, generator 3 | 19 / 0 / 13 / 7 / 21 / 22 | 20 / 0 / 13 / 7 / 20 / 21 | hook +2 −1, step two −1, next page −1 |
| 2,000 long, generator 3 | 6 / 0 / 4 / 6 / 8 / 11 | 8 / 0 / 4 / 6 / 9 / 11 | hook +2, step two +1 |

No hook output was empty in any run of either code (the host was shared with other seeding jobs during these runs). The fresh seed does not repeat the development seeds' gain at 2,000 long sessions of generator 1 (one needle fewer), and at 2,000 of generator 3 it shows two more where the development seeds showed three fewer: on both generators the change moves a few needles either way, with no clear gain. That, with the development seeds' loss on generator 3, is why it is not kept.

## What it does not show

- An agent of any kind, or real long sessions: both fillers are synthetic. Generator 1 repeats far more than real sessions are likely to; generator 3 was tuned to repeat as much as the benchmark's short sessions.
- Track T2 (a corrected fact) was not run for this attempt.
- The semantic arm (`hookprobe` drives the lexical arm only).
- Timings on a quiet host.
- Whether a cap of another kind (by score rather than by recency) would reach the needles that are not candidates on generator 3.

## Tests and checks

The seven new tests passed on SQLite and on PostgreSQL (51 tests in `tests/test_lexical_search.py`; also `test_passages.py` 138, `test_retrieval.py` 30, `test_dense_retrieval.py` 13, `test_briefing_dates.py` 75, the long-history tests 287 and `test_host_hooks.py` 16), with `ruff` and `mypy` clean, at `ffae4b7`. They were removed with the rule. The PostgreSQL server ran from the packaged PostgreSQL 16 under its own system user through a wrapper, since the test host's user may not run `initdb`. With the rule reverted (commit `d01f902`), `tools/check.py` passed every step with no threshold changed (contracts and error codes, ruff, formatting, mypy, the TypeScript format check and tests, the unit tests, the Windows path tests, conformance, the documentation and examples, and the evidence-recall, retrieval-benchmark and stale-facts gates); its first run failed only the TypeScript client example, because the restarted test host had lost the workspace's package links, and passed after `npm ci`.
