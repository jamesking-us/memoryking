# The relevance floor with semantic search, and in small projects, roadmap item P13-3 (offline, scripted readers, no agent)

**What this is.** A follow-up to the [first P13-3 record](2026-12-18-offline-short-notes-p13-3.md): the short-notes probe run with semantic search on for the first time, two changes to the relevance floor that the runs called for, and the same checks before and after. Every figure comes from a **synthetic store, not the field store**, probed by a scripted reader: no agent, no call to a language model or a paid provider. It says what `recall` and `grep` put in front of a model, not whether a model would use it, and it is not evidence of real-task quality. **Before** is commit `0b2babe` (the first part of P13-3, as merged); **after** is commit `7b240fe`. Where a check is compared with the code before any of P13-3, that is commit `6f667bd`, named "before P13-3".

## Outcome, plainly

- **With semantic search on, the floor did not hold.** Every semantic neighbour passed it, so the never-discussed questions got a full page again: 0 of 15 answered with nothing, 405 records quoted. Now a neighbour passes only when its similarity to the question is at least 0.75, and 13 of 15 are answered with nothing, as without semantic search.
- **With semantic search on, recall found what 98 of 120 questions needed** (87 before the change, 84 without semantic search). Semantic search found what lexical search could not: the changed fact `deploy-day` on all four seeds where neither value was shown, and 5 of the 20 questions worded differently from their note.
- **Worded differently is not solved.** The threshold does not find the questions the floor applies to: their notes were 0.60 to 0.64 similar to the question, inside the range of the never-discussed questions' nearest notes (0.58 to 0.72), so no threshold tells them apart on this store. `grandfathered` (seeds 3 and 4) was found by semantic search before the change and is now answered "No relevant memory".
- **The floor no longer costs the long-history benchmark anything.** A word now counts as general only when at least 256 records hold it (was 32). In that benchmark's projects of a few hundred records, everyday words like "write" and "load" are in no record, and two careful queries were answered "No relevant memory"; they carry 24 of 24 needles again. Nothing changed on the short-notes store, where a fifth of 2,295 records (459) is already more than 256.
- **Still lost against the code before P13-3**, both on one task (the orders export's delimiter) and both from the whole-store candidate selection's ranking, not the floor: on long sessions, `recall` with a careful query and then a second step carries 9 of 24 needles instead of 10, and stage T2's `recall` with the task prompt lost the current value on seed 4 (while it gained it on two other tasks). And one changed fact on seed 5, `audit-retention`, still shows only its earlier value. P13-3 therefore stays in progress.

## What changed

1. **The floor under semantic search** (`FLOOR_SIMILARITY_PPM`, 750,000). When the floor applies, a record passes if it holds a word of the question that no readable record holds, or if its semantic similarity to the question is at least 0.75. Without the floor every semantic neighbour may be ranked, as before. When nothing passes and the semantic index is ready, the briefing says `no_relevant_memory`; while the index is still being built it does not, because the record may not have its vector yet. The receipt's trace names the similarity asked for (`floor_similarity_ppm`) and how many records passed (`passed_relevance_floor`).
2. **A general word needs 256 records** (`GENERAL_MIN_RECORDS`, was 32), as many as a briefing takes as candidates. The floor applies only when every other word of the question is held by at least a fifth of the project's records and by at least 256 of them.

Neither changes the prompt hook (it names its own floor) or `grep`.

## How the threshold was chosen

The model is the default, `bge-small-en-v1.5`, installed with the repository's own installer (`python -m memoryking.model_install`, the pinned revision, every file checked against its SHA-256). Each development store (seeds 1 to 5) was seeded once, indexed once by the daemon (2,295 vectors, 127 to 160 seconds a store, seed 41 likewise; a vector covers a note's opening, up to 256 tokens), and copied for each run. Each question was embedded as a query and compared with every note's vector:

| | similarity |
| --- | --- |
| the note that answers a single fact, when the note is short (the question shares its words) | 0.70 to 0.86 |
| the nearest note to a never-discussed question the floor applies to (13 questions) | 0.58 to 0.72 |
| the note that answers a worded-differently question the floor applies to | 0.64 (`grandfathered`, seeds 3 and 4; 7 notes were closer), 0.60 (`background-reports`, seed 4; 1,753 notes were closer) |

