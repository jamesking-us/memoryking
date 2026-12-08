# Long-history benchmark: MemoryKing with its line search against plain `grep` and against 0.6.0, real agents at 2,000 long sessions (2026-12-08, Claude Sonnet via the Claude Code CLI)

Stage T11, declared in [RUNNING.md](../RUNNING.md#stage-t11-real-agents-at-2000-long-sessions-memoryking-with-its-line-search-against-plain-grep-and-against-060) before the first session: track T1 (one fact, or two, stated once in an earlier session and needed now), 12 tasks, every earlier session long and varied (`--long-sessions 70 --generator 3`), every arm given the same conversation (`--content conversation`), histories of 2,000 sessions, seeds 71 to 73, one repetition. **108 agent sessions, which is the plan; none lost, none excluded, none repeated; the reserve of 6 was not used (ceiling 114).** Every run was started from the declaration commit `0ad7ba5d2e082c8c520e18bce73a9cf9332860da` with a clean tree, after the clean-checkout job had passed at that commit. Counts, task names and run names only; the stores, streams, ledger and logs stayed outside the repository.

**The reading, in one paragraph.** The audit fixed in the declaration found **no run of any arm decided by the harness**, so the two declared comparisons stand as computed. **MemoryKing with its line search passed 33 of 36 tasks; MemoryKing 0.6.0 as released, which has none, passed 17.** In 18 instances the commit passed where 0.6.0 failed and in 2 the reverse; the comparison passes after the correction and is claimed. **An agent with no memory product that searches the saved conversations with `grep` passed 35. The two are not distinguishable in this stage** (2 instances to none, p 0.5), which is not the same as equal: with 36 pairs only a large difference can show. In stage T10, at this size, the same comparison stood at 17 against 34. The agent called the line search in every one of the 36 MemoryKing sessions, and it was the first thing to show 44 of the 72 needed facts. The limits are under [What this does not show](#what-this-does-not-show): the line search was built for exactly this kind of task after stage T10, and this is one size, one model and one run per task.

## What ran

| Arm | What it is | What it was given |
| --- | --- | --- |
| `memoryking` | MemoryKing at commit `0ad7ba5`: the prompt-time hook, `recall`, and the line search `grep` | each session **as captured** by its own session-end hook, which keeps the conversation (parts of about 2,048 characters, the user's turns as a record of their own) and no tool output |
| `memoryking_060` | MemoryKing 0.6.0 as released: the same hook and `recall`, no line search | the same, captured by 0.6.0's own code |
| `log` | no memory product | the same conversation as files, one per session of the task's project, which the agent is told it may search with `grep`, `ls` and `cat` |

- **Agent:** `benchmarks/longhaul/agent.sh`, Claude Code CLI 2.1.339 headless, model `sonnet` (`claude-sonnet-5-5` in every run's init event), at most 60 turns, a fresh home and a scrubbed environment, 900 seconds a session, four runs at a time, in the fixed shuffle `t11-20261208` (list SHA-256 `276185782da6ac4528bd0433af6458b50bcc9fa83bddb6d97e4f1d7e35e7b0bf`).
- **Stores:** seeded offline before the declaration, 2,000 sessions found in each of the nine (`seedcheck`); the two MemoryKing arms hold the same records in each seed.
- **The first wave** (the first 12 runs) was read for harness faults only: the arm's own server connected and no other; `mcp__memoryking__grep` listed in the `memoryking` arm and not in `memoryking_060`; the start and prompt hooks fired; the stores gained the session's records; no call of a memory tool denied; no run ended before its first event. All checks held and the stage went on.
- **Every run** has an init event and a result event with subtype `success`; no session was refused for a usage limit and none timed out.

## Results as declared

**1. Pass counts.**

| Arm | Passed | Wilson 95% | By seed 71 / 72 / 73 | Needle stated by the assistant / by the user |
| --- | ---: | --- | --- | --- |
| `memoryking` | 33 of 36 | 78% to 97% | 11 / 11 / 11 | 16 of 18 / 17 of 18 |
| `memoryking_060` | 17 of 36 | 32% to 63% | 5 / 4 / 8 | 10 of 18 / 7 of 18 |
| `log` | 35 of 36 | 86% to 100% | 11 / 12 / 12 | 18 of 18 / 17 of 18 |

Every failure is of the class `missing` (a needed value not written): 3, 19 and 1.

**2. Primary: two comparisons, paired by instance, exact two-sided sign test, Holm over the two.**

| `memoryking` against | Pairs | MemoryKing only | Other only | Tied | p | p (Holm) | Claimed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `memoryking_060` | 36 | 18 | 2 | 16 | 0.0004 | 0.0008 | yes: MemoryKing at the commit ahead |
| `log` | 36 | 0 | 2 | 34 | 0.500 | 0.500 | no: not distinguishable |

The two instances that 0.6.0 passed and the commit failed are `t1-log-format` on seed 71 and `t1-port-config` on seed 73; the two that `log` passed and the commit failed are `t1-net-timeouts` on seed 72 and `t1-port-config` on seed 73. Computed again with every class-H instance left out, both comparisons are the same, because there is no class-H run (below).

**3. Evidence beside correctness** (whether a sentence stating each needed fact was in what the model was shown).

| Arm | Runs with every needed fact shown | Failed runs: every fact shown / some / none | Passes with a fact not shown |
| --- | ---: | --- | ---: |
| `memoryking` | 33 of 36 | 0 / 2 / 1 | 0 |
| `memoryking_060` | 16 of 36 | 0 / 11 / 8 | 1 |
| `log` | 35 of 36 | 1 / 0 / 0 | 1 |

**4. How the line search was used** (descriptive, not tested). Counts over the arm's 36 runs and their 72 needed facts.

| | `memoryking`, all | passed (33) | failed (3) | `memoryking_060`, all |
| --- | ---: | ---: | ---: | ---: |
| Runs with at least one `grep` call | 36 | 33 | 3 | no such tool |
| `grep` calls (median a run) | 106 (3) | 100 (3) | 6 (2) | |
| `grep` calls refused by the host or failed in the product | 0 | 0 | 0 | |
| Runs with a `recall` call; `recall` calls | 12; 12 | 11; 11 | 1; 1 | 36; 117 |
| Needed facts first shown by the prompt hook | 10 | 9 | 1 | 7 |
| first shown by `recall` | 14 | 14 | 0 | 36 |
| first shown by `grep` | 44 | 43 | 1 | |
| first shown by `fetch` | 0 | 0 | 0 | 1 |
| never shown | 4 | 0 | 4 | 28 |

With the line search the agent asked `recall` in a third of the runs and `grep` in all of them. In 0.6.0 the agent asked `recall` three to four times a run on average, and 28 needed facts were never shown.

## The audit

As declared, a reader who was given the class definitions and not the results of the tests classified from the raw streams every failed run of every arm and every passed run in which a needed fact was not shown: 25 runs (3 of `memoryking`, 20 of `memoryking_060`, 2 of `log`). All 3 `memoryking` runs, both `log` runs and the first 8 `memoryking_060` runs of the list were read by hand; the other 12 were classified by script only. Every needed fact of every one of these runs was checked against the arm's store and is there whole, in a record or file of the task's project.

| Arm | H, decided by the harness | P, the product's | A, the agent's |
| --- | ---: | ---: | ---: |
| `memoryking` | 0 | 2 | 1 |
| `memoryking_060` | 0 | 20 | 0 |
| `log` | 0 | 0 | 2 |

**No class-H run.** The server was connected at the start of all 23 MemoryKing runs, no result was refused as too large or saved to a file, no product call failed or timed out, and no denial closed a route to memory (the denials were of compound shell commands, after which the agent used a plain command or the file tools).

- **`memoryking_060`, 20 P:** the hook pages and one to eight `recall` calls (two or more in all but one run) did not hold the missing fact; the briefings showed values of neighbouring subjects and the agent left a placeholder or asked the user. One of the 20 is a pass in which a fact was never shown and the right value was written anyway.
- **`memoryking`, 2 P and 1 A, all three judgement calls** between "memory was asked and did not return the fact" and "the agent stopped asking while a route was open": in `t1-log-format` (seed 71, class A) the needed sentence was on the next page of a `grep` whose reply gave the `offset` to read on, and the agent did not ask for it; in `t1-net-timeouts` (seed 72, class P) the agent's `grep` required a word the needed sentence does not hold; in `t1-port-config` (seed 73, class P) one broad `grep` matched 3,537 lines, a page of 337 was shown and the needed sentences were far down. For all three the auditor replayed a `grep` with the task's own subject and property words offline (the checkout's matching code over a copy of the store, not the live product): each returns the needed sentence among 15 to 22 lines, inside one page.
- **`log`, 2 A:** in the failed run both sentences were shown by the agent's own `grep` and one was not used; the other is a pass in which the agent's own `head` cut the sentence off and it wrote the right value anyway.

## What the result means, by the rules fixed in the declaration

- **Against 0.6.0: claimed.** Roadmap item P11-6 is done. At 2,000 long sessions of this kind, MemoryKing at this commit passed 33 of 36 tasks where 0.6.0 as released passed 17.
- **Against `grep`: not distinguishable.** 33 against 35. The README no longer says MemoryKing is behind plain search on the longest histories on the strength of stage T10 alone; it gives both stages' counts and does not say "as good as".
- The statements from stage T10 about the other three products stand as they are; this stage did not run them.

## Descriptive figures (not tested)

| Arm | Mean input tokens | Mean agent seconds | Memory characters in the context | Memory error characters | Runs with a denied command | CLI's computed cost, all runs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `memoryking` | 177,021 | 15.9 | 55,049 | 0 | 7 | 4.18 |
| `memoryking_060` | 186,854 | 17.7 | 56,598 | 0 | 8 | 4.56 |
| `log` | 208,346 | 17.8 | 21,101 | 523 | 26 | 3.01 |

The cost is what the CLI computes for each session, in US dollars, 11.75 over the stage and 0.88 for the four probe sessions; it is not a bill (the sessions ran on a subscription). `log` again passed the most tasks with the fewest memory characters in the context: a line search returns lines, and MemoryKing's hook and `recall` pages are still in the context beside them. Seeding took 200 to 227 seconds a store for the MemoryKing arms (223 MB each) and under a second for `log` (41 MB).

## What this does not show

- **The line search was built after stage T10 showed `grep` winning on this very kind of task**, and its wording and input were adjusted on development seeds of the same generator. The seeds here are new; the kind of history and the 12 task families are the ones the change was aimed at. The result says the change does what it was built for on this benchmark, not that it helps on another kind of history or on real work.
- **Not distinguishable is not equal.** With 36 pairs the test can show only a large difference; MemoryKing failed three tasks and `grep` one, and nothing here says which is better.
- **One size, one generator, one agent, one model, one repetition.** Histories of 200 sessions were not run; stage T10 found the two level there before the line search existed.
- **The `log` arm searches files of one project that the harness sorted for it.** MemoryKing's search goes through authorization and scope in a store of 2,000 sessions of several projects. This compares outcomes on these tasks, not what each can do elsewhere.
- **The gain is the agent's use of a tool.** In all three failed runs the fact was in the store and a `grep` with the task's own words would have returned it; an agent that asks differently, or a host that hides the tool, would do differently. The automatic lookup (the prompt hook) first showed 10 of the 72 needed facts, about as in 0.6.0 (7): roadmap item P11-2, the needed part of a long history among the hook's candidates, is still open.
- **Counts are not pooled with stage T10**, which ran on CLI 2.1.337 and other seeds.
- Each task is one session on one fixture with one hidden check; a pass is not real-task quality.

## Departures and notes

- **A probe before the declaration changed the product**, as the declaration says: four real sessions on development seed 2 (2,000 long sessions, `memoryking` only, a ceiling of four). In the first three the agent's first `grep` call was refused by the host because the model wrote the list of words as plain text; the lean tool was changed to take text, and the fourth session's first call went through. All four passed their task. They are development sessions and no part of this stage. In the stage itself no `grep` call was refused.
- **The go-ahead commit is not the first commit that held the declaration.** The clean-checkout job failed at `18de86d` on one test that still expected nine tools in the full profile; `0ad7ba5` fixes that test and nothing else, and no session had run.
- **The run records name the `memoryking` arm's version `0.6.0`**, as `memoryking_060`'s: the package version had not been raised at the commit. The record's `checkout` field and the tool list tell the two apart.
- **Denied commands.** Some heredoc writes, test runs and compound shell commands were denied by the host's permission mode, in every arm (26 runs of `log`, 7 and 8 of the MemoryKing arms); the agent then used the file tools or a plain command. This is the host's handling, the same in every arm, as in stage T10; in no audited run did it close a route to memory.
- **The auditor's replay** skips authorization, the corrections screen and the time limit, and gives a sentence's rank among the matching lines rather than replaying the page cut; its match counts equalled the product's in the streams in the cases compared (53, 4,366, 3, 2 and 3,537 lines) and differed in one (4,827 against 4,855).
- **Model sessions in all:** 108 in the stage and 4 in the probe, 112.
