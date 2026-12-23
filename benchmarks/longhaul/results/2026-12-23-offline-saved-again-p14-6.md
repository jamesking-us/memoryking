# What a save says it repeats or replaces, roadmap item P14-6 (offline, scripted saves, no agent)

**What this is.** Notes saved with the lean `remember` tool on a store with planted repeats and changed values, and which earlier notes the reply names. The store is **synthetic, not the field store**: the short-notes store of [P13-3](2026-12-18-offline-short-notes-p13-3.md) (2,295 notes, made from a seed), with 20 facts planted in it for development seeds 1 to 5 and 16 other facts for seed 41. No agent and no call to a language model. It says what the reply names, not whether an agent then acts on it. The machine was shared and busy (load average 3.7 to 5.4), so times are an upper picture, not a benchmark of the product.

## Outcome, plainly

| Saved note | Seeds 1 to 5, named | Seed 41 (held back), named |
|---|---:|---:|
| An earlier note's text again, from another source | 100 of 100 | 16 of 16 |
| The same sentence with small edits | 100 of 100 | 15 of 16 |
| The same fact in other words | **0 of 100** | **0 of 16** |
| The same sentence with another value | 100 of 100 | 15 of 16 |
| Another value, worded as an update usually is | 100 of 100 | **11 of 16** |
| Something close (another environment, property or thing): nothing should be named | 0 named of 100 | 0 named of 16 |
| An unrelated note of the store's own kind: saves with a false alarm | 6 of 1,000 | 0 of 200 |

- The rule was written against the 20 development facts, so their 100 of 100 says that it does what it was made for. **Seed 41 is the fair figure.** It was run once, after the last change to the rule.
- Seed 41's misses: one planted fact landed in a note whose source is a web page, and such notes are never named by design; that is the miss in the second and fourth rows and one of the five in the fifth. The other four are updates that name their subject with other words or in another shape: "Shortened the partners' access tokens to 2 hours, as security asked", "Changed the stock sync job from every 15 minutes to every 5 minutes", "Database migrations are now applied on Sundays, when traffic is lowest", "Raised the limit for webhook payloads to 1 MB for the order events".
- Unrelated notes come from a few templates, so some truly repeat a sentence or give a setting another value: 101 of the 1,000 saves named something (161 records, 152 of them true by their text) and 21 of 200 on seed 41 (36 records, all true). A script decides "true by its text" from the templates.
- Of all false alarms on seeds 1 to 5 (12 records in 9 saves), most are two sentences that differ in a few common words ("as it is after the migration", "as it is when the user is back") or two settings whose names share all but one word.

## Time

The whole `remember` call with the check and without it, in turn, 150 saves each, SQLite, the service in its own thread; two runs of each. Without the check is what a save did before.

| Store | Without, median / p95 | With, median / p95 | Longest with |
|---|---:|---:|---:|
| 2,295 notes | 28 / 39 and 31 / 56 ms | 89 / 183 and 97 / 197 ms | 216 ms |
| 20,000 notes | 33 / 57 and 31 / 59 ms | 212 / 274 and 200 / 251 ms | 307 ms |

The check stops after 150 ms between two steps, and the client waits one second at most. On 2,295 notes 248 of 1,600 checks stopped at that bound; on 20,000 notes 241 of 320 did. What is found is then what was found so far: on seed 1 with 20,000 notes, 20 of 20 exact repeats, 18 of 20 near ones, 18 of 20 changed values and 17 of 20 worded as an update.

The reply is one line, as before, when nothing is named. When something is, it had 361 characters at the median and 804 at most.

## Tried and not kept

- **Closeness in meaning**, with the installed embedding model, for repeats in other words. On the 20 development facts the median closeness of a fact and the same fact in other words was 0.79, and of a fact and the note about something near it 0.80. A cut-off above every near note found 3 of 20, for one more model run at every save.
- **Asking the index for "most of the words" of every sentence at once.** Half the store matches a few common words. The narrow searches now go first and the loose ones last, so a large store loses only the loose ones.

## Reproduce

```bash
.venv/bin/python benchmarks/longhaul/repeats.py --work /tmp/repeats --json /tmp/repeats.json
.venv/bin/python benchmarks/longhaul/repeats.py --work /tmp/repeats --seeds 1 --time 150 --notes 20000
```

Not measured: PostgreSQL (the same cases are tested there, not timed), stores in use, and what agents do with the reply.
