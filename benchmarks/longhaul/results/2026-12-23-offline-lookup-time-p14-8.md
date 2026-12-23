# What a lookup costs, before and after, roadmap item P14-8 (offline, no agent)

**What this is.** Times of `recall`, the prompt hook, `grep` and the session start on **synthetic stores**, measured on a shared machine with four processors while other work ran on it. No agent, no language model, no paid provider. It compares two versions of the code on the same stores; it is not production performance and says nothing about answer quality. **Before** is commit `abada5b`; **after** is commit `cfb63cd`.

## Outcome, plainly

- **The prompt hook now finishes well inside its 1.5 seconds.** On 2,295 short notes it took 1.45 seconds at the median and ran into its deadline on the slower prompts, so its second page or its lines were left out; it now takes 0.48. On 20,000 notes it ran into the deadline at the median, and now takes about 0.7.
- **A `recall` takes under half the time on 2,295 notes** (0.35 seconds instead of 0.83) also with semantic search on, and about two thirds on 20,000 (0.74 instead of 1.11), where reading the matches of common words is what remains.
- **The results are the same, byte for byte**: 6,624 lookups compared, none differs.
- **A test in the normal checks holds it**, on counted work and on processor time.

## Where the time went

Milliseconds a lookup by stage, in one process, mean of 24 questions, tokens estimated as the hook does. Load average 2.8 to 6.3, so these are higher than the times through the service below; compare the columns, not the two tables.

| Stage | recall, 2,295: before | after | hook page, 2,295: before | after | recall, 20,000: before | after | hook page, 20,000: before | after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scoring the 256 candidates | 293 | 80 | 440 | 146 | 182 | 50 | 566 | 170 |
| splitting long records into passages | 50 | 37 | 115 | 93 | 27 | 18 | 148 | 112 |
| fitting the page to the budget (rendering, counting tokens) | 160 | 23 | 118 | 3 | 206 | 25 | 133 | 3 |
| SQL | 59 | 58 | 15 | 18 | 543 | 505 | 58 | 48 |
| ordering, versions, repeats | 45 | 51 | 46 | 50 | 59 | 56 | 50 | 49 |
| reading the records' files | 19 | 16 | 21 | 20 | 21 | 16 | 25 | 22 |
| the rest (credential, receipt, checks) | 34 | 34 | 20 | 18 | 52 | 45 | 25 | 26 |
| all | 659 | 299 | 775 | 347 | 1,090 | 716 | 1,006 | 430 |

With semantic search, on 2,295 notes, a `recall` spent 33 ms on the question's vector, and about 50 ms of processor time on comparing it with the stored ones; neither was changed.

A `recall` runs about 140 statements on 2,295 notes and 263 on 20,000, most of them single-row look-ups by key for the records on the page, which take 2 to 4 ms in all; a hook page runs about 60 on either. The connection and the credential check are about 4 ms. Starting the hook's own process, Python included, is 60 to 90 ms, of which the interpreter alone is about 15. Loading the exact tokenizer is about 180 ms, once in the life of the service; the hook does not load it.

## What changed

1. **A text is read once.** A long record was split into words for its whole score, again for each passage, and again for its best sentence. Its passages are now read once and the whole is put together from them, and each written word is looked up once a lookup.
2. **A page is written once.** Fitting a page to its budget renders it about sixty times, nearly the same each time. Each item's text, its canonical form and its token count are now kept between those steps.
3. **The hook's second page does not score again.** It scored the same 256 records as the first. The service keeps the scores of the last eight questions, by record: numbers and positions only, never text, for each reader apart, and used only for the same question and the same statistics. Which records may be shown is still decided afresh for every request.
4. **`grep` reads only the lines that can match**, instead of every line of every record that holds the words.
5. **The search for replaced records starts from the links.** SQLite chose to read every observation of the store to find none: 4 to 5 ms each time on 20,000 notes, five times in a session start and once for every hundred records a `grep` reads.

There is no change of schema, and nothing is worked out at save time.

## Times through the service

As a client pays them: a connection, the credential check, the lookup, the receipt. 24 questions of seed 1 (8 task prompts for the long history), asked twice; two runs of each version in turn. Median of each run in milliseconds, then the 95th percentile of each.

### 2,295 short notes

Load average 1.7 to 3.1.

| Lookup | before, median | before, p95 | after, median | after, p95 |
| --- | ---: | ---: | ---: | ---: |
| `recall`, text | 850 / 805 | 1,086 / 985 | 345 / 349 | 399 / 465 |
| briefing, JSON | 429 / 413 | 646 / 534 | 228 / 243 | 317 / 320 |
| one page of the hook's lookup | 691 / 680 | 812 / 783 | 292 / 293 | 345 / 341 |
| prompt hook | 1,461 / 1,451 | 1,536 / 1,542 | 476 / 489 | 542 / 573 |
| `grep`, text | 28 / 30 | 125 / 149 | 31 / 27 | 116 / 122 |
| session start | 15 / 15 | 21 / 19 | 13 / 13 | 15 / 24 |

### 20,000 short notes

Load average 1.2 to 2.2.

