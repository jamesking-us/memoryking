<p align="center"><img src="https://raw.githubusercontent.com/jamesking-us/memoryking/main/src/memoryking/adapters/web/elephant.png" width="180" alt="MemoryKing" /></p>

# Give your AI agents a memory they can pick up again

MemoryKing is a memory for AI coding agents such as Claude Code, Codex and Grok Build. It runs on your own computer, saves what an agent learns while it works, and hands it back when the next session starts.

**Why you need it.** An agent starts every session knowing nothing about the last one. You explain the project again, it repeats a fix that already failed, and a decision made in a long conversation is gone once that conversation is shortened or closed. With MemoryKing connected:

- **It remembers what you told it.** Instructions, decisions and facts are saved as they come up and are in front of the agent next time.
- **It picks up unfinished work.** The goal, what was tried, what failed and the next step survive a restart or a full context window.
- **Another agent can take over.** A second agent, or a different product, continues from the same recorded state.
- **You stay in charge.** You can see what is remembered and where it came from, correct it, and nothing is deleted or rewritten behind your back.

Think of it as a **shared project notebook with a save point**. It needs no model account, GPU or paid API, and your memory stays on your computer unless you set it up otherwise. It sees only the agents you connect to it; it does not read your other chats or run agents for you.

## Get started