Measured against the spread of each question's similarities instead (standard deviations above the mean), the two overlap as well: 2.4 to 3.9 for the never-discussed questions' nearest notes, 3.0 and 3.1 for `grandfathered`. The threshold was therefore set above the never-discussed maximum, at 0.75, so a nearest neighbour does not stand in for an answer. On this store it lets one note through under the floor: `background-reports` on seed 4, whose nearest note (0.76) is shown but does not answer it. A model whose similarities run lower is only stricter. Seed 41 was not used for the choice.

## What was measured

### Short notes with semantic search on, development seeds 1 to 5 (120 questions)

| `recall` | before | after |
| --- | ---: | ---: |
| needed records found | 87 | **98** |
| one fact | 37 of 40 | 37 |
| changed fact, newest value first | 29 of 30 | 29 |
| worded differently | 7 of 20 | 5 |
| adding up, all parts (parts shown) | 14 of 15 (48 of 49) | 14 (48) |
| never discussed, answered with nothing | 0 of 15 | **13** |
| never discussed, records quoted | 405 | 53 |
| mean characters of a reply (never discussed) | 23,690 (23,961) | 23,045 (3,813) |
| time a recall, median (max) | 915 ms (2,271) | 777 ms (1,231) |

Question by question the change gained the 13 never-discussed answers and lost `grandfathered` on seeds 3 and 4. The 2 never-discussed questions still answered with a page are `dark mode` on seeds 4 and 5, where one of the question's words ("app") is held by fewer than a fifth of the records, so the floor does not apply. `grep` is the same in both (60 of 120).