| Lookup | before, median | before, p95 | after, median | after, p95 |
| --- | ---: | ---: | ---: | ---: |
| `recall`, text | 1,118 / 1,111 | 1,359 / 1,346 | 741 / 736 | 910 / 927 |
| briefing, JSON | 705 / 683 | 919 / 863 | 605 / 620 | 767 / 788 |
| one page of the hook's lookup | 801 / 770 | 1,037 / 897 | 347 / 355 | 410 / 443 |
| prompt hook | 1,524 / 1,523 | 1,540 / 1,540 | 692 / 731 | 794 / 879 |
| `grep`, text | 180 / 185 | 985 / 1,089 | 115 / 125 | 727 / 724 |
| session start | 44 / 45 | 47 / 54 | 25 / 27 | 35 / 34 |

### Long history (T2, 200 sessions of 70 exchanges)

Load average 0.7 to 2.2.

| Lookup | before, median | before, p95 | after, median | after, p95 |
| --- | ---: | ---: | ---: | ---: |
| `recall`, text | 872 / 864 | 930 / 954 | 410 / 401 | 476 / 465 |
| briefing, JSON | 387 / 325 | 546 / 414 | 227 / 238 | 285 / 301 |
| one page of the hook's lookup | 383 / 374 | 522 / 473 | 170 / 176 | 251 / 283 |
| prompt hook | 991 / 1,107 | 1,099 / 1,516 | 501 / 528 | 625 / 635 |
| `grep`, text | 64 / 62 | 197 / 150 | 52 / 66 | 172 / 173 |
| session start | 17 / 22 | 22 / 24 | 12 / 14 | 14 / 18 |

### 2,295 short notes, semantic search on

Load average 0.7 to 2.0.

| Lookup | before, median | before, p95 | after, median | after, p95 |
| --- | ---: | ---: | ---: | ---: |
| `recall`, text | 897 / 962 | 1,089 / 1,231 | 398 / 475 | 468 / 656 |
| briefing, JSON | 514 / 549 | 822 / 818 | 298 / 325 | 454 / 482 |
| one page of the hook's lookup | 752 / 770 | 957 / 1,043 | 341 / 378 | 487 / 553 |
| prompt hook | 1,523 / 1,528 | 1,542 / 1,542 | 587 / 639 | 740 / 849 |
| `grep`, text | 34 / 32 | 174 / 169 | 30 / 30 | 137 / 150 |
| session start | 15 / 20 | 36 / 25 | 16 / 18 | 19 / 21 |

"Prompt hook" is the whole hook in a running process: the project's pages, the user's own memory beside them, and the line search. Its process start comes on top. Before, its times stop at 1.5 seconds because it gives up there: they are the deadline, not the work.

## The same results

Every lookup was run by both versions on the same store with a fixed clock and fixed ids, and the reply, the diagnostics and the receipt's dependencies compared byte for byte. Twelve lookups a question: `recall` as text with the exact and the estimated tokenizer, a small budget, a second page, a count, `match: all`; the JSON form twice; both pages of the hook's lookup; the session start; and a `grep`.

| Stores | Lookups | Differ |
| --- | ---: | ---: |
| 2,295 short notes, seeds 1 to 5 and 41 | 1,728 | 0 |
| the same, semantic search on | 1,728 | 0 |
| 20,000 short notes, seed 1 | 288 | 0 |
| long histories: T1 seed 1, short and long sessions, and T2 seeds 1 to 5, long sessions (three queries a task) | 2,304 | 0 |
| T1 seed 1 and T2 seed 1, one store each, semantic search on | 576 | 0 |

None of these lookups was refused.

The earlier records' own checks, run whole by both versions, agree as well: `hookprobe` and `grepprobe` on T1 seed 1, with short and with long sessions, in every field but the times, and the T2 preflight on seeds 1 to 5, with short and long sessions, in every count.

**Not covered: 20,000 notes with semantic search on.** The times were not taken, and the comparison there says nothing: every lookup was refused by both versions, because the comparison's fixed clock was earlier than the store's last entry.

## What holds it

`tests/test_recall_cost.py`, part of the normal checks, builds a store of 2,295 short notes and requires:

- the statements of a lookup stay under a fixed bound, and the typical count at most half as many again when the store is four times larger;
- no statement of a lookup reads a whole table, and the search for replaced records starts from the links;
- the hook's second page scores nothing again and is the page a fresh service gives;
- both pages of the hook's lookup take at most **half the deadline** (0.75 seconds) at the median, in processor time of the thread that answers, best of three. It took 0.38 seconds here, and 1.35 with the code before. Processor time and not the clock, because a busy machine should not fail it; a machine half as fast still passes.

It also holds each quick reading to a plain one written out in the test, on random texts.

## Not done, and what it would give

- **The length of each record's index text in a column.** On 20,000 notes most of a `recall` is reading the matches of common words, up to 4,096 a word, and about a third to a half of that is reading each match's text only to know its length. It needs a schema change, so it was not made.
- **The hook with `recall`'s own choice of candidates.** The hook keeps an older, cheaper choice because its deadline could not spare 0.1 to 0.2 seconds. Now it could. It would change what the hook shows, so it needs its own measurement.
- **The stored vectors kept in memory between lookups.** They are read again for each one: little on 2,295 notes, more on a large store. It would cost memory in the service.

## Reproduce

    python -m unittest discover -s tests -p test_recall_cost.py -v
    python benchmarks/longhaul/shortnotes.py --seeds 1 --work /tmp/shortnotes --json lexical.json

The stores are those of `shortnotes.generate(seed, notes)` and of `longhaul/gen.py` (`T1` seed 1 and `T2`, 200 sessions, 70 exchanges, generator 3). The scripts that timed and compared the two versions were not kept in the repository.
