# The store's own line search against a grep of the transcripts, roadmap item P11-6 (offline, scripted reader, no agent)

**What this is.** A measurement of roadmap item P11-6, the line search (`grep` in the lean tools, `memory_grep` in the full catalog, `memoryking grep` on the command line), on seeded long histories. Every figure here is an implementation measurement: a scripted reader on synthetic histories, no agent and no model call of any kind. It says what a search put in front of a reader, not whether a real agent would ask so or use it, and it is not evidence of real-task quality. A stage with real agents comes later and is not part of this item.

## The reader's rule, fixed before any result

This section was written and committed with the reader (`benchmarks/longhaul/grepprobe.py`, `searches`) before any measurement below was run or looked at.

**Searches, from the task prompt alone.**

1. The thing the prompt says to follow (the words after "settled for", up to the full stop), a leading article dropped. A phrase of one or two words is one search; a longer one is one search for each two consecutive words ("gateway retry policy" gives "gateway retry" and "retry policy").
2. Each function name the prompt gives, read as `careful_query` reads them (a backticked call `name(`, or a backticked name with an underscore), alone and as written (`write_orders`).

Each search is one phrase that must be on the line. Nothing from the history, a needle or an answer is used.

**What the reader reads.**

- `grep`: each search through MemoryKing's line search, its first page only, at the default budget (8,000 tokens), newest first. The reader is shown the union of those pages.
- `grep, every page`: the same searches, every page read (what the search can reach at all).
- `file grep`: the same searches as a fixed-string, case-insensitive grep over the `log` arm's files of the task's project, as `--content conversation` writes them (the user's and the assistant's turns and failed tool calls: what MemoryKing's session-end hook is given to keep). The newest file first, lines in file order, `path:line` lines taken while they fit the same budget (8,000 tokens at three characters a token, 24,000 characters).
- `file grep, every line`: every matching line of the files.

A needle is carried when its sentence is in the text the reader was shown, compared on letters and digits only (`hookprobe.carried`), exactly as `hookprobe` counts the hook and `recall`.

**Beside it**, from `hookprobe` on the same seeded stores with the product as committed here: the prompt hook as installed (`hook`), one `recall` with the whole prompt (`recall_prompt`) and one with the careful query (`recall_careful`).

**Cells.** Track T1, development seeds 1 to 5, generators 1 and 3, `--long-sessions 70`, histories of 200 and 2,000 sessions. If the line search's every-page carry is below the file grep's every-line carry, that is reported as it is and the reader is not changed.