Against the same stores without semantic search (84 of 120, below), semantic search gained 16 questions: `deploy-day` on seeds 1, 2, 4 and 5 (neither value was shown lexically: the notes say "Tuesdays" and "Wednesdays", the question "day", and newer notes about deploys hold the question's words), `attachment-size` on 2 seeds, 4 sums, `api-signoff`, and 5 worded-differently questions (`sms-reminders` on 3 seeds, `schema-tenants` on 2). It lost 2, both on seed 5 and both facts inside a long note: `reset-links` (a note of 11,260 characters) and one part of `mobile-locales`; semantic neighbours pushed them off the page.

### Seed 41, held back (24 questions), semantic search on

| `recall` | before | after |
| --- | ---: | ---: |
| needed records found | 19 | **21** |
| worded differently | 2 of 4 | 1 |
| never discussed, answered with nothing | 0 of 3 | 3 |
| mean characters (never discussed) | 23,999 | 741 |

The others (one fact 8 of 8, changed fact 6 of 6, adding up 3 of 3) are the same. `grandfathered` was lost here too, and `background-reports` now gets "No relevant memory" (it was not found before either).

### Short notes without semantic search

The same in every reply's verdict, question by question, on seeds 1 to 5 and 41: 84 of 120 (one fact 35, changed fact 25, worded differently 0, adding up 11 with 41 of 49 parts, never discussed 13 of 15 with 52 records quoted) and 18 of 24 on seed 41. 3 of the 20 worded-differently questions get "No relevant memory" (2 on seed 41), as before. `resume` is unchanged (`ready` on every seed, 11,876 to 11,982 tokens).

### Why `audit-retention` (seed 5) and `deploy-day` are missed

- `deploy-day` (neither value shown on 4 seeds without semantic search) is the ranking's limit, not a defect: the notes that answer it hold "production" and "deploys" but not "day", and newer notes written to repeat the question's words hold all three. The answering notes rank 46th and 63rd on seed 5. Semantic search puts both among the four notes nearest the question on every seed, and finds them.
- `audit-retention` on seed 5: the current value is a sentence 8,200 characters into a note of 10,633 characters. The whole-store selection weighs a record by its whole length, so this note is the 257th by weight, one place outside the 256 candidates, while the tiered selection before P13-3 took it as one of the newest notes holding the question's rarest words. Semantic search does not help, because the note's vector covers its opening. The same holds for the two seed-5 facts that semantic search pushed off the page. Weighing a long note by its best passage at selection would need its text, which the selection does not read; giving long notes more weight again is what let them crowd out short notes. Not changed.

### The long-history checks of Phase 12

`hookprobe` (track T1, 200 sessions, seed 1; needles carried), run one after another on an otherwise idle machine:

| Source | short, before P13-3 | short, before | short, after | long, before P13-3 | long, before | long, after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| prompt hook | 24 of 24 | 24 | 24 | 21 of 24 | 21 | 21 |
| `recall` with the prompt | 24 | 24 | 24 | 7 | 8 | 8 |
| `recall` with a careful query | 24 | 22 | **24** | 11 | 11 | 11 |
| `recall`, careful then a second step | 24 | 22 | **24** | 10 | 9 | 9 |
| `recall` with the next query | 0 | 0 | 0 | 4 | 4 | 4 |

On short sessions every source carries every needle of before P13-3 again, task by task. On long sessions the floor does not apply after the change (the projects hold 582 to 709 records, and every careful query with a word no record holds also has a word fewer than 256 records hold), so after is before, task by task; against before P13-3, `recall` with the prompt gained a needle on `money-rounding` and the second step lost one on `export-delimiter`, whose query (`the orders export write orders rows path file implemented error`) no longer brings the header's record onto the page. The prompt hook took 1.15 and 1.14 seconds on average on long sessions here; the 20 of 24 of the first record came with 1.65 seconds under load.

`grepprobe` (the same history): identical before and after, 24 of 24 on page one on short sessions (7,407 characters) and on long ones (9,094); the literal grep of the files 8 of 24.

Stage T2 offline (`preflight.py --track T2 --size 200`, seeds 1 to 5, 40 tasks): on short sessions every view of every task shows the current value first, before and after. On long sessions (70 exchanges, generator 3) after is before, label for label in every view. Against before P13-3 (the first record's run), `recall` with the task prompt shows the current value first on `t2-net-timeouts` for seeds 2 and 3 instead of the earlier value alone, still shows the current value on `t2-rate-limit` (seed 2) but no longer the earlier one, and on `t2-export-delimiter` (seed 4) shows the earlier value alone instead of the current one first: the current value is the 40th record of the ranked list. That is the whole-store selection's order, not the floor, which does not apply there.

## Not done, and limits

- **Phase 12's checks are not all kept whole**: one needle of the second-step `recall` on long sessions and one task view of stage T2, both on the orders export's delimiter, against two gains. They come from the whole-store selection's ranking; no change to it was made here.
- **Worded differently**: 0 of 20 without semantic search; 5 of 20 with it. Where the floor applies, semantic search does not get past it on this store.
- **A fact deep inside a long note** is a candidate only when few records outweigh the note (`audit-retention`, seed 5), and semantic search, whose vector covers a note's opening, does not reach it.
- The two thresholds were chosen on synthetic stores (the similarity on the short-notes store, the 256 records on the long-history benchmark's projects), and the similarity on one model. On a store of a few thousand records about one subject, a careful query like the long-history benchmark's would still be answered "No relevant memory".
- The times were taken on a machine shared with other work at times, and are not production performance.

## Reproduce

    python -m memoryking.model_install --destination MODELS/bge-small-en-v1-5-onnx
    python benchmarks/longhaul/shortnotes.py --seeds 1 2 3 4 5 --work /tmp/shortnotes --json lexical.json
    LONGHAUL_MEMORYKING_MODELS=MODELS python benchmarks/longhaul/shortnotes.py --reuse --semantic --seeds 1 2 3 4 5 --work /tmp/shortnotes --json semantic.json
    python benchmarks/longhaul/shortnotes.py --fresh [--semantic] --seeds 41 --work /tmp/shortnotes
    python tools/longhaul_benchmark.py hookprobe --track T1 --size 200 --seed 1 --seeded DIR [--long-sessions 70 --generator 3]
    python tools/longhaul_benchmark.py grepprobe --track T1 --size 200 --seed 1 --seeded DIR [--long-sessions 70 --generator 3]
    python benchmarks/longhaul/preflight.py --track T2 --size 200 --seeds 1 2 3 4 5 [--long-sessions 70 --generator 3]

Here each store was seeded once and copied for every run, so the lexical and semantic runs and the before and after runs read the same stores; the semantic runs read copies the daemon had already indexed.
