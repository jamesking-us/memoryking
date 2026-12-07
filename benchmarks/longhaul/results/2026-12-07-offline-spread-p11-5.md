# The briefing's spreading step on less repetitive long sessions, roadmap items P11-5 and P11-2 (offline, scripted readers, no agent): counting only the words particular to an item, kept under a rule the reviewer changed

**What this is.** An attempt at roadmap item P11-5 and at what remained of P11-2, on the long-session filler that repeats about as much as short sessions do (generator 3, [P11-4 record](2026-12-07-offline-long-sessions-generator-p11-4.md)). The goal was more of the prompt hook's needles on generator 3 at 200 and 2,000 long sessions, with no cell of generator 1 or of short histories worse and the hook no slower. Every figure here is an implementation measurement: scripted readers on seeded, synthetic histories, lexical search only, no agent and no model call of any kind. It says what a search put in front of a model, not whether a real agent would use it, and it is not evidence of real-task quality.

**Outcome, plainly.** Kept, under a rule the reviewer changed after the development screen (its own section below). In a structured result, the form the prompt hook asks for, the briefing's spreading step (`Retrieval._spread` in `adapters/retrieval.py`) now counts as new only the words that no other item of the list holds; a text briefing is unchanged. With the hook as installed on development seeds 1 to 5 it carried, of 120 needles a cell: on generator 3, 40 instead of 37 at 2,000 long sessions and 94 instead of 78 at 200; on generator 1, 76 instead of 79 at 2,000 and 113 instead of 110 at 200; on short histories 97 instead of 90 at 2,000 sessions and 119 either way at 200. T2's current value shown first was not lower, the LongMemEval arbiter and the context-coverage figures did not change, and the paired lookup time did not measurably change. Fresh seed 38, scored once after the code was frozen at commit `3b941e6`, met the rule written before it: 30 against 29 on the two generator-3 cells together and 112 against 110 over the six cells, though at 2,000 long sessions of generator 3 the hook carried 9 against 11 there. The loss accepted is on generator 1, the filler made of near-copies, where the old rule rescued needed parts that rank very low. The candidates the hook never sees were measured and are recorded below: the parts it misses hold only the component's common words, which a portable ranking inside the current storage port cannot reach. The harness gained `preflight.py --generator` and `context_coverage.py --form prompt-hook`.

*The first outcome, under the first rule, as it was written:* No change to the product is kept. More than twenty variants of the briefing's spreading step (`Retrieval._spread` in `adapters/retrieval.py`) were measured on development seeds 1 to 5. Many carried clearly more needles on generator 3 (up to 45 of 120 instead of 34 at 2,000 long sessions, and up to 93 instead of 72 at 200), but every one of them that helped generator 3 lost needles on generator 1, where the same step rescues needed parts that rank low. The best balance, a limit of 48 near-equal items that the step may choose from, still carried 105 of 120 instead of 109 at 200 long sessions of generator 1 (107 instead of 110 with the hook's real deadline). That breaks the rule set before the work: no generator-1 or short-session cell worse. So no fresh seed was scored (none was used), and the product is as it was. The candidates the hook never sees were measured and are recorded below: the parts it misses hold only the component's common words, which a portable ranking inside the current storage port cannot reach. The harness gained one option, `preflight.py --generator`, so that the offline T2 pre-flight runs on long sessions of generator 3.

Code measured: the product as at commit `1286db1` (the same `src/` as after P11-2) for the screen; base, A and B as trees exported from commit `f6819dc` (the same `src/`) with each finalist written in, for the confirmation; B as frozen at commit `3b941e6` for the fresh seed. Variants were applied in process, one lookup at a time and alternating task by task, by a diagnostic script outside the repository.

## The rule decided before any fresh seed

A variant would be kept only if all of these held on development seeds 1 to 5:

