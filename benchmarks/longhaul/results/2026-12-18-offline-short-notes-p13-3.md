# Recall on a store of short notes, and a `resume` that fits, roadmap items P13-3 and P13-4 (offline, scripted readers, no agent)

**What this is.** The causes of two findings of a field report, the changes made for them, and offline measurements of the changes. Every figure here comes from a **synthetic store, not the field store**: a store generated from a seed to the field store's shape, probed by a scripted reader. No agent, no call to a language model or a paid provider. It says what `recall`, `grep` and `resume` put in front of a model, not whether a model would use it, and it is not evidence of real-task quality. **Base** is commit `6f667bd` (0.8.0 and the Phase 13 roadmap); **new** is the product code of commit `193a81d` (recall in `362668e`, `71385a3` and `193a81d`, resume in `8c48fa6`). Figures of an earlier version are named as such. A [follow-up record](2026-12-18-offline-short-notes-semantic-p13-3.md) measures the probe with semantic search on and changes the relevance floor for it and for small projects.

## Outcome, plainly

- **The needed note was often never looked at.** A briefing's candidates were searched rarest word first, newest first, and the search stopped at 256 records. On a store of short notes, when the question's rarest word was not in the needed note and more than 256 notes held it, the pool filled with the newest of them before the note's own words were searched. Drawing the candidates from the whole store exposed a second cause: weighing a record by the rarity of the words it holds, with no allowance for its length, let the long notes (2,000 to 64,000 characters, which hold nearly every word) crowd out the short note about the question.
- **Nothing let recall say "nothing relevant".** Every reply filled its budget, about 24,000 characters, also for questions about things no note mentions.
- **Kept.** Candidates come from every query word's matches across the store, weighted by each word's rarity and by record length as the score is. When a word of the question is in no record the reader may see and every other word is general (held by at least a fifth of the project's records), a briefing that sets no floor of its own keeps only records that hold the missing word, so a question about something never recorded returns "No relevant memory". On development seeds 1 to 5 recall found what 84 of 120 questions needed instead of 55 (30 gained, 1 lost); answered 13 of 15 never-discussed questions with nothing instead of 0; and on a fresh seed, held back from tuning, 18 of 24 instead of 13, losing none. Questions worded differently from their note stay at 0 of 20, and 3 of those 20 now say "No relevant memory" where a note does answer them.
- **`resume` fits.** The task the store's agent saved for three months needed 12,490 to 14,096 tokens against the default of 12,000, and base refused the whole resume (`budget_insufficient`). New keeps the essentials whole and leaves out the earliest findings that do not fit (2 to 8 of 32), saying so first; 11,879 to 11,983 tokens.
- **Not quite no loss on the long-history checks of Phase 12.** Stage T2 offline: identical on short sessions; on long sessions the prompt hook's view is identical, and `recall` with the task prompt showed the current value in 2 more task views and lost it in 1. `grepprobe`: identical. `hookprobe`: the prompt hook and `recall` with the prompt lost nothing, but `recall` with a careful query carried 22 of 24 needles instead of 24 on short sessions, two of its queries now answered "No relevant memory". These losses are why P13-3 stays in progress.

## The store and the probe

`benchmarks/longhaul/shortnotes.py` makes the store from a seed. The field report described 2,295 notes written through the MCP tools (no hooks, so no conversation records): 1,567 under 2,000 characters, 718 of 2,000 to 16,000, 10 of 16,000 to 64,000; 150, 852 and 1,293 by month; 1,204 distinct sources, most with one note, the largest with 224. Seed 1 gives 2,295 notes: 1,580, 704 and 11 in those bands; 150, 852 and 1,293 by month; 1,196 sources, 941 with one note, the largest with 231; about 8.2 million characters. The text comes from a fixed vocabulary of one software project with a layer of general prose, so the general words of a question are common in the store, as they were in the field store. Notes are written as an agent writes them: the lean `remember` tool with a source and the note's day as observed time.

Each seed plants 24 questions of the field report's five kinds, drawn from a pool written by hand: 8 one fact, 6 changed fact (stated, then changed once or twice; the newest value should come first), 4 worded differently from the note, 3 adding up several notes, 3 never discussed (their particular words are checked to be in no note). Sentences that repeat a question's words without answering it go into newer notes. The probe asks each question once with lean `recall` at its defaults (budget 6,000 tokens) and once with lean `grep` with words written beside the question before any result was read, through the daemon as installed. A needed record is found when its sentence is in the reply. A never-discussed question is right when `recall` says no relevant memory and quotes no record, or `grep` lists no line.

The store also holds one task the agent saved 48 times over the three months with lean `save_progress`, each save sending the sections that changed; its findings and do-not-repeat lists grow to the tool's limit of 32 items. The sizes were set so that its whole resume needs about what the field store's did (about 13,100 tokens, counted exactly with `cl100k_base`).

Seeds 1 to 5 are the development seeds: the relevance floor's threshold was chosen on them. Seeds 41 to 43 are kept back (the script refuses them without `--fresh`); 41 was scored with rule A (below) and again with rule C, the kept rule, which was changed because of `hookprobe`, not because of seed 41; both gave 18 of 24. Each store was seeded once with base and copied for new.

## What was measured

### Recall and grep, development seeds 1 to 5 (120 questions)

| | base | new |
| --- | ---: | ---: |
| `recall`, needed records found | 55 | **84** |
| one fact | 25 of 40 | 35 |
| changed fact, newest value first | 24 of 30 | 25 |
| worded differently | 0 of 20 | 0 |
| adding up, all parts | 6 of 15 | 11 |
| adding up, parts shown | 27 of 49 | 41 |
| never discussed, answered with nothing | 0 of 15 | **13** |
| never discussed, records quoted | 398 | 52 |
| mean characters of a reply (never discussed) | 23,606 (23,953) | 23,095 (3,659) |
| time a recall, median (max) | 1,317 ms (2,233) | 956 ms (1,752) |
| `grep`, page one | 60 | 60 |

New found 30 questions base missed and missed 1 base found: the changed fact `audit-retention` on seed 5, where new shows the earlier value and not the current one. Where both the current and an earlier value of a changed fact were shown, the current one came first in every case, with both codes: the text lists observations newest first. The other 4 changed-fact misses are one fact (`deploy-day`) on four seeds, where neither value was shown.

An earlier version of the floor (rule A below) gave the same total, 84, with 34 single facts, 26 changed facts and no loss; it was not kept because of the long-history checks.

What is still missed: on the misses of single facts and sums, the needed note was a candidate but ranked below the page (measured with rule A, for example rank 129 for the fallback locale, 56 for the attachment size, 74 to 77 for a sum whose question says "speed" and whose notes say "sped"). That is the ranking's limit, not the selection's. The 2 never-discussed misses are one question (dark mode, seeds 4 and 5), one of whose words is particular in those stores. **Worded differently stays at 0 of 20**: lexical recall cannot find "we stopped sending texts" for "do we still notify by SMS", and the floor turns 3 of those 20 replies into "No relevant memory" where base returned a full page that also lacked the note. `grep` is unchanged: its code is unchanged and its 120 replies are the same.

### The fresh seed 41 (24 questions)

| | base | new |
| --- | ---: | ---: |
| `recall`, needed records found | 13 | **18** |
| one fact | 6 of 8 | 6 |
| changed fact, newest value first | 6 of 6 | 6 |
| worded differently | 0 of 4 | 0 |
| adding up | 1 of 3 | 3 |
| never discussed, answered with nothing | 0 of 3 | 3 |
| mean characters (never discussed) | 23,716 (24,077) | 21,534 (533) |
| time a recall, median | 1,414 ms | 1,078 ms |
| `grep`, page one | 11 | 11 |

No question base found was lost. 2 of the 4 worded-differently questions got "No relevant memory".

### `resume` on the saved task

| | base | new |
| --- | --- | --- |
| seeds 1 to 5 | `budget_insufficient` on every seed; needs 12,490, 14,096, 12,677, 13,108 and 12,970 tokens | `ready` on every seed; 11,983, 11,925, 11,953, 11,879 and 11,925 tokens (the whole task, in the new order, needs 12,521 to 14,126); left out 2, 8, 3, 5 and 4 of 32 findings |
| seed 41 | `budget_insufficient`; needs 14,460 | `ready`; 11,712 tokens; left out 10 of 32 findings (the whole needs 14,490) |

Base, refused, returned 71 to 76 tokens: the status, the minimum and nothing of the task. New opens with `## Left out for budget`, naming how many findings were left out (the earliest saved) and the budget that shows everything; where the task stands, every next action, the saved constraints and the blockers are whole, and so are the do-not-repeat items, which are filled before findings. The test `tests/test_longhaul_shortnotes.py` holds this on seed 1.

### The long-history checks of Phase 12

Stage T2 offline (`preflight.py --track T2 --size 200`, seeds 1 to 5, 40 tasks; each task's view is labelled by whether the current value of a changed setting is shown, and before any earlier value):

| View, 200 long sessions (70 exchanges, generator 3) | base | new |
| --- | --- | --- |
| prompt hook | current first 30, current only 2, earlier first 2, earlier only 4, none 2 | the same |
| `recall` with the task prompt | current first 13, current only 4, earlier only 17, none 6 | current first 13, current only 5, earlier only 16, none 6 |
| `recall` with the subject | current first 1, current only 4, earlier only 11, none 24 | the same |
| `recall` broad | current first 22, current only 5, earlier only 13 | the same |
| any of them | current first 33, current only 1, earlier first 5, earlier only 1 | the same |

| View, 200 short sessions | base | new |
| --- | --- | --- |
| every view but the start briefing | current first 40 | the same |

Task by task on long sessions, only the view of `recall` with the task prompt changed: `t2-net-timeouts` on seeds 2 and 3 went from the earlier value alone to the current value first; `t2-rate-limit` on seed 2 still shows the current value but no longer the earlier one; and `t2-export-delimiter` on seed 4 **went from the current value first to the earlier value alone**: the current value is the 37th record of the ranked list (34th with base), and base's page showed it through its step that spreads near-equal records. Base gave the same labels on seeds 3 and 4 when run twice. On short sessions every view of every task had the same label.

The prompt hook's view is the same as base's because its code path is: a briefing that names its own floor (`min_score_ppm`, the hook's) keeps the tiered selection and has no relevance floor. Its time was not the same in these runs, which shared the machine with other work: median on long sessions 1,240 ms with base and 1,622 ms with new (the start briefing, whose code did not change, took 130 and 222 ms), and the hook's matching lines, which start only when 0.15 seconds of its 1.5-second deadline are left, were in 39 of 40 replies with base and 35 with new (40 of 40 for both on short sessions). Timed in process instead, base and new alternating three times on the same store (seed 4, four tasks), the hook's first page took 492 ms with base and 470 ms with new on average and its second 520 and 440 ms, so the difference in the runs is the load, not the code. `recall` with the task prompt took 455 and 618 ms median in those runs, broad 497 and 576 ms.

A first version used the whole-store selection for the prompt hook too. Each of the hook's two pages took about 0.1 to 0.2 seconds longer (measured in process on one store, seed 4), the hook's matching lines were missing from 16 more of 40 replies, and over all views it lost the current value in 2 tasks; that is why the hook keeps the tiered selection.

`grepprobe` (track T1, 200 sessions, seed 1): short sessions, base and new both carried 24 of 24 needles on page one (7,407 characters a reply); long sessions (70 exchanges, generator 3), both 24 of 24 (9,094 characters), the literal grep of the files 8 of 24 on its first page. The line search's code and its candidate SQL are unchanged.

`hookprobe` (track T1, 200 sessions, seed 1; needles carried):

| Source | short, base | short, new | long, base | long, new |
| --- | ---: | ---: | ---: | ---: |
| prompt hook | 24 of 24 | 24 | 21 of 24 | 20 |
| `recall` with the prompt | 24 | 24 | 7 | 8 |
| `recall` with a careful query | 24 | **22** | 11 | 11 |
| `recall`, careful then a second step | 24 | **22** | 10 | 9 |
| `recall` with the next query | 0 | 0 | 4 | 4 |

The careful queries lose needles to the relevance floor. On short sessions two of them, "the orders export write orders" and "the gateway client settings load", hold one word that no record holds, and their other words are each in more than a fifth of the project's 114 records, because the project is about those components; the floor reads that as a question about something never recorded and answers "No relevant memory", where base's page held the needed lines. On long sessions the needles lost by the careful queries (on `export-delimiter` and `port-config`) were lost the same way, while others were gained. No threshold of this lexical rule tells these queries apart from the synthetic store's never-discussed questions: the general words of the one are in 25 to 72 % of the records, of the other 22 to 57 %. The prompt hook's code path is base's; its one needle fewer on long sessions came with a mean time of 1.65 seconds against 1.27 under the load described above, close to its deadline, and is taken to be the load, though that was not shown by a rerun.

### The relevance floor, three rules

- **Rule A, not kept.** A briefing kept only records that hold a particular word of the question, one fewer than a fifth of the project's records hold. On the short-notes store it gave 84 of 120 with no loss, but on the careful queries of `hookprobe` it set aside the needed records (19 and 17 of 24 instead of 24 on short sessions): in a project about one subject, that subject's words are in more than a fifth of the records, and a careful query about it holds no particular word.
- **Rule B, not kept.** The floor applied only when a word of the question was in no record and no word was particular. It counted words from the project's word statistics, which include records the reader may not see, so a record hidden from the reader could switch the floor off and tell the reader it exists.
- **Rule C, kept.** Which words are in no record is read from the candidate search, which carries the reader's authorization; the floor applies only when such a word exists and every other word is general, and keeps only records that hold the missing word. A test holds that a hidden record changes nothing. The figures for "new" above are rule C's.

## Not done, and limits

- **Phase 12's checks are not all kept whole.** The roadmap item asks for no loss there. The careful queries of `hookprobe` carry 22 of 24 needles instead of 24 on short sessions, and one task view of stage T2 on long sessions lost the current value; on the short-notes store one changed fact that base found is now missed. P13-3 is therefore marked in progress, not done.
- The relevance floor's threshold (a fifth of the project's records, at least 32) was chosen on the development seeds of a synthetic store. Its vocabulary is narrower than a real store's; on the field store a word that is general here may be particular, and the reverse.
- **Semantic search was not measured.** `shortnotes.py --semantic` runs the probe with the meaning channel, but no run was made for this record. Questions worded differently from their note (0 of 20) are the ones it would be for.
- The floor applies to `recall` and a full-profile `brief` that set no `min_score_ppm`, `match` or `file`. The prompt hook sets `min_score_ppm`, so it has neither the floor nor the whole-store selection.
- The times above were taken on a machine shared with other work, and are not production performance.
- The `resume` tool's description was not changed; the guides describe the fitting.

## Reproduce

    python benchmarks/longhaul/shortnotes.py --seeds 1 2 3 4 5 --work /tmp/shortnotes --json out.json
    python benchmarks/longhaul/shortnotes.py --fresh --seeds 41 --work /tmp/shortnotes
    python benchmarks/longhaul/shortnotes.py --progress-only --seeds 1 --work /tmp/shortnotes-resume

Seeding a store takes about 40 seconds and probing it one to two minutes on four cores. Base and new were run on copies of the same seeded stores.
