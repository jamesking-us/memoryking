# Shorter quotes around the sentence that answers (offline, scripted questions, no agent)

**What this is.** Stage [T14](2026-12-26-t14-codex-bf67715.md) found that agents with MemoryKing read a third more tokens than agents with plain `grep`, and that `recall` missed a fact that `grep` found. This record asks whether a page of shorter quotes finds more and costs less. Every figure comes from **synthetic stores** asked by a script: no agent, no language model, no paid provider. It is not evidence of real-task quality or of production performance.

The section "Protocol" was written and committed before any change to the product and before the first measurement of this record.

## Protocol

### The question

Asked for each needed fact by its subject and property alone ("orders export column delimiter"), `recall` missed 4 of 24 on one store of 2,000 long sessions. Each page held 16 to 21 quotes of about 1,000 characters, in which one sentence matters. **The hypothesis:** quoting the best sentence with much less around it lets more different facts fit on a page, and lets a page cost fewer tokens. It competes with two other causes: the record is ranked too low whatever the quote's length, or it is not among the 256 candidates at all. The cause of each miss is settled first, with `factprobe.py`.

### Stores

| Store | Use |
| --- | --- |
| Track T1, seed 94, 2,000 sessions, 70 exchanges added, generator 3, `conversation` content | development (it is the store the misses were seen on) |
| Track T1, seed 2, 200 sessions, the same options | development |
| Track T2 (corrected facts), seeds 1 to 5, 200 sessions, the same options | development |
| Short notes, seeds 1 to 5 (`shortnotes.py`) | development |
| Track T1, seed 95, 2,000 sessions, the same options | **held back**, never generated before |
| Short notes, seed 41 | **held back** here; it was read once by P13-3 |

The held-back stores are run once with each version, after the code is settled. Nothing is changed because of what they show.

### Questions and measures

- **T1 and T2:** `factprobe.py` asks one question for each needed fact, at a budget of 6,000 tokens (the default) and of 3,000. For each: found or not (the whole sentence stands in the page), its place, characters, exact tokens, and why it is missing. For T2 a fact is found when the current value is shown; whether an earlier value stands first is counted apart.
- **The prompt hook:** the same facts, in the text the hook prints for each task prompt; and `hookprobe` for its own set of queries.
- **Short notes:** `shortnotes.py`, 24 questions a seed, with its own judge.
- **Real dialogue:** the repository's LongMemEval sample and retrieval gates, as `tools/check.py` runs them.
- **Time:** the median `recall` through the service, both versions in turn on the same stores.

### What counts

- **Better:** over the development stores `recall` finds more of the directly asked facts at the default budget, **and** its pages cost at least a fifth fewer tokens; the prompt hook's text costs at least a tenth fewer with no fewer facts carried.
- **A regression, and a reason not to keep the change:** fewer facts found in all on any one development store at the default budget; on short notes, fewer found, a "never discussed" question no longer answered with nothing, or fewer changed facts with the newest value first; on T2, more questions where an earlier value stands first; a LongMemEval measure outside the repository's tolerance; `recall` more than 10 % slower at the median.
- **Reported but not decisive:** each question lost although the total held, and the results at half the budget.
- No rule may key on the generator's own phrases.

### Addendum: which prompt hook is kept

Written and committed after the results below were known, and **before** any measurement it asks for. The held-back store did not support the changed prompt hook, so its fate is decided by a rule fixed here. `recall` is the changed one in all three versions:

- **A:** the hook as it was before this change, text and budget (2,000 tokens; its old lines, quotes and folding).
- **B:** the changed hook at 1,700 tokens, as reported below.
- **C:** the changed hook at 2,000 tokens.

**Rule.** B or C is kept only if

1. on the development stores it carries at least as many facts as A on T1 seed 94, on T1 seed 2, and on T2 seeds 1 to 5 together, with no more tokens than A on each of those three; and
2. on two **new held-back** stores, T1 seeds 96 and 97 (2,000 sessions, the same options, never generated before), it carries at least as many facts as A over the two together, with fewer tokens.

