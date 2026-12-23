# Ranking by the best sentence, long notes, and a floor counted for the reader, roadmap item P13-3 (offline, scripted readers, no agent)

**What this is.** The third record of P13-3, after [the first](2026-12-18-offline-short-notes-p13-3.md) and [the one with semantic search](2026-12-18-offline-short-notes-semantic-p13-3.md). Every figure comes from a **synthetic store, not the field store**, probed by a scripted reader: no agent, no call to a language model or a paid provider. It says what `recall` puts in front of a model, not whether a model would use it, and it is not evidence of real-task quality. **Before** is commit `a66a605` (whose product code recalls as 0.9.0 does); **after** is commit `b93a100`. **Before P13-3** is commit `6f667bd`. The before runs gave the earlier records' figures again.

## Outcome, plainly

- **Short notes, without semantic search:** `recall` found what 97 of 120 questions needed instead of 84, and lost none. With semantic search 102 instead of 98, and lost none.
- **The held-back seed 41 moved by one question each way:** 19 of 24 instead of 18 without semantic search; 20 instead of **21** with it, where one worded-differently question was lost. The gain on the development seeds, which the settings were chosen on, is therefore larger than what a fresh seed showed.
- **Never discussed:** all 15 questions are answered with nothing (13 before), with and without semantic search, and all 3 on seed 41.
- **A fact deep in a long note** (`audit-retention`, seed 5) is found.
- **Worded differently is not solved:** 0 of 20 without semantic search, 5 of 20 with it, as before. More of them are now told "No relevant memory" though a note answers: 5 of 20 instead of 3 without semantic search, 4 instead of 2 with it.
- **The long-history checks are up in total but not free of losses.** `hookprobe` on long sessions carries as many needles as before P13-3, or more, from every source. Stage T2's three `recall` views show the current value 58 times of 120 instead of 49 before P13-3, but 4 single views that showed it then do not now, among them the orders export's delimiter on seed 4, one of the two losses this work set out to repair.

P13-3 therefore stays in progress.

## What changed

1. **The best sentence counts.** A record's score for the order is one third its word score (over the whole record, or its best passage) and two thirds how much of the question its best single sentence holds, by the rarity of the words. A note that answers says so in one sentence; notes that repeat the question's words in different places outranked it. A briefing that names its own floor, as the prompt hook does, is scored as before.
2. **32 of the 256 candidate places are kept for long records** (about six passages or more) that the cut would leave out.
3. **The eight best matches keep their rank** in the two steps that spread near-equal records, in a text briefing that names no count. A note that changes a value says nearly what the note it changes says, and those steps moved it behind the rest as a repeat.
4. **The floor is counted for the reader.** Whether a word is general was read from the whole project's statistics, records hidden from the reader included. It is now counted over the records the reader may see. A word is general from a sixth of them (a fifth before), and words that only shape a question ("so far", "how many", "still") are not counted as missing.

## What was measured

### Short notes, development seeds 1 to 5 (120 questions)

| `recall` | before | after | before, semantic | after, semantic |
| --- | ---: | ---: | ---: | ---: |
| needed records found | 84 | **97** | 98 | **102** |
| one fact | 35 of 40 | 38 | 37 | 38 |
| changed fact, newest value first | 25 of 30 | 30 | 29 | 30 |
| worded differently | 0 of 20 | 0 | 5 | 5 |
| adding up, all parts (parts shown, of 49) | 11 of 15 (41) | 14 (48) | 14 (48) | 14 (48) |
| never discussed, answered with nothing | 13 of 15 | 15 | 13 | 15 |
| never discussed, records quoted | 52 | 0 | 53 | 0 |
| worded differently, told "No relevant memory" | 3 | 5 | 2 | 4 |
| mean characters of a reply (never discussed) | 23,105 (3,841) | 22,532 (746) | 23,025 (3,832) | 22,516 (746) |

Gained without semantic search: `deploy-day` (seeds 1, 2, 4, 5), `attachment-size` (2, 3), `suite-speed` (3, 5), `incidents` (2), `api-signoff` and `audit-retention` (5), and the dark-mode question (4, 5). Gained with it: `reset-links` and `audit-retention` (5) and dark mode (4, 5). Still missed besides the worded-differently questions: `fallback-locale` (seeds 2, 3) both ways, `mobile-locales` on seed 4 without semantic search and on seed 5 with it.

### Seed 41, held back (24 questions)

| `recall` | before | after | before, semantic | after, semantic |
| --- | ---: | ---: | ---: | ---: |
| needed records found | 18 | **19** | 21 | **20** |
| one fact | 6 of 8 | 7 | 8 | 8 |
| changed fact | 6 of 6 | 6 | 6 | 6 |
| worded differently | 0 of 4 | 0 | 1 | 0 |
| adding up | 3 of 3 | 3 | 3 | 3 |
| never discussed, answered with nothing | 3 of 3 | 3 | 3 | 3 |

Gained: `attachment-size`. Lost, with semantic search: `sms-reminders`. Seed 41 was run once, after the code was settled, and nothing was changed for it.

### The long-history checks of Phase 12

`hookprobe` (track T1, 200 sessions, seed 1; needles carried of 24):

| Source | short, before | short, after | long, before P13-3 | long, before | long, after |
| --- | ---: | ---: | ---: | ---: | ---: |
| prompt hook | 24 | 24 | 21 | 21 | 21 |
| `recall` with the prompt | 24 | 24 | 7 | 8 | **14** |
| `recall` with a careful query | 24 | 24 | 11 | 11 | 11 |
| `recall`, careful then a second step | 24 | 24 | 10 | 9 | **10** |
| `recall` with the next query | 0 | 0 | 4 | 4 | 4 |