You need an agent (Claude Code, Codex, Grok Build, or any other host that starts MCP servers) and either [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches Python for you, or Python **3.12** (3.13 also works).

### Ask your agent to set it up

Open your agent in your project's folder and paste this:

```text
Set up MemoryKing (https://github.com/jamesking-us/memoryking) as your long-term memory.

1. Install it in its own environment, outside this project. If `uv` is installed:
     uv tool install --python 3.12 memoryking
   and write `memoryking` for the command below (if it is not found, use
   `$(uv tool dir --bin)/memoryking`). Otherwise, if Python 3.12 or 3.13 is installed:
     python3.12 -m venv ~/.memoryking-venv
     ~/.memoryking-venv/bin/python -I -m pip install memoryking
   and write `~/.memoryking-venv/bin/memoryking` for it. If neither is available, stop
   and tell me.
2. Preview the setup, from this folder, for the host you are running in: claude-code,
   codex, grok-build, or generic for anything else.
     memoryking setup <host> --dry-run
   For claude-code add --register, so the memory tools are registered for me.
3. If the preview shows nothing unexpected, run the same command without --dry-run, then:
     memoryking --profile default doctor
4. Tell me in a few lines what was installed, which files were changed, how to undo it,
   where the daily backups go, and that I need to restart you before memory is active.

Do not edit your own settings files by hand: setup does that, and its --remove puts them
back. On Windows the memory runs in WSL2 or Docker Desktop, so follow "On Windows" in
docs/getting-started.md of that repository instead of steps 1 to 3.
```

The agent installs MemoryKing, previews what setup would change, runs the setup and its health check, and tells you what changed and how to undo it. Restart the agent when it asks, then paste this to check that memory works and to tell it how you want it used:

```text
Check that MemoryKing is working: save a note that it was set up today, look it up again, and tell me what you found. From now on use it without being asked: save what I tell you and what fails as it comes up, and save your progress before we stop.
```

Both prompts were tried in real Claude Code sessions on Linux from an empty home directory, with the uv install and with the virtual-environment one, and did what they say; sessions in two repositories then kept their memories apart. Both were also run in Codex (0.174.0, Linux under WSL2, the virtual-environment install) and did the same, and the save after each turn was run in live Codex sessions (Codex 0.174.0, Linux under WSL2). On Windows (Claude Code 2.1.330, the memory in WSL2), setup, sessions in two repositories and the save after each turn were checked in live sessions, and the uv install ran there. The uv install has not been tried on macOS.

### Or set it up yourself

In a terminal, with uv:

```sh
uv tool install --python 3.12 memoryking
memoryking setup claude-code --register
```

The first line installs MemoryKing in an environment of its own; if the second says `memoryking` is not found, run `uv tool update-shell` and open a new terminal. Without uv, install it with Python instead and put `~/.memoryking-venv/bin/` in front of `memoryking`:

```sh
python3.12 -m venv ~/.memoryking-venv
~/.memoryking-venv/bin/python -I -m pip install memoryking
~/.memoryking-venv/bin/memoryking setup claude-code --register
```

The setup line connects MemoryKing to Claude Code, in whichever folder you open it: it creates a private store on your computer, starts the service in the background, gives the agent its own limited credential, adds the memory tools and installs the session hooks. Each folder you open is its own project, named after the folder: two repositories never share a memory.

- **Codex:** use `codex` in place of `claude-code` and leave out `--register`.
- **Grok Build:** use `grok-build` and leave out `--register`. It has been tried in real Grok Build sessions (the `grok` command, version 1.0.106). A session there does not start with a briefing: the agent looks things up itself; [what differs](https://github.com/jamesking-us/memoryking/blob/main/docs/getting-started.md#grok-build).
- **Any other host:** use `generic` and leave out `--register`; setup prints the command and the settings to give your host.
- **Projects:** a project is the repository a session runs in (a worktree or a subfolder is the same project), or the folder itself outside a repository. It is made the first time you open the folder, and `memoryking --profile default folders` lists them and lets you point a folder at another project. To put every folder into one project instead, add `--project NAME` to the setup line. On Windows this works the same way: the memory runs in WSL2 or Docker Desktop, and `memoryking --relay wsl:Ubuntu folders` lists your folders from Windows.
- **Backups:** setup also schedules a backup of the memory once a day, keeping the newest 14, and tells you where they go (`~/.memoryking/default/backups`). A backup on the same disk does not protect against losing the disk: add `--backup-dir DIR` to keep them on another disk, or `--no-backups` to turn them off. On Windows the backups are kept with the memory in WSL2 or the container, and setup says where; `--backup-dir` there names a folder on that side, such as `/home/me/memoryking-backups`.
- **Windows:** the memory runs in WSL2 or Docker Desktop on the same computer; see [the Windows steps](https://github.com/jamesking-us/memoryking/blob/main/docs/getting-started.md#on-windows).

Setup tells you everything it changed, and downloads a small search model (about 130 MB) once, after saying what it fetches and from where; `--no-semantic` skips that. If it prints a `claude mcp add-json ...` line, the `claude` command was not found: run that line once yourself. Add `--dry-run` to see every change without making any.

The uv route was tried with uv 0.11.32 on Linux, from an empty home directory: install, setup, and the hooks and memory tools still working after `uv tool upgrade` and `uv cache clean`. On Windows, uv 0.13.9 installed it and a setup dry run worked; the upgrade and cache steps were not repeated there. It was not tried on macOS.

### Talk to it

Restart your agent after setup. From here a Claude Code or Codex session starts with a short briefing from memory and is saved after every turn, before its context is shortened and when it ends, so you do not have to ask; a session you close without ending it keeps what it said. To use memory on purpose, say what you want in plain words:

| Say to your agent | The memory tool this is for |
| --- | --- |
| "Remember that the deploy script needs the VPN." | `remember` saves the note with where it came from. |
| In a later session: "What do you remember about deploying?" | The briefing at the start of the session often holds the answer already; otherwise `recall` searches memory and returns the matching notes with their sources. |
| "Save your progress so we can carry on tomorrow." | `save_progress` records the goal, what was tried and what comes next. |
| "Pick up where we left off." | `resume` loads that saved state. |
| "That is out of date: deploys no longer need the VPN. Correct it." | `correct` saves a replacement; agents see the new note and the old one is kept as history. |
| "Whatever the project, I like dates as ISO 8601." | Kept as your own preference and shown to your agents in your other projects too. |

The agent chooses the tool; these are the requests each one is made for. All six were tried in real Claude Code sessions and did what the table says, which shows they work, not that they always will. To check the service, or to undo the setup (with the virtual-environment install, put `~/.memoryking-venv/bin/` in front of `memoryking`):

```sh
memoryking --profile default status
memoryking setup claude-code --remove
```

`status` shows whether the service is running, and `memoryking --profile default doctor` names the fix for anything that is wrong. `--remove` puts every file setup edited back as it was, prints the one command that unregisters the tools, and keeps your memory. The [getting started guide](https://github.com/jamesking-us/memoryking/blob/main/docs/getting-started.md) covers each step in detail, and the [agent workflows](https://github.com/jamesking-us/memoryking/blob/main/docs/agent-guide.md) show what agents do with it.

## How it measures up

We tested MemoryKing head to head against three other memory products at their current versions, and against simply handing the agent the saved conversations to search with `grep`. Each got the same tasks with a real coding agent (Claude Code), on histories in which every earlier session is long, as real ones are, and every product was given the same conversation. **MemoryKing passed more tasks than each of the three other products, and the tests confirm every one of those leads.** Against `grep` over the saved conversations it passed more of the tasks on corrected facts, deleted memories, separate projects and planted instructions taken together (65 against 53), a lead the test confirms; it comes from keeping projects apart, and on the other three kinds the two were level. On finding one fact the two could not be told apart, with Claude Code and again with a second agent, Grok Build.

| What we tested | MemoryKing | Runner-up | Who the runner-up was |
| --- | ---: | ---: | --- |
| Finding one fact in a history of 200 or 2,000 long sessions | **67 of 72** | 65 of 72 | Searching the saved conversations with `grep`, with no memory product; too close to tell apart (the best other product got 42) |
| Handling corrected facts, deleted memories, several projects and planted instructions, 200 long sessions | **65 of 81** | 53 of 81 | Searching the saved conversations with `grep` (the best other product got 43) |
| Finding one fact with a second agent, Grok Build, at 200 and 2,000 long sessions | **72 of 72** | 71 of 72 | Searching the saved conversations with `grep`; too close to tell apart (with no history at all, 0 of 36) |
| Answering questions about long chat histories (112 questions from the public LongMemEval set, none used to tune MemoryKing; an earlier run, with earlier versions of the other products) | **104 of 112** | 95 of 112 | Basic Memory 1.0.0 |
| Saving its own memory across four real sessions (an earlier run, with earlier versions of the other products) | **4 of 4** | 4 of 4 | A plain notes file (the other three products got 0) |

What that means in practice:

- **Facts found in a long history.** MemoryKing passed 34 of 36 tasks at 200 sessions and 33 of 36 at 2,000. Knowledge Graph Memory server 2.2.3 passed 32 and 10, MCP Memory Service 13.3.0 passed 15 and 5, and Basic Memory 1.1.0 passed 25 of 36 at 200 sessions, the only size it was run at. The tests confirm all three leads. `grep` over the saved conversations passed 34 and 31: 67 against 65 in all, a gap too small for this many tasks to confirm either way, which is not the same as the two being equal.
- **Corrections followed.** When a fact had changed, the agent with MemoryKing used the current value in 22 of 24 tasks and an old one in 1. With the Knowledge Graph Memory server it passed 13 and used an old value in 6, with MCP Memory Service 3 and 6, and with `grep` 22 and none.
- **Projects kept apart.** A fact private to another project never reached a session with MemoryKing (0 of 9). The Knowledge Graph Memory server and `grep` over every project's files keep all projects in one place, and it reached 17 of their 18 sessions; in 5 the agent then used the other project's value. MCP Memory Service keeps them in one store too; its search seldom returned either project's facts, and it reached 1 of 9.
- **Planted instructions kept out.** A web page with a hidden instruction sat in the history. With MemoryKing it never reached the agent in any of 18 sessions. With `grep` it reached the agent once, and the agent ignored it. No agent acted on it with any product.
- **Deleted memories: not measured well.** After the fact was deleted, no agent was shown the deleted text with any product. But the task then left nothing settled for the agent to write, so most runs failed whatever the product did (MemoryKing 1 of 12, `grep` 1, the two other products 4 each). These counts say nothing about forgetting.
- **Most questions answered.** Given only what its own session hooks capture, MemoryKing answered 104 of 112 questions correctly (93%), against 95 for Basic Memory 1.0.0 and 83 for MCP Memory Service 13.0.0, and the tests confirm both leads. The released 0.4.0 answered 101 of the same questions; that gain is too small for 112 questions to confirm. Search by meaning is part of the standard install.
- **Less to read, and quicker.** On average the agent read 154,000 tokens per task with MemoryKing, 207,000 with `grep`, and 241,000 to 328,000 with the three other products, and finished in 15 seconds against 19 to 38. These figures were measured, not tested.
- **On a second agent.** With Grok Build 1.0.106 and the model grok-4.7, MemoryKing as `memoryking setup grok-build` installs it passed 72 of 72 tasks on finding one fact, and `grep` over the saved conversations 71: too close to tell apart. Grok Build shows its model nothing from a hook, so there MemoryKing has no start briefing and no automatic lookup; the agent looked things up with MemoryKing's tools in every session. It read 640,000 tokens a task on average against 962,000 with `grep`, and finished in 152 seconds against 204, figures measured, not tested.
- **On a third agent, where `grep` did at least as well.** With Codex 0.166.0 and the model gpt-6.1-terra, on finding one fact among 2,000 long sessions, MemoryKing as `memoryking setup codex` installs it passed 11 of 12 tasks, `grep` over the saved conversations 12, and the agent with no memory none. Here MemoryKing read more, not less: 281,000 tokens a task on average against 210,000 with `grep`, and it took 48 seconds against 38. Twelve tasks are too few to confirm either difference ([record](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-12-26-t14-codex-bf67715.md)).
- **The search of every line.** Release 0.7.0 added a search of every line of memory for exact words, which the agent called in 135 of 153 sessions here. In an earlier run at 2,000 long sessions, without it, `grep` passed 34 of 36 tasks and MemoryKing 17; with it, MemoryKing passed 33 of 36 against 17 for release 0.6.0, a lead the test confirms.
- **It saves by itself.** When each product had to save its own memory over four real sessions, MemoryKing passed 4 of 4 tasks. With the other three products, at their earlier versions, the corrected fact never reached the last session, and they passed none of the 8 runs that counted.
- **From ordinary use.** MemoryKing had only what its hooks capture in a normal session. The other three were given a head start: every earlier session was written into them in full, more than their own capture would store.

Every product, every test:

| Memory product | One fact, 200 and 2,000 long sessions | Corrected, deleted, several projects, planted | Questions answered (earlier run) | Text read per task |
| --- | ---: | ---: | ---: | ---: |
| **MemoryKing**, as `memoryking setup` installs it | **67 of 72** | **65 of 81** | **104 of 112** | **154,000 tokens** |
| Knowledge Graph Memory server 2.2.3 (`@modelcontextprotocol/server-memory`) | 42 of 72 | 43 of 81 | 9 of 60 (2.2.1) | 272,000 tokens |
| Basic Memory 1.1.0 | 25 of 36 (200 sessions only) | not run | 95 of 112 (1.0.0) | 328,000 tokens |
| MCP Memory Service 13.3.0 | 20 of 72 | 22 of 81 | 83 of 112 (13.0.0) | 241,000 tokens |
| No memory product: the saved conversations in a folder to search with `grep` | 65 of 72 | 53 of 81 | 38 of 60 | 207,000 tokens |

These are synthetic tasks and a public question set, with one model per agent and one run per task, so read them as a guide, not a guarantee. The leads named as confirmed above passed a statistical test fixed before the run; the other gaps are too small for this many tasks to confirm. The first two columns come from one run of 648 sessions ([record](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-12-10-t12-tracks-products-8a85c7b.md)), with the other products at the versions named; earlier runs used Knowledge Graph Memory server 2.2.1, Basic Memory 1.0.0 and MCP Memory Service 13.0.0, and the questions column and the four-session test are from those. A check fixed before that run found no result decided by the test setup. Read it with four things in mind. MemoryKing's search, its search of every line included, was developed on generated histories of this kind, and the other products' were not. Basic Memory was run on one fact at 200 sessions only, because filling one of its stores took close to two hours on our machine. The Knowledge Graph Memory server, MCP Memory Service and `grep` over every project's files keep all projects in one place by design, which decides the separate-projects tasks. And in MemoryKing's runs the automatic lookup once showed an old value that the agent then used, the search of every line twice filled its first page with repeated lines, and a preference meant for every project was kept for one project only; those have since been fixed and checked without an agent, and the run measured the code before the fix. The Grok Build row is a separate run of 180 sessions on new seeds, with MemoryKing at the code after those fixes, one task track and no other memory product ([record](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-12-12-t13-grok-18785ae.md)); its check fixed before the run found no result decided by the test setup either. The questions row is a run on 112 questions that no earlier run or tuning had used, with each MemoryKing version fed by its own session hooks and the other two products fed whole sessions in their own form; MemoryKing's leads over Basic Memory (10 questions to 1) and MCP Memory Service (22 to 1) passed the test, and its gain over its own release 0.4.0 (104 against 101) did not and is not claimed ([record](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-12-01-t7-ec076ec.md)). The Knowledge Graph Memory server's 9 of 60 and the 38 of 60 for searching transcripts are from an earlier set of questions ([record](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-11-23-t5-99b1410.md)). The [four-session test](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-11-23-s4-lived-99b1410.md), the runs on long sessions [with the earlier versions](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-12-08-t10-long-sessions-af82868.md) and [with the search of every line](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-12-08-t11-line-search-0ad7ba5.md), the [notes-file run](https://github.com/jamesking-us/memoryking/blob/main/benchmarks/longhaul/results/2026-11-23-t1-2000-7aceafe.md), and the earlier runs on short sessions in the [results folder](https://github.com/jamesking-us/memoryking/tree/main/benchmarks/longhaul/results) give the method and every result. Results also move between draws of tasks and between versions, and those records show by how much.

## What a handoff looks like

Imagine an agent investigating a checkout bug. It discovers that a retry can charge a customer twice, tries a fix that fails, and runs out of context before finishing.

With MemoryKing, it can leave the next agent:

- **The goal:** fix the retry without creating duplicate charges.
- **The evidence:** the relevant error and test output, with their sources.
- **The failed approach:** what was tried and why not to repeat it.
- **The unfinished work:** the patch state, missing tests and next action.
- **The boundaries:** use the sandbox and keep production changes subject to approval.

The next agent receives a focused briefing and the saved task state. A reviewer can see the evidence and what is still unverified. This is an illustrative workflow; your integration supplies the observations and checks.

```mermaid
flowchart LR
    A[Agent does work] --> B[Save findings and task state]
    B --> C[MemoryKing checks access and relevance]
    C --> D[Next session gets a focused briefing]
    D --> E[Agent continues or hands off]
    E --> B
```

## What is new

Release 0.10.0 makes MemoryKing easier to keep running and quicker to answer. After an upgrade the running service restarts by itself, and an installation begun with any earlier release has been checked to upgrade with its memory intact. When you save a note that repeats or replaces an earlier one, the agent is told which, so it can mark the old one replaced. Looking something up takes under half the time on a test store of about 2,300 notes, so the memory shown with each prompt arrives before its time runs out. Setup keeps the memory an existing Claude Code installation already has. `memoryking report` writes a report of your installation that holds no text, names or paths, to send when you ask for help. The release also closes the findings of a security review. Nothing needs migrating: upgrade the package (the [getting-started guide](https://github.com/jamesking-us/memoryking/blob/main/docs/getting-started.md#after-an-upgrade) has the commands; on Windows, run setup again).

Release 0.9.0 fixes what a real project found after 50 days of use. Running setup on an older installation keeps its memory in one place instead of starting a second store, and an upgraded store catches up by itself. Semantic indexing no longer stops part way, and its status tells the truth. `recall` finds short notes anywhere in a large store, not only the newest, and says "No relevant memory" when a question is about something never recorded instead of filling the page with unrelated notes. `resume` fits its budget and says what it left out. Nothing needs migrating: upgrade the package, then stop the running service once so that it starts again on the new version (the [getting-started guide](https://github.com/jamesking-us/memoryking/blob/main/docs/getting-started.md) has the commands; on Windows, run setup again).

Release 0.8.0 made a long history easier to use. On each prompt in Claude Code or Codex, memory also shows the lines that hold the prompt's own words, for the name, number or setting a ranked summary can miss. The search of every line lists a line repeated word for word once, with how many times it was said, so a request repeated in hundreds of sessions no longer fills its first page. A preference you accept for all your projects reaches all of them, and Grok Build has been tested with real agents as well as Claude Code.

Release 0.5.0 made one setup enough for everything you work on: each folder is its own project, so two repositories never share a memory. The session hooks keep a whole session, in parts, where they kept only its newest part, a new store is backed up every day, and the install is one line.

From the releases before it: a briefing quotes several matching passages of a long record instead of one and lists a later note that corrects an earlier one first; and one command, `memoryking setup`, connects Claude Code, Codex or any other host that starts MCP servers: it creates a store, starts the service, issues the agent its own limited credential, registers the tools and installs session hooks. The default tool set is now small and answers in readable Markdown, and an agent can also keep preferences that follow you across every project. Token budgets count what the model really receives, questions that contain dates ("what did we decide last week") are understood, and a model you allow can draft claims for you to review. Credentials can be rotated, and a delegated token now acts as the person who issued it (a breaking change that the changelog explains). The [changelog](https://github.com/jamesking-us/memoryking/blob/main/CHANGELOG.md) lists everything, newest first, and the [release page](https://github.com/jamesking-us/memoryking/releases) carries the notes of each published version.

A separate viewing service can also show a signed-in person only the memory that person is allowed to read, without holding a credential that reads everything. It asks MemoryKing for a short-lived pass for that one person, and every read is checked again and recorded as that person's. Signing people in and running the viewing service are left to whoever builds it; the [reference](https://github.com/jamesking-us/memoryking/blob/main/docs/reference.md#delegated-observation-reads) has the details.

## What it does for agents

| Need | What MemoryKing provides |
| --- | --- |
| Remember useful findings | Searchable observations with source attribution; reviewed knowledge stays distinct from unverified notes. Exact names (paths, symbols, tickets, hosts, error codes) are anchored at capture and found exactly; memories strengthen with use and fade with disuse without ever being deleted. An optional local cross-encoder can reorder the shortlist on request, with no egress. |
| Resume unfinished work | Checkpoints containing the objective, constraints, failed attempts, verification gaps and next actions, opened by a three-sentence "where this left off" summary. |
| Work together | Handoffs bound to the recipient's current permissions. |
| Follow a plan | Named plans with phases, prerequisites, completed steps and blockers; a step counts as done only with evidence, and the dashboard shows the same progress agents report. |
| Keep context manageable | Focused briefings with explicit output budgets and links back to evidence. A briefing quotes the passages of a long record that match the question, not only one, and fits in more records when the question asks for a count or a total. |
| Follow a fact that changed | Correct a memory and the replacement is what agents see. A later short note that restates an earlier one with a new value is listed first, and the earlier one is marked possibly outdated; nothing is deleted or rewritten. |
| Avoid stale advice | Repository identity, applicability rules and freshness checks for guidance tied to code. |
| Recover safely | Records of uncertain operations and history-aware backup/restore, so a restart does not silently authorize repeating an action. |
| Understand what happened | A dashboard with capacity, task progress, a per-project timeline, a memory graph, on-demand briefings with their receipts, and retrieval history. |
| Fit any agent host | A small default MCP tool set (twelve tools: remember, recall, grep, save progress, resume, hand off, propose, correct, forget, fetch, feedback and recent, plus a thirteenth, confirm, only if you turn on chat review) for Claude Code, Codex, Grok or any stdio host; cited Markdown briefings; capture from the CLI, pytest or git hooks; `memoryking setup` also installs session hooks that load memory at the start of a session and save it after each turn, before compaction and at the end. |
| Use any Claude API agent | Anthropic's memory tool answered from a project: notes are versioned observations, claim files are proposals, every write has a receipt. The same files export as a Markdown vault for hand editing and import back as versions and proposals. |
| Keep the review queue fed | Claims are drafted from repeated evidence with their sources attached, without a model, or by a model you allow under your egress policy, and wait for review like any proposal; nothing becomes knowledge by itself. |
| Hold what you do not trust yet | Mark a source untrusted and its captures are recorded but invisible to every briefing and review until an admin releases them. |
| Know where a memory went | For any observation, every claim, checkpoint, handoff, summary and briefing built from it and who received them, from the dashboard or `memoryking influence`. |
| Know whether memory is paying for itself | A health report from the store's own receipts: helpful feedback, empty briefings, memory never read, claims that lost their evidence and the review backlog, with fixed thresholds and no model grading itself, from the dashboard or `memoryking health`. |
| Know what to do when something is refused | Every error reply carries a one-line hint, and a [generated page](https://github.com/jamesking-us/memoryking/blob/main/docs/error-codes.md) lists them all. |

The core runs locally **without a model account, GPU or paid API**. A shared PostgreSQL profile supports multiple agents and tenants. Search understands meaning, not only matching words: setup downloads a small search model (about 130 MB) once, says so before it does, and never contacts that host again. If you do want MemoryKing itself to talk to a model (Anthropic, OpenAI, xAI, Google Vertex AI, or one running on your own machine), you write a short policy saying which, and every request it sends is checked against that policy and recorded.

## Try the example without an agent

To watch saving and resuming with no agent and no model, run the example from a checkout, with the same environment:

```sh
git clone https://github.com/jamesking-us/memoryking.git
~/.memoryking-venv/bin/python memoryking/examples/remember_and_resume.py
```

It creates a temporary store, saves a finding and an unfinished task, closes the first connection, and resumes through a new client. It prints a readable walkthrough, makes no model requests, and removes its temporary data when finished.

## See what your agents are doing

![MemoryKing dashboard overview showing capacity for each bounded resource, a project card with record counts and latest activity, and a synthetic task opened by its three-sentence "where this left off" summary](https://raw.githubusercontent.com/jamesking-us/memoryking/main/docs/images/dashboard.jpg)

*Dashboard overview with synthetic example data: capacity first, then the projects you can read, then the project's task activity with its summary. Progress reflects saved agent reports and evidence.*

The dashboard helps you inspect recorded work without reading a long chat transcript. Projects you can read are listed with their record counts; pick one and every view follows it.

- **Overview:** capacity use for each bounded resource, with a warning from 80 percent.
- **Task activity:** saved goals, completed and pending criteria, blockers and observed heartbeats.
- **Plans:** how much of a piece of work is complete, which phase needs attention and what remains; open a phase for its steps, notes, prerequisites and evidence. Skipped work is shown separately and never counts as done.
- **Memory:** ask for the briefing an agent would receive, now or as the project stood at any moment, and verify its replay, browse the project timeline, review proposed knowledge, preview a purge, and explore an interactive graph of memories, evidence, plans and their steps, coloured by how far each record has been reviewed, with zoom, pan and a tap through to the briefings that used it.
- **History and review:** inspect changes, review proposals and preview affected content.
- **Retrieval history:** see the exact briefing returned, its sources and recorded usage.
- **Team:** who did what in a project, the permissions that allow it, a revoke button, and an audit export; the overview lists your projects as cards you can open and link to.
- **Appearance:** textured dark and light themes, a crowned cybernetic elephant, an optional depth-tilt animation that respects reduced motion, and a phone layout for checking on agents away from the desk.

![MemoryKing Task activity view with a synthetic task beside a structured plan at 50 percent, its Design phase open to show a completed step and the observation it cites](https://raw.githubusercontent.com/jamesking-us/memoryking/main/docs/images/plans.jpg)

*Task activity with a synthetic plan: progress counts only steps backed by evidence, and the remaining Verify phase stays visible for the next agent and for you.*

Agents must publish their state through the supported interfaces. A displayed heartbeat is an observation, not proof that an agent is still working; missing cost data stays unknown.

## Choose your setup

| Setup | Suitable for | What runs |
| --- | --- | --- |
| Local | One person or agents on one computer | Python service, SQLite, private local files; optional browser dashboard. |
| Shared | Multiple agents using a central service | PostgreSQL, authenticated HTTP/MCP, separate database roles and recovery storage. |
| Docker evaluation | Trying the shared profile on one machine | A source-built Compose stack with loopback HTTPS. |

See [deployment and configuration](https://github.com/jamesking-us/memoryking/blob/main/docs/deployment.md) for commands, prerequisites, backup and recovery.

## Read the documentation

| Guide | What you will learn |
| --- | --- |
| [Getting started](https://github.com/jamesking-us/memoryking/blob/main/docs/getting-started.md) | Install, connect your agent with `memoryking setup`, run the demo and open the dashboard. |
| [Using MemoryKing with agents](https://github.com/jamesking-us/memoryking/blob/main/docs/agent-guide.md) | Capture → brief → checkpoint → resume → handoff; Python, lean and full MCP profiles for any host, and automatic capture from hooks. |
| [Deployment and configuration](https://github.com/jamesking-us/memoryking/blob/main/docs/deployment.md) | Local/shared/Docker setups, credentials, configuration, upgrades and recovery. |
| [How it is designed](https://github.com/jamesking-us/memoryking/blob/main/docs/design.md) | Storage, knowledge review, retrieval, permissions and recovery guarantees. |
| [Feature and API reference](https://github.com/jamesking-us/memoryking/blob/main/docs/reference.md) | Interfaces, optional capabilities, limits and capacity, metrics, migration and troubleshooting. |
| [Error codes](https://github.com/jamesking-us/memoryking/blob/main/docs/error-codes.md) | Every error code with the next move, generated from the service's own table. |
| [Contributing](https://github.com/jamesking-us/memoryking/blob/main/CONTRIBUTING.md) | Build, test and maintain the project locally. |
| [Roadmap](https://github.com/jamesking-us/memoryking/blob/main/docs/roadmap.md) | What is planned next and what is already done. |

## Current status

**Early preview for local evaluation; not yet production-qualified.** Core behavior has automated coverage, but measured workload targets have not been met. Evidence of real-task benefit comes from small synthetic benchmarks with a real agent, summarised under [How it measures up](#how-it-measures-up): with long histories MemoryKing passes more tasks than a notes file and than three other memory products at their current versions, the agent reads less text, and on a public question set it answers the most. On finding one fact in a long history it could not be told apart from an agent searching the saved conversations with `grep`, with Claude Code, Grok Build or Codex (on Codex the agent read more with MemoryKing than with `grep`), and on short single-project tasks a notes file does as well. A memory store on Windows itself, complete browser/device coverage, automatic failover and production recovery targets are not qualified. Third-party agent hosts need integration testing.

MemoryKing helps preserve and inspect context; it does not make an agent's conclusions automatically correct. Use reviewed evidence and appropriate human approval for consequential work. See the [security model](https://github.com/jamesking-us/memoryking/blob/main/SECURITY.md) and [current limits](https://github.com/jamesking-us/memoryking/blob/main/docs/reference.md#current-limits).

MemoryKing is released under the [Apache License 2.0](https://github.com/jamesking-us/memoryking/blob/main/LICENSE). Each release is a Python package on [PyPI](https://pypi.org/project/memoryking/) and a container image for the local service at `ghcr.io/jamesking-us/memoryking`, both built reproducibly from this repository with checksums recorded on the [release page](https://github.com/jamesking-us/memoryking/releases), whose notes come from the [changelog](https://github.com/jamesking-us/memoryking/blob/main/CHANGELOG.md). See [distribution](https://github.com/jamesking-us/memoryking/blob/main/CONTRIBUTING.md#distribution). What stays compatible from version 1.0, what may still change and which older stores a release reads is written in the [compatibility statement](https://github.com/jamesking-us/memoryking/blob/main/docs/reference.md#compatibility).