- the prompt hook carries more needles on generator 3 at both 200 and 2,000 long sessions;
- no cell of the P11-2 tables is worse on generator 1 (200 and 2,000 long sessions) or on short histories (200 and 2,000);
- the hook is not measurably slower (paired, in process, counting lookups of 1.5 s or more and empty outputs);
- the context-coverage figures and the `tools/check.py` gates are not worse, with no threshold changed.

Only then would its code be frozen and committed and one fresh seed (not 34, 41 to 43, 61 to 63 or any seed the repository uses) scored once on both generators; a result on that seed with fewer needles than the base on either generator would have meant not keeping it. No variant passed the first two conditions, so the later steps were not reached.

## The rule changed by the reviewer after the development screen

**The first rule above was changed by the reviewer after reading the development screen below, and the new rule was fixed before any of the measurements that follow it (the section "Confirmation with the hook as installed").** The reviewer's reasons, in short: the clause "no generator-1 cell worse" protects the spreading step's rescue of needed parts ranked as low as 146th of 149, which happens because on generator 1 every other item is a near-copy (that filler repeats 0.96 of its sentences, and the stage T9 audit found it faulty); on generator 3 the same step puts items ranked 88th to 196th on the page ahead of a needed part ranked 22nd. A step that spreads near-equal items and overrides the ranking by a hundred places is wrong on first principles (such steps usually reorder within the first few), so a small, stated loss on generator 1 is accepted for a clear gain elsewhere, unless evidence that comes from neither generator speaks against it.

Two finalists only, no further variants: **A**, the choice among the first 48 near-equal items left; **B**, only words that no other item of the pool holds count as new.

**The new rule.** Measured on development seeds 1 to 5 with the prompt hook as installed (its real deadline, two pages when time allows), base, A and B, in six cells: generator 3 at 200 and 2,000 long sessions, generator 1 at 200 and 2,000 long sessions, short histories of 200 and 2,000 sessions; plus the T2 pre-flight (`preflight.py`) on generator 3 and on short histories, counting the tasks whose current value the prompt hook shows first; plus an arbiter from neither generator if the repository can measure one offline. A finalist qualifies if:

- both generator-3 cells are better than base;
- neither short cell is worse;
- no generator-1 cell is worse by more than 5 of 120;
- T2's "current value first" count is not lower in any cell;
- the arbiter's all-evidence coverage is not lower (if the arbiter exists).

If both qualify, the one with the larger sum over the six cells is chosen, A on a tie. If neither qualifies, nothing is kept. The one chosen is then built in `adapters/retrieval.py` with tests, timed against base (paired, in process, lookups of 1.5 s or more and empty outputs counted), checked with `tools/check.py` with no threshold changed, frozen and committed; and a fresh-seed rule is written here before one fresh seed is scored once.

## Confirmation with the hook as installed

Base, A and B on development seeds 1 to 5, the stores seeded again for this confirmation (generator 3 and generator 1, the same seeds and settings as the screen). The prompt hook as installed: its real deadline of 1.5 s and its second page when time allows, the three codes alternating task by task in one process on one copy of each store. Needles carried, of 120 a cell, with gained / lost against base:

| Cell | base | A (first 48) | B (particular words) |
| --- | ---: | ---: | ---: |
| generator 3, 2,000 long sessions | 37 | 42 (+6 −1) | 40 (+11 −8) |
| generator 3, 200 long sessions | 78 | 81 (+5 −2) | **94 (+20 −4)** |
| generator 1, 2,000 long sessions | 79 | 79 (+1 −1) | 76 (+1 −4) |
| generator 1, 200 long sessions | 110 | 107 (+1 −4) | 113 (+3 −0) |
| short, 2,000 sessions | 90 | 92 (+7 −5) | 97 (+9 −2) |
| short, 200 sessions | 119 | 119 | 119 |
| **sum of the six cells** | **513** | **520** | **539** |