If both pass 1, the one with more facts goes on to 2, on a tie the one with fewer tokens; only that one and A are run on seeds 96 and 97. If none passes, A is restored. Seed 95 is spent: it is reported and decides nothing. Tokens are the mean over a store's prompts, compared without any allowance.

**A must be the real old hook:** its text is compared with that of the code before this change on every prompt of seeds 94 and 2, and must be identical apart from the random receipt ids.

`recall` at the default budget is run once on seeds 96 and 97 before and after the change, as two more held-back stores.

**Known when this was written.** The development figures of A and B are in the tables below; by them B fails 1 (70 facts instead of 72 on T2). While the change was being tuned, an early form of it with a hook budget of 2,000 tokens was seen to carry 16 facts for 2,622 tokens on seed 94, where A carries 13 for 2,593. C itself has not been run.

## Result

**In short.** **Shipped:** `recall` quotes each record by the sentence that answers when a question names its fact, and no longer folds that sentence away. For such questions it found 128 of 128 facts on the development stores instead of 107, with a third to a half fewer tokens, and on three held-back stores together 72 of 72 instead of 57, with 35 % fewer. The short notes lost nothing. **Tried and not kept:** a prompt hook that quotes the same way. At 1,700 tokens it lost facts on the corrected-fact stores, at 2,000 it cost slightly more than the old hook on one long history; by the rule in the addendum the old hook was restored, and its text is what it was before. The questions are scripted, on synthetic stores, in the generator's own words, which is the easiest case for a search by words; vaguer questions gained almost nothing. No agent has used the new pages yet.

### Why the four facts were missed

| Question (T1, seed 94) | Cause |
| --- | --- |
| orders export column delimiter | **Folded.** The record ranked first. Another record repeated nine tenths of it, was listed in its place, and lacked the very sentence |
| record identifiers prefix | **Folded**, the same way; it ranked sixth |
| gateway client settings default listen port | **Cut.** Ranked 15th, moved to 22nd by the steps that spread repeats; the page ended before it |
| report retention archive folder | **Cut.** Ranked 20th, moved to 22nd, the same way |

None was missing from the 256 candidates. So the hypothesis explains two of the four. The other two are a fault of their own that shorter quotes would not have cured. All four misses on seed 2 are folded records too. On the held-back seeds 96 and 97 it is the other way round: of 12 misses 8 were cut and 4 were shown by a quote without the sentence, and none was folded.

### What changed

1. On a page for a question that names a fact, a record is not folded into another that lacks its sentence holding the most of the question.
2. When one sentence of some matches holds at least 80 % of the question's weight, more than 16 records match and no more than nine in ten of them hold such a sentence, each record is quoted around its best sentence: 160 bytes, 600 for the first two. The same sentence is listed once. After 20 records, weak matches at the end are left to the next page.
3. A text page no longer says the date, the names and the authority twice.

The prompt hook and structured results are as before the change. The hook that was tried also applied rule 1 to its lookup, dropped the repetition of rule 3, showed in its lines only the sentences they were found for, and gave what the budget left to whole records.

### `recall`, facts asked for directly

Budget 6,000. Tokens are the mean of a page, counted exactly.

| Store | Found before | Found after | Tokens before | Tokens after |
| --- | --- | --- | --- | --- |
| T1 seed 94, 2,000 sessions | 20 of 24 | 24 of 24 | 4,810 | 3,152 (-34 %) |
| T1 seed 2, 200 sessions | 20 of 24 | 24 of 24 | 4,864 | 2,581 (-47 %) |
| T2 seeds 1 to 5, 200 sessions | 67 of 80 | 80 of 80 | 4,879 | 2,571 (-47 %) |
| **Held back:** T1 seed 95, 2,000 sessions | 21 of 24 | 24 of 24 | 4,781 | 3,108 (-35 %) |
| **Held back:** T1 seed 96, 2,000 sessions | 17 of 24 | 24 of 24 | 4,818 | 3,103 (-36 %) |
| **Held back:** T1 seed 97, 2,000 sessions | 19 of 24 | 24 of 24 | 4,810 | 3,183 (-34 %) |