The totals hide exchanges: on long sessions the careful query gained a needle on `cache-ttl` and lost one on `id-format`; the second step gained on `cache-ttl` and `retention` and lost on `id-format`; the next query gained on `id-format` and lost on `export-delimiter`. The long figures before P13-3 are the earlier record's.

`grepprobe`: the same before and after, 24 of 24 on page one on short sessions (7,407 characters) and on long ones (9,094); the literal grep of the files 8 of 24 on long sessions.

Stage T2 offline (`--size 200`, 70 exchanges, generator 3, seeds 1 to 5, 40 tasks), by whether the current value of a changed setting is shown:

| View | before P13-3 | before | after |
| --- | --- | --- | --- |
| `recall` with the task prompt | current 17, earlier only 17, none 6 | current 18, earlier only 16, none 6 | current **24**, earlier only 11, none 5 |
| `recall` with the subject | current 5, earlier only 11, none 24 | current 5, earlier only 11, none 24 | current 6, earlier only 12, none 22 |
| `recall` broad | current 27, earlier only 13 | current 27, earlier only 13 | current 28, earlier only 11, none 1 |

Against before P13-3, 13 views gained the current value and 4 lost it: `export-delimiter` (task prompt, seed 4), `trace-header` (subject, seed 1; broad, seed 4) and `audit-line` (broad, seed 4). Against the code just before this change, 11 gained and 3 lost it (the same without `export-delimiter`, already lost). The two "before" columns were run in process on stores seeded once; the "after" column is the official preflight, which seeds its own, and the in-process run of the new code gave the same counts.

The prompt hook's T2 view showed the current value for 31 tasks and nothing for 5, where the first record had 34 and 2. The change does not reach the hook: over all 40 task prompts, both pages of the hook's own lookup return the same records with the same scores before and after. In the 5 empty views the hook took 1.8 to 1.9 seconds and returned a short list, which fits its 1.5-second deadline cutting the second page on the loaded machine; the earlier code was not run beside it to confirm that.

On short sessions every view but the start briefing shows the current value first for all 40 tasks, as in the earlier records.

### A regression sample of real dialogue

The repository's LongMemEval sample (72 questions, no semantic search, retrieval only): the first right session's reciprocal rank rose from 0.792 to 0.830, a right session among the first five from 0.847 to 0.861 of the questions, a right turn among the first five from 0.722 to 0.750. One measure fell: a right turn among the first eight records, from 0.819 to 0.792, two questions of 72 and more than the comparison's tolerance of 0.02. The repository's own gates for this sample, the retrieval benchmark and the stale-facts benchmark pass.

### Time

On seed 1, before and after run in turn four times on a shared, loaded machine: median time a `recall` 1,115 to 1,363 ms before and 1,340 to 1,540 ms after, so about 0.2 seconds more. Reading the sentences of 256 candidates is about 0.1 seconds of processor time. This is not production performance.

## How the settings were chosen

All on development material: the short-notes seeds 1 to 5, `hookprobe` seed 1 and T2 seeds 1 to 5, the same runs the results above come from, so the figures there are not held-out results.

| Setting | tried | seen |
| --- | --- | --- |
| Sentence share, with eight places kept | 0, 1/2, 2/3, 3/4 | T2 current value over the three views 56, 56, 58, 59 of 120; `hookprobe` long, prompt / careful / second step 14/10/7, 15/10/8, 14/11/10, 14/11/9 |
| Places kept, with a share of 2/3 | 4, 8, 12 | T2 52, 58, 58; `hookprobe` long 12/10/10, 14/11/10, 14/12/10 |

On the short-notes seeds a share of one half found 93 and two thirds 97 (the latter with the new floor). With no places kept, a share of two thirds gained the current value in 2 T2 views and lost it in 4, which is what led to keeping places.

## Tried and not kept

- **Ignoring the sentence when more than 16 candidates share the best one.** 89 of 120 instead of 93: it lost the `deploy-day` gains and helped nothing.
- **A general word from a sixth without the rule for shaping words.** 94 of 120: `mobile-locales` was answered "No relevant memory" on seeds 1, 3 and 5, because no note holds the "far" of "so far".
- **Showing the nearest few notes with a warning instead of nothing.** The notes that answer the floored worded-differently questions stand 8th, 8th, 460th, 1,054th and 1,754th nearest by meaning, and their similarity (0.60 to 0.65) is inside the range of the never-discussed questions' nearest notes (0.58 to 0.72). Eight notes would have to be shown to find two of the five, and every never-discussed question would get eight unrelated ones, against what the item asks.
- **A confidence relative to each question's own spread of similarities.** It overlaps as well: 2.4 to 3.9 standard deviations above the mean for the never-discussed questions' nearest notes, 2.9 and 3.1 for the best placed of the floored answers.
- **A list of synonyms.** Not built: chosen on these 20 questions it would only have fitted the benchmark.
- **Vectors for passages.** Not measured again; two earlier measurements on another benchmark did not favour them.

## Not done, and limits

- **Worded differently** is a limit of the approach. The answering notes share no telling word with the question, so a lexical ranking cannot place them, and half of them (10 of 20) are not among the 64 nearest by meaning with the default small model. It is now in the reference's current limits.
- **Four `recall` views of stage T2** lose a current value the code before P13-3 showed. On such histories dozens of records say nearly the same about one setting, and the ranking has no sign of which value is current beyond the wording; each setting tried moved some views up and others down.
- **On a fresh seed the gain is small** (one question up, and one down with semantic search).
- The thresholds were chosen on synthetic stores and one embedding model.

## Reproduce

The commands are those of the [semantic record](2026-12-18-offline-short-notes-semantic-p13-3.md#reproduce), and for the dialogue sample `python tools/evidence_recall.py --data fixtures/evaluation/longmemeval-regression-sample.json --output after.json --compare before.json`.