No output was empty. Lookups of 1.5 s or more, of 30 a code at 2,000 long sessions of generator 3: 18 (base), 19 (A), 12 (B); of 60 at 200: 0, 1, 2; generator 1 at 2,000 long sessions: 3, 3, 1; none in the other cells. The machine was shared with another job using all four cores throughout (load average about 11), so these counts show the load more than the code; the paired timing below is the measure of cost.

**T2 pre-flight** (`preflight.py`, the scripted readers of T2; 200 sessions, seeds 1 to 5, 40 tasks a cell; each code seeded its own store): tasks whose current value the prompt hook shows first, `current_first`:

| Cell | base | A | B |
| --- | ---: | ---: | ---: |
| generator 3, 200 long sessions | 21 | 22 | 24 |
| short, 200 sessions | 36 | 36 | 36 |

(With the tasks that show only the current value added: 25, 25 and 26 on generator 3; 36 each on short histories.) The T2 cells at 2,000 sessions were not run: each code seeds its own store there, about 1,000 seconds a seed on this machine.

**The arbiter, from neither generator.** `tools/context_coverage.py` gained an option, `--form prompt-hook`, that measures what the installed prompt hook shows for a LongMemEval question (its structured briefing as numbered snippets, with a 30-second deadline so that the figure does not depend on the load) instead of a text briefing; a test checks that it calls the hook as installed. On stores the save hooks produce (`--unit hookproduct`), the first 12 questions of each development draw (51 distinct questions, 45 with an answer turn), no model: every needed turn shown 22.2 % for base, A and B alike, at least one 46.7 %, lenient 33.3 % and 60.0 %, and the hook's output was the same length for every question with all three codes. The step changed nothing on these histories; most likely a haystack of about 50 sessions seldom gives the hook the crowd of more than 16 near-equal records the step needs to act (not checked). So the arbiter does not speak against either finalist, and it does not speak for them either.

**Choice.** Both finalists qualify: both generator-3 cells better, neither short cell worse, no generator-1 cell worse by more than 5 (A −3 at 200 long sessions; B −3 at 2,000), T2 not lower, the arbiter not lower. **B** has the larger sum over the six cells (539 against 520) and is chosen.

What B does, read from its code: a word that only one item of the list holds can never be among the words of the items placed before it, so an item that holds one adds all it can and keeps its place among its equals; only an item none of whose words is its own, a near-copy, is judged by all its words and moves behind those that add something. On generator 3 this stops parts of unrelated sessions, each with its own cast of names, from overtaking better-ranked parts; on generator 1 the needed part among near-copies still has its value of its own and keeps its place.

**B as built.** In `Retrieval._spread` (`adapters/retrieval.py`), which `_present` now tells whether the result is structured (any `format` but `"text"`, the form the prompt hook asks for): after the words common to the pool are set aside as before, an item's words are only those no other item of the list holds; an item with none keeps all its words. A text briefing is unchanged. No SQL, schema or authorization path changed. Tests: four of the step itself in `tests/test_passages.py` (`SpreadTests`: a text briefing still puts the items with most new words first; in a structured result an item with a word of its own keeps its place; an item with no word of its own still moves behind one that adds; a list with no crowd is unchanged) and one that a brief tells the step which form it serves, run on SQLite and on PostgreSQL.

**Time.** Paired, in one process: base and B alternating lookup by lookup on one copy of each store, the order swapped between two rounds, the retrieval cache cleared before every lookup, the hook's real deadline; 120 pairs a cell, seeds 1 to 5. Ratio B / base of wall time (median of the pairs, and of the sums):

| Cell | wall, median of pairs | wall, sums | CPU, sums | lookups of 1.5 s or more, base / B | empty |
| --- | ---: | ---: | ---: | ---: | ---: |
| generator 3, 2,000 long sessions | 1.010 | 1.007 | 1.017 | 1 / 0 | 0 / 0 |
| generator 1, 2,000 long sessions | 0.989 | 0.997 | 1.001 | 1 / 2 | 0 / 0 |
| short, 2,000 sessions | 1.003 | 1.000 | 0.997 | 0 / 0 | 0 / 0 |
| generator 3, 200 long sessions | 1.022 | 1.010 | 1.011 | 0 / 0 | 0 / 0 |
| the same cell, run again | 0.992 | 0.986 | 0.989 | 0 / 0 | 0 / 0 |