Seeds 96 and 97 were run once with each version, after the prompt hook was restored; the restoring changed no page of `recall` on any development store. No question that was answered before was lost. On T2 an earlier value stood first in 9 questions before and in none after.

At half the budget (3,000): 13, 20 and 61 found before, 23, 24 and 80 after; held back 15, 14 and 15 before, 24, 22 and 23 after. These pages cost **more**, 2,270 to 2,300 tokens before and 2,530 to 2,710 after: long quotes left the end of that budget unused.

A fact stands further down the page, because the page lists more records newest first: on seed 94 at item 17 on average instead of 12, on seeds 96 and 97 at 16 and 17 instead of 10 and 11.

### Short notes

| Seeds | Found before | Found after | Characters before | Characters after |
| --- | --- | --- | --- | --- |
| 1 to 5 | 97 of 120 | 97 of 120 | 22,536 | 15,977 (-29 %) |
| 1 to 3, with semantic search | 62 of 72 | 62 of 72 | 22,496 | 17,560 (-22 %) |
| **Held back:** 41 | 19 of 24 | 19 of 24 | 21,458 | 14,335 (-33 %) |

No question changed in either direction. Questions about something never discussed were still answered with nothing (15 of 15, held back 3 of 3).

### The prompt hook: which version is kept

A is the hook before the change, B the changed one at 1,700 tokens, C the changed one at 2,000 (see the addendum). Facts carried, and the mean tokens of a prompt's text:

| Store | A | B | C |
| --- | --- | --- | --- |
| T1 seed 94 | 13 of 24, 2,593 | 16 of 24, 2,361 | 16 of 24, **2,621** |
| T1 seed 2 | 21 of 24, 2,298 | 21 of 24, 1,887 | 22 of 24, 2,122 |
| T2 seeds 1 to 5 | 72 of 80, 2,385 | **70 of 80**, 1,982 | 73 of 80, 2,232 |
| Condition 1 | | fails: fewer facts on T2 | fails: more tokens on seed 94 |
| Seed 95, spent, decides nothing | 16 of 24, 2,576 | 15 of 24, 2,343 | not run |
| **Held back:** T1 seed 96 | 12 of 24, 2,581 | not run | not run |
| **Held back:** T1 seed 97 | 16 of 24, 2,567 | not run | not run |

**Decision: neither passes condition 1, so A is restored** and the changed hook was not run on seeds 96 and 97. B is clear. C is close: it carried 111 of the 128 development facts where A carried 106, and failed only by 28 tokens a prompt (1 %) on one store. The rule was fixed without an allowance and is kept as written; a hook of this kind would have to be declared and tested anew, on stores not used here.

The totals hide losses in both directions. C lost four facts that A carried (one on seed 94, one each on T2 seeds 2, 3 and 4) and gained nine.

**The restored hook is the old one:** its text is identical to that of the code before the change, apart from the receipt ids, on all 24 prompts of seeds 94 and 2, and also on all 24 of seeds 96 and 97.

### Vaguer questions

`hookprobe` asks `recall` with queries that do not name the property. T1 seeds 94 and 2, 24 facts each:

| Query | Found before | Found after | Characters before | Characters after |
| --- | --- | --- | --- | --- |
| the prompt itself | 7 and 12 | 7 and 12 | 17,721 and 17,761 | 17,773 and 17,835 |
| the subject and function names | 5 and 10 | 6 and 10 | 17,779 and 17,772 | 14,465 and 14,637 |
| the same and words of the file | 5 and 11 | 5 and 11 | 17,817 and 17,850 | 15,806 and 16,528 |

