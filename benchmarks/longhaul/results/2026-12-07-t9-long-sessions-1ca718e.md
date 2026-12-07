# Long-history benchmark: real agents on long sessions, MemoryKing at commit 1ca718e against 0.6.0 as released and four other arms (2026-12-07, Claude Sonnet via the Claude Code CLI)

Stage T9, declared in [RUNNING.md](../RUNNING.md#stage-t9-real-agents-on-long-sessions-memoryking-at-the-commit-against-060-as-released-and-four-other-arms) before the first session: track T1 (one fact, or two, stated once in an earlier session and needed now), 12 tasks, every earlier session long (`--long-sessions 70`), histories of 200 and 2,000 sessions, seeds 41 to 43, one repetition. **396 agent sessions, which is the plan; none lost, none excluded, none repeated; the reserve of 20 was not used (ceiling 416).** Every run was started from the declaration commit `1ca718e0f3969412a966223d24f770ffffa78830` with a clean tree. Counts and task names only; the stores, streams, ledger and logs stayed outside the repository.

**The reading, in one paragraph.** Two things are shown and one is not. **Shown:** with real agents, on histories whose sessions are long, MemoryKing at this commit passed 36 of 36 tasks at 200 sessions and 28 of 36 at 2,000; and it passed 17 instances that MemoryKing 0.6.0 failed and lost none to it (exact sign test, p = 0.00002), which is the change of roadmap item P10-6 seen by a real agent. **Not shown: anything about the other products on long sessions.** The declared comparisons with Knowledge Graph Memory server 2.2.1, Basic Memory 1.0.0, MCP Memory Service 13.0.0 and a notes file all pass their tests by a wide margin, and they are reported below as declared. But an audit made after the run and before this record found that the harness, not the products, decided most of those outcomes: the three products were given the noise of every tool call, which MemoryKing's own capture never stores; a search result too large for the host could not be read because the benchmark's own scope rule forbade the host's way of reading it; and the notes file could not hold the fact at all. **This record therefore claims no lead over those products on long sessions, and nothing in the README may either.** What has to change before such a comparison can be made is listed at the end.

## What ran

| Arm | What it is | What it was given |
| --- | --- | --- |
| `memoryking` | MemoryKing at commit `1ca718e` | each session **as captured** by its own session-end hook: the conversation in parts of about 2,048 characters and the user's turns as a record of their own; tool results are not stored |
| `memoryking_060` | MemoryKing 0.6.0 as released (from PyPI, pinned) | the same |
| `mcp_memory` | Knowledge Graph Memory server 2.2.1 | every session **written in full** through its own write tool: one entity a session, one observation a turn, tool turns included |
| `basic_memory` | Basic Memory 1.0.0, at 200 sessions only | every session written in full as one note, tool turns included |
| `mcp_memory_service` | MCP Memory Service 13.0.0 | every session written in full through its own store tool, tool turns included |
| `notes` | a notes file, no memory product | the notes file of the documented construction |

Basic Memory **could not be seeded at 2,000 sessions within the limit** (a 200-session store took 6,487 to 17,686 seconds on this host); it has no runs there, and that is not a loss. Seeding seconds, store sizes and the store checks of every arm are in the [declaration](../RUNNING.md#seeding-measured-before-the-declaration). The agent, its limits and its isolation were the same in every arm: the Claude Code CLI 2.1.337 headless with `claude-sonnet-5-5`, at most 60 turns, 900 seconds, four runs at a time in the declared shuffle. No run reached the turn limit or the timeout.

## Results as declared

Passes of the hidden check (Wilson 95% interval; it treats runs as independent):

| Arm | 200 sessions | 2,000 sessions | Both | Runs with every needed fact shown to the model |
| --- | --- | --- | --- | --- |
| `memoryking` | 36 of 36 | 28 of 36 | 64 of 72 (80% to 94%) | 60 of 72 |
| `memoryking_060` | 29 of 36 | 18 of 36 | 47 of 72 (54% to 75%) | 44 of 72 |
| `basic_memory` | 4 of 36 | not seeded | 4 of 36 (4% to 25%) | 3 of 36 |
| `mcp_memory` | 2 of 36 | 1 of 36 | 3 of 72 (1% to 12%) | 1 of 72 |
| `mcp_memory_service` | 0 of 36 | 1 of 36 | 1 of 72 (0% to 7%) | 1 of 72 |
| `notes` | 0 of 36 | 0 of 36 | 0 of 72 (0% to 5%) | 0 of 72 |

Every failure is of the class `missing`. By who stated the fact, `memoryking` passed 35 of 36 where the assistant stated it and 29 of 36 where the user did; `memoryking_060` 30 and 17.

**Primary, `memoryking` against each other arm, paired by instance, exact two-sided sign test, Holm over four:**

| Against | Pairs | MemoryKing only | Other only | Tied | p | p (Holm) |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| `basic_memory` | 36 | 32 | 0 | 4 | 5 × 10⁻¹⁰ | 5 × 10⁻¹⁰ |
| `mcp_memory` | 72 | 62 | 1 | 9 | 1 × 10⁻¹⁷ | 3 × 10⁻¹⁷ |
| `mcp_memory_service` | 72 | 63 | 0 | 9 | 2 × 10⁻¹⁹ | 7 × 10⁻¹⁹ |
| `notes` | 72 | 64 | 0 | 8 | 1 × 10⁻¹⁹ | 4 × 10⁻¹⁹ |

**Secondary, at each size:** at 200 sessions 32 to 0, 34 to 0, 36 to 0 and 36 to 0 in the order of the table; at 2,000 sessions 28 to 1 (`mcp_memory`), 27 to 0 (`mcp_memory_service`) and 28 to 0 (`notes`). Every one passes after its correction.

**In the declared terms all four primary comparisons are established. They are not claimed**, for the reasons of the next section: a test can only say that two arms differ in this configuration, and the audit shows that what differed was mostly the configuration.

**Secondary, `memoryking` against `memoryking_060`** (its own family): 72 pairs, 17 instances passed by `memoryking` only, none by 0.6.0 only, 55 tied, p = 0.00002; at 200 sessions 7 to 0 (p = 0.016), at 2,000 sessions 10 to 0 (p = 0.002). Evidence: every needed fact was shown in `memoryking` and not in 0.6.0 in 18 instances, and the other way round in 2. In 15 of the 17 instances 0.6.0 lacked a fact that `memoryking` showed. Both arms were seeded the same way from the same sessions, so this comparison is not touched by the faults below; its own limit is under "What this does not show".

## Why the other arms failed: the audit

Made after the run from the saved streams and from copies of the stores, with no model. **No failed run of the four other arms had every needed fact in what the model was shown**: none failed by ignoring what it saw. The fact was present in every store of the three products (all 72 instances checked, 36 for Basic Memory), and in no notes file.

| Arm | What happened |
| --- | --- |
| Knowledge Graph Memory server 2.2.1 | Its search returns whole entities, and an entity here is a whole session of about 426 observations. A search that matched returned 0.7 to 5.6 million characters. **The host refused a result as too large in all 36 runs at 200 sessions and 26 of 36 at 2,000**, saved it to a file and told the agent to read that file; the benchmark's scope rule forbids reading outside the working directory, so no agent read it (47 said so, 16 tried and were denied). At 2,000 sessions the host also reported the connection closed in 34 runs, in 33 of them on reading the whole graph (65 million characters; the server itself answers that in under two seconds). With the product's own limits on a result, the fact was shown in none of 12 test queries: they keep the oldest matches and an entity's first observations. |
| Basic Memory 1.0.0 | The agent's own calls failed on arguments in 10 runs (a time window over a year, two options that exclude each other); results were too large for the host in 6; the rest returned excerpts without the fact. In 24 test queries the note that holds the fact was among the hits in 12 and the fact was in the excerpt in none: the excerpts shown were lines of tool output. |
| MCP Memory Service 13.0.0 | No error. Search returned other chunks ahead of the one with the fact (shown in 6 of 24 test queries); in 12 runs the agent never searched, after its start hook showed four recent chunks. |
| Notes file | **The file holds exactly one session, the project's newest, in every instance**: a long session fills the construction's size limit. It never held the fact. 0 of 72 is a property of the construction, not a measurement. |

**Three faults of the harness, all found by the audit and none known when the stage was declared:**

1. **The three products were given every tool turn; MemoryKing was not.** "Written in full" was declared as generous to them. On long sessions it is the opposite: 71 of a session's turns are tool output (test logs, diffs), a session is about 23,800 characters for them and about 14,300 as MemoryKing's hook captures it, and their stores hold thousands of lines of that output where MemoryKing's hold none. The excerpts and chunks that outranked the fact in Basic Memory and MCP Memory Service were mostly such lines.
2. **The long-session filler states the task's own value in draft lines.** The generator rule that a "draft, not confirmed" or TODO line never carries a task's current value (amendment 11) is not applied when a session is lengthened: at 200 sessions 26% of those lines for the task's slots carry the current value, against none in short sessions. Those lines are tool output, so only the three products' stores hold them. One run passed on them without being shown the fact (`mcp_memory`, `batch-export`, seed 43, 2,000 sessions: the agent called its values guesses); it is the one instance another arm passed and `memoryking` failed.
3. **The scope rule closes the host's way of reading a large tool result.** It applies to every arm alike and only bites where a product returns very large results, which here is the Knowledge Graph Memory server in nearly every run.

## MemoryKing's own results, closer

- **Where its facts came from.** The prompt-time hook showed 69 of the 72 needed facts at 200 sessions and 43 at 2,000; `recall` alone showed 1 and 19.
- **Its 8 failures, all at 2,000 sessions.** In 6, one of the task's two facts was never shown (`batch-export` seeds 41 and 43, `cache-ttl` 41, `id-format` 41, `date-style` 42, `log-format` 43). In 2, both were shown and the agent did not use them (`export-delimiter` and `id-format`, seed 43: it judged that memory held the value only for other components). The first kind is roadmap item P11-2.
- **Passes that were not earned by memory.** In 6 of `memoryking`'s 64 passes (and 3 of 0.6.0's 47) one of the two facts was not shown, and the agent's value was right all the same, in most because another component in the history has the same value. So 64 of 72 overstates what memory carried; 60 of 72 runs had every fact shown, and 58 of those passed.

## Descriptive figures (not tested)

Medians per run; the difference is the median paired difference against `memoryking` by instance. Input tokens are uncached plus cache read plus cache write.

| Arm | Size | Input tokens | Output tokens | Agent seconds | Memory characters | Difference in input tokens | Runs with a denied command |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `memoryking` | 200 | 137,980 | 1,175 | 11.5 | 38,022 | | 4 |
| `memoryking` | 2,000 | 144,096 | 1,318 | 13.9 | 42,388 | | 7 |
| `memoryking_060` | 200 | 136,224 | 1,160 | 11.6 | 35,276 | −379 | 6 |
| `memoryking_060` | 2,000 | 141,100 | 1,390 | 13.6 | 37,997 | −5,046 | 9 |
| `mcp_memory` | 200 | 333,382 | 3,042 | 25.6 | 57,162 | +198,244 | 17 |
| `mcp_memory` | 2,000 | 245,988 | 2,485 | 22.6 | 32,446 | +87,204 | 4 |
| `basic_memory` | 200 | 242,126 | 2,752 | 26.7 | 33,994 | +104,880 | 5 |
| `mcp_memory_service` | 200 | 171,332 | 1,268 | 12.9 | 40,974 | +48,190 | 5 |
| `mcp_memory_service` | 2,000 | 139,896 | 1,336 | 13.8 | 25,364 | +1,703 | 5 |
| `notes` | 200 | 104,232 | 994 | 9.6 | 19,787 | −26,287 | 3 |
| `notes` | 2,000 | 117,756 | 1,244 | 10.5 | 19,780 | −37,918 | 10 |

"Memory characters" counts the text of a refused or failed memory call too, so for the Knowledge Graph Memory server and Basic Memory it is partly error text. The report's "Read" column says 72 of 72 for every arm and says nothing here. The CLI's computed cost over the 396 runs was US$42.98 (not a bill; the sessions ran on a subscription): `mcp_memory` 12.72, `mcp_memory_service` 7.78, `memoryking` 6.47, `memoryking_060` 5.96, `basic_memory` 5.44, `notes` 4.61. Most denied commands were shell forms the allowed list does not cover; 15 of the Knowledge Graph Memory server's were attempts to read the saved result.

## What this does not show

- **Nothing about the other products on long sessions**, for the reasons above. Their figures here are those of this configuration. With short sessions, at 200 sessions, the same products passed 11, 12 and 5 of 12 and a notes file 11 of 12 ([earlier records](README.md)).
- **How much of MemoryKing's result, and of its gain over 0.6.0, holds on real sessions.** The generated long sessions of one project share most of their text: in a session that holds a needed fact, a median of 96% of the distinct sentences also occur in another session of the same project, and the fact is almost the only text of its own. The P10-6 change was built on this generator ([its record](2026-12-06-offline-parts-apart-p10-6-c25e463.md) says so), and a product that drops repeats is favoured by it. A history that repeats less was not measured in this stage. **Measured afterwards, offline** ([record](2026-12-07-offline-long-sessions-generator-p11-4.md)): with filler that repeats about as much as short sessions do, the prompt hook carries 78 of 120 needed sentences at 200 long sessions instead of 110, and 38 instead of 79 at 2,000, and the lead over 0.6.0 falls to 4 and 5 sentences. This stage's histories flattered both MemoryKing's result and that change.
- One model, one agent, one repetition, 12 synthetic tasks on three seeds. A pass is a hidden check passed in that run; it is not evidence of quality in production.

## Departures and notes

- During the run, a fault check written for this stage printed the evidence fields ("was the fact shown") of three Basic Memory runs before the stage had ended. No run was excluded, repeated or reordered on it, and no pass or fail was read before the last run ended.
- The declaration describes a long session as about 14,000 characters; that is its conversation. With its tool turns, as the three products were given it, it is about 23,800.
- The fault reading of the first wave (12 runs) and of the whole stage found no harness fault of the declared kinds: every run has its result event, the arm's own tool server connected and no other, the hook events of both MemoryKing arms and of the two plugins, the session's records in the MemoryKing stores, and a clean checkout at the declared commit.

## What follows

A comparison of products on long sessions needs a new stage, declared anew on new seeds, after these changes to the harness (roadmap item P11-4): the three products are given what MemoryKing's capture keeps (the conversation, without tool output), or each exactly what its own capture would keep; a lengthened session obeys the rule that filler never states a task's current value; the agent may read a tool result the host saved to a file; the Knowledge Graph Memory server is written in a shape its search can return; the notes arm is replaced, or built so that it can hold the fact; and the generated sessions of one project repeat less of each other. Until then the published comparisons with other products remain those of the short-session stages.