The 2 % of the first run at 200 long sessions of generator 3 did not repeat (0.99 the second time): no cost that this machine can measure. The step adds one count of the words of at most a few hundred items to a lookup.

**Context coverage.** `tools/dates_coverage.py --default-briefing --unit hooks --limit 12` (the text briefing, the first 12 questions of each development draw, 51 distinct questions of which 45 are scored, no model), base against B: identical figures, every needed turn 88.9 %, at least one 97.8 %, whole 77.8 %, the same characters, items and sessions shown. A text briefing does not take the new rule.

## The fresh-seed rule, written before the seed was scored

B is frozen in the commit that adds this paragraph. One fresh seed, **38** (not 34, 41 to 43 or 61 to 63, and no seed the repository uses), is then scored once, base and B, with the hook as installed, in the same six cells (generator 3 at 200 and 2,000 long sessions, generator 1 at 200 and 2,000 long sessions, short histories of 200 and 2,000 sessions). **B is kept only if, on seed 38, the two generator-3 long cells together are not below base and the six cells together are not below base.** Otherwise it is reverted and this record says what was measured.

## Fresh seed 38, scored once

At commit `3b941e6`, base against B, the hook as installed. The stores of seed 38 were seeded while the frozen code was being checked (seeding does not involve the changed step) and were scored only after the rule above was committed, once. Needles of 24 a cell:

| Cell | base | B | gained / lost |
| --- | ---: | ---: | --- |
| generator 3, 2,000 long sessions | 11 | 9 | +1 −3 |
| generator 3, 200 long sessions | 18 | 21 | +3 −0 |
| generator 1, 2,000 long sessions | 18 | 18 | none |
| generator 1, 200 long sessions | 22 | 21 | +0 −1 |
| short, 2,000 sessions | 17 | 19 | +3 −1 |
| short, 200 sessions | 24 | 24 | none |
| generator-3 cells together | 29 | 30 | |
| the six cells | 110 | 112 | |

No output was empty and no lookup took 1.5 s or more. By the rule written before it (generator-3 long cells together not below base, the six cells together not below base), B is kept. The seed is small (24 needles a cell) and its 2,000-session cell of generator 3 went the other way; it does not contradict the development result, and it does not add much to it.

## How the variants were screened

`_spread` puts the briefing's near-equal items in an order that covers different statements: from the best match down, each place goes to the item, among those scoring at least 0.7 of the best one left, whose words are most new (words held by more than three tenths of a large pool do not count). It runs on the order the prompt hook shows, so it decides which of some 32 near-equal records reach the hook's page of about 30 snippets.

To compare variants without the noise of a shared, busy machine, the screen asked the prompt hook for its first page only and gave the lookup 60 seconds instead of 1.5 (the hook normally reads a second page when time allows). Every count in the next tables is from that screen, needles of 120 on seeds 1 to 5 unless marked. Its base counts are lower than those of `hookprobe` with the real deadline (78 at 200 long sessions of generator 3 and 38 at 2,000), which also sees the second page and counts by its own copy of the store.

### Generator 3 (prompt hook, first page)

