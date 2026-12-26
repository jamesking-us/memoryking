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