These figures were taken one small step before the final code: that step changed only how structured results fold, which `recall` does not use. One fact (the thousands separator, seed 2) was lost with two of the queries, because its page was quoted short although the query did not name it; others were gained.

### Real dialogue

All 113 sessions of the repository's LongMemEval sample in one store, its 72 questions, 115 turns that hold an answer. **This check was added after the protocol was written**, because the repository's gates ask for structured results and so never see a text page.

| Records are | Turns shown | Turns whole | Answers in the page | Tokens |
| --- | --- | --- | --- | --- |
| whole sessions, `recall` | 88, then 89 | 81, then 79 | 38, then 38 | 4,664, then 4,301 (-8 %) |
| single turns, `recall` | 86, then 86 | 82, then 78 | 35, then 35 | 4,813, then 4,398 (-9 %) |
| whole sessions, hook B (not kept) | 55, then 69 | 30, then 55 | 25, then 28 | 679, then 834 (+23 %) |
| single turns, hook B (not kept) | 60, then 61 | 42, then 58 | 26, then 26 | 576, then 669 (+16 %) |

The saving is far smaller on real questions than on the synthetic ones. Hook B cost **more** here and showed more: the hook that is shipped reduces a few long records to one sentence each and leaves most of its budget unused.

### Gates and time

- `evidence_recall`, `retrieval_benchmark` and `stale_facts_benchmark` pass, with every figure except the timings the same as before.
- Median `recall` through the service, both versions in turn, three rounds, nothing else running: 262 ms before and 206 ms after on seed 94, 241 and 226 ms on seed 2. The restored prompt hook: 597 and 598 ms, 555 and 585 ms; it does the same work as before, and single rounds of one version differ by as much.
- `scale_regression.py --sizes 20000 --check` passes before and after. Alone on a quiet machine, the median of the 20-term lookup was 381 and 382 ms in two runs before the change and 388 ms in one run after it (budget 450), the 95th percentile 400 and 398 ms, then 402 (budget 600). Two earlier runs, one of each version, had missed the budget for the 95th percentile (733 and 792 ms); other work was running on the machine. The run after the change is of the version with hook B; restoring the hook does not touch the path it times.

## Tried and not kept

- The changed prompt hook, at 1,700 and at 2,000 tokens (above).
- Quotes of 300 bytes with the folding cured: all 24 facts on seed 94, but 4,970 tokens a page. The page simply filled up again; what saves tokens is dropping the weak matches at its end.
- No longer quotes for the first two records: 35 and 34 answers instead of 38 and 35 on the real dialogue.
- Weak matches dropped after 16 records instead of 20: about 2,100 to 3,000 tokens a page, one answer lost on the real dialogue.
- Short quotes also when every match holds the whole question ("the orders export"): two facts lost with one vague query on seed 2. Found late, with `hookprobe`, and cured by the rule of nine in ten.
- The folding rule on every text page: it moved other records off pages with long quotes. Taking it off the changed hook as well cost that hook three facts on T2.
- For the changed hook, a budget of 1,500 tokens (fewer facts), and leaving the record ids out of the hook's lines (cheaper, but nothing could be read with `fetch`).

## Limits

- Scripted questions on synthetic stores. No agent has used these pages: whether one reads fewer tokens over a whole task, the finding this began with, is **not measured**. The hook decides what an agent sees before it asks anything, and it is unchanged.
- The thresholds were chosen on the development stores listed here, several of them after seeing results on those stores. Only seeds 95, 96 and 97 and the short notes of seed 41 are independent.
- The first start of the new version on seed 41 failed twice before it asked anything (the copied store still carried the lease of the service that had just written it). The figures are of the one run that followed.
- The full LongMemEval draws of `tools/context_coverage.py` were not run; their data is not in the repository. The tests of the changed files pass on PostgreSQL; every figure here is from SQLite.