| Variant | 2,000 long | 200 long |
| --- | ---: | ---: |
| base | 34 | 72 |
| no spreading at all | net about 0 (4 seeds) | 92 (+24 −4) |
| a part of a session not yet placed adds everything (the second direction P11-5 named) | 35 | 88 |
| new words counted against at most 10 words of the item | 35 | 58 of base 55 (4 seeds) |
| new words weigh more: an item adds everything from 10 %, 20 %, 30 % new (base 50 %) | | 90, 87, 84 |
| the choice among the first 16 near-equal items left | 36 (+12 −10) | 91 (+22 −3) |
| among the first 24 | 43 (+14 −5) | 84 (+15 −3) |
| among the first 32 | 45 (+14 −3) | 79 (+10 −3) |
| among the first 48 | 44 (+10 −0) | 78 (+7 −1) |
| among the first 64 | 40 (+6 −0) | 74 (+2 −0) |
| what an item adds times its score's share of the best (power 1, 2, 4) | 33, 34, 40 | 75, 79, 80 |
| only words no other item of the pool holds count (what is particular to the item) | 41 (+15 −8) | 93 (+25 −4) |
| only words at most 2 or 3 items hold count | 40, 33 | 90, 84 |
| only words no other item of the same session holds count | 31 | 61 |
| words no other item holds, with the choice among the first 48 | 41 | 93 |

The "+ / −" figures are needles gained and lost against the base. Changes in how the hook's candidates are selected were screened too (coordination over the rarest terms, then ranked by the sum of their rarity, in place of the newest-first single-word steps): 28 to 29 at 2,000 long sessions, about 72 at 200, and one of them made 17 lookups take 1.5 s or more.

### Generator 1 and short histories (prompt hook, first page)

Seeds 1, 2, 4 and 5 for the long-session rows marked "4 seeds", whose base is given beside them; seeds 1 to 5 otherwise.

| Variant | 2,000 long | 200 long | 2,000 short | 200 short |
| --- | ---: | ---: | ---: | ---: |
| base (5 seeds) | 76 | 109 | 84 | 119 |
| among the first 48 (5 seeds) | 77 (+2 −1) | **105 (+1 −5)** | 88 (+10 −6) | 119 |
| among the first 32 (4 seeds; base 64, 43) | 62 | 39 | | |
| among the first 16 or 24 (seeds 1, 4; base 32, 22) | 31 | 21 | 37 (base 36) | 23 (base 23) |
| score-weighted, power 4 (4 seeds; base 64, 65) | 61 | 65 | | |
| words no other item holds (4 seeds; base 64, 65) | 60 | 67 | | |
| the same, among the first 48 (4 seeds; base 64, 87) | 59 | 83 | | |
| words at most 2 items hold (4 seeds; base 64, 87) | 60 | 90 | | |
| no spreading at all (seeds 1, 4; base 32) | 27 | | | |

Every variant that helped generator 3 at one size lost needles on generator 1 at one of its sizes.

### With the hook's real deadline

The best balance (the choice among the first 48) was run again with the hook as installed (two pages when time allows, 1.5 s), on seeds 1 to 5 at 200 long sessions: generator 1 **107 of 120 against 110** (+1 −4), generator 3 81 against 78 (+5 −2). No output was empty. Lookups of 1.5 s or more: 5 against 4 on generator 1 and 2 against 6 on generator 3. The machine was shared with other jobs during every run, so these times are noisy; no paired timing was made, as no variant reached that step.

## Why the step cannot simply be narrowed

On generator 3 the filler of a session names its own functions, tests, people and tickets. A part of an unrelated session about the same component holds many words no earlier item had, so the step puts it on the page ahead of the part with the needed sentence, whose other words repeat the component's common requests. In one task (seed 2, 2,000 long sessions, `t1-money-rounding`) the two needle parts ranked 22nd and 71st, both within 0.86 of the best score, and the base page took items ranked 88th to 196th instead; limiting the choice to the first 48 put both on the page.

On generator 1 the same step does the opposite job. In one task (seed 5, 200 long sessions, `t1-net-timeouts`) the two needle parts ranked 146th and 147th of 149, with scores 0.61 and 0.64 of the best: below the near-equal band at first, inside it once the best items were placed, and then chosen because almost all their words are new. A limit by rank, of any size that helps generator 3, keeps them off the page. Both kinds of item add everything by the step's measure (a share of new words of 50 % or more), so no threshold on what an item adds tells them apart (a variant that looked past the first 48 only when none of them added everything was the base, item for item); and ignoring words other items hold also ignores some of the words that make a needle part new on generator 1.

## The needles that are never candidates (P11-2)

For each needle of the prompt hook that is not among its candidates on generator 3 at 2,000 long sessions (seeds 1, 2, 3 and 5; 34 needles), a diagnostic replay of the hook's own query recorded the query's terms with their frequencies, which of them the needed part holds, the first step of the candidate search that matches the part, how many records that step matches and the part's place in its newest-first order:

| | |
| --- | --- |
| kind of the needed record | 26 parts of about 2,000 characters, 8 user's-turns records of about 6,500 |
| terms in the hook's query | 27 to 34 (about 13 of them in no record at all) |
| terms the needed record holds | 3 to 11 (median 7) |
| does it hold the rarest term? | never (34 of 34); typically it lacks the six rarest |
| matched by no step at all | 19 of 34: it holds none of the seven rarest terms, only the component's common words (each in 750 to 3,400 records) |
| first matched by a one-word step | 15 of 34 (steps 10 to 13), each matching 57 to 140 records; the part's place in that step's newest-first order 18 to 118 (median 54), after earlier steps had filled the pool's 256 places |
| matched by a step of two or more words | none: every step that joins terms matches nothing, since the query's rarest terms are words of the prompt that no record holds |

At 200 long sessions only 4 needles of 120 are not candidates, each matched by no step.

So the guess that a needed part misses one rare word does not hold: it misses all of them and holds only the words every part about its component holds. Ranking the matches of a step by score inside the database would need a ranking function in the storage port, which has none today (it offers lexical matching, boolean expressions and byte lengths, written once for SQLite and PostgreSQL); and a ranking by the common words alone would not tell the needed part from hundreds of others. A selection that reads more matches of the common words and ranks them by the sum of their rarity (screened above) found 2 more needles in the pool of two seeds and lost needles from the page. The 8 needles that are shown but cut by the hook's budget or a quote were not attempted.

## T2 on long sessions of generator 3

`preflight.py` has scripted readers for T2 (its `prompt` view is the prompt hook) and now takes `--generator`. The base on seeds 1 and 2, 200 long sessions of generator 3, 16 tasks: the prompt hook showed the current value first in 10, only the current value in 1, only an earlier value in 3 and nothing in 2; `recall` with the subject phrase showed nothing in 10. No variant was run through it.

## What was not verified

- Under the first rule (the screen): no fresh seed, no paired timing and no full table were made, since nothing passed. Under the changed rule, for B: the T2 pre-flight at 2,000 sessions, and the other readers of `hookprobe` (start briefing, `recall`, careful `recall`, two-step reader), were not measured with B; the text briefings among them are unchanged by construction (the context-coverage run above shows it on its questions).
- The screen used the hook's first page with a long deadline; the confirmation used the hook as installed on a machine shared with another job at full load, so its counts of slow lookups show the load.
- The arbiter from neither generator did not exercise the step (identical output for every question), so no evidence from outside the two generators speaks for or against B.
- `tools/local_ci.py` on a clean checkout was not run.
- Everything is synthetic and lexical: no agent, no model, no real task.

## What remains

The spreading step served two histories with opposite needs; B serves both better in sum, at a stated cost on the history made of near-copies. Still open: judging what an item adds against the query rather than against the items already placed (the needed sentence states a value of the subject the prompt names; the filler of another session does not), or passing the needed sentence rather than a whole part of about 2,000 characters (the hook shows 240 characters of each). For candidates: a ranking within a step needs a function in the storage port, on both databases, and the parts missed hold only common words, so the gain is uncertain. Both are recorded on the roadmap (P11-2; P11-5 is done).
