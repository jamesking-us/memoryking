# Getting started

This guide takes you from an installed package to an agent that remembers, with one command. No model account, Docker or Node installation is needed for this route.

To have your agent do these steps for you, paste the prompt under [Ask your agent to set it up](../README.md#ask-your-agent-to-set-it-up) in the README; it runs the same commands, with a preview first.

## 1. Install

The shortest route needs one tool, [uv](https://docs.astral.sh/uv/getting-started/installation/), which also fetches Python 3.12 when the computer has none and keeps MemoryKing in an environment of its own:

```sh
uv tool install --python 3.12 memoryking
memoryking --version
```

This puts the `memoryking` command in uv's tool directory (`uv tool dir --bin`, usually `~/.local/bin`); if the command is not found, `uv tool update-shell` adds that directory to your shell's `PATH` (open a new terminal afterwards). The commands in this guide are written for the manual route below: with uv, leave out `.venv/bin/` (`memoryking setup claude-code`) and write `memoryking` for `.venv/bin/python -m memoryking`.

The hooks and the memory tools that setup writes call `memoryking` by name, or, when you ran it by its full path because the command is not on your `PATH`, the full path of the tool's own Python inside uv's tool directory. Neither points into uv's cache, so `uv cache clean` does not affect them, and `uv tool upgrade memoryking` keeps them working. The service that is still running the old code restarts by itself at the next use, when MemoryKing started it (see [after an upgrade](#after-an-upgrade)). `pipx install memoryking` works the same way.

What was tried: uv 0.11.32 on Linux (x86_64), from an empty home directory. It installed the released 0.4.0 package both with a Python 3.12 present and with none (uv fetched its own), `memoryking setup` ran with a stand-in `claude` command, and the hooks, the memory tools and the service started on demand all answered after `uv tool upgrade` (to a newer build made locally) and after `uv cache clean`. pipx 1.19.2 was tried the same way for install and upgrade. macOS and Windows were not tried; on Windows follow [the Windows path](#on-windows) below.

### Or with a virtual environment

Use Python 3.12 (3.13 also works for the core install); the reference patch is recorded in [`.python-version`](../.python-version). The local service is exercised on macOS. Linux containers are exercised separately. On Windows, follow [the Windows path](#on-windows) below instead.

```sh
python3.12 -m venv .venv
.venv/bin/python -I -m pip install memoryking
.venv/bin/python -I -m pip check
git clone https://github.com/jamesking-us/memoryking.git && cd memoryking
```

This installs the released package from PyPI (`0.10.0`). The checkout is for the examples and tools in this guide; the installed service itself does not need it. To pin the wheel by hash, use the `install` line from the release's `RELEASE.json` on the [release page](https://github.com/jamesking-us/memoryking/releases). To build from source instead, install the locks and the checkout as the [contributing guide](../CONTRIBUTING.md) describes, or use the [release wheel or container image](deployment.md#release-build).

## 2. Connect your agent

```sh
.venv/bin/memoryking setup claude-code
```

Use `codex` instead of `claude-code` for Codex, `grok-build` for Grok Build (see [Grok Build](#grok-build) below for what differs), or `generic` for any other host that launches MCP servers over stdio. In one run this:

1. creates a store under `~/.memoryking/default` (and a profile named `default`) if you have none, and starts the service in the background; from then on the bridge and the command line start it again whenever it is not running, so you never run `serve` yourself;
2. issues one agent credential, `agent`, with the capabilities the memory tools use and no expiry: `capture` (remember, correct, propose, forget, feedback), `read` (recall, grep, resume, fetch, recent), `checkpoint` (save_progress) and `handoff` (hand_off). It has no `review` or `admin`, so the agent cannot approve its own proposals or change policy. The credential is granted on a project when a folder is first opened (see [Projects](#projects-one-per-folder)), the folder you run setup in first;
3. registers the small ("lean") MCP tool set with the host. For Codex that is a marked block in `config.toml` under `CODEX_HOME` (`~/.codex` when that is not set), and for Grok Build the same in `config.toml` under `GROK_HOME` (`~/.grok`); an existing `[mcp_servers.memoryking]` entry is kept as it is, and setup goes on with the store it uses (see [An existing installation](#an-existing-installation) below). For Claude Code the command to register it (`claude mcp add-json --scope user memoryking '{...}'`) is printed for you to run, because MemoryKing does not edit Claude Code's MCP file (add `--register` and, when the `claude` command is on your PATH, setup runs that command for you). The tools are registered where the hooks are: for your user, so they are there in every folder you open, or, with `--scope project`, for that one directory (`--scope local`, run in it). An entry Claude Code already has is read and kept, and setup goes on with the store it uses. Before 0.4.0 the command named no scope, so Claude Code registered the tools only for the directory setup was run in; run setup again to have them everywhere. It sets `alwaysLoad` so Claude Code keeps the memory tools in every prompt instead of listing them by name only and loading one when the model searches for it (a model that never searches would never save anything); for `generic` it prints the command and the `mcpServers` JSON;
4. installs the session hooks (Claude Code and Codex; Grok Build gets the save hooks only, see [Grok Build](#grok-build)) so a session starts briefed and is saved after each finished turn, before compaction and at its end, without the model having to decide anything. The start briefing opens with a short note that names the memory tools and says to save an instruction, a decision, a fact it was told or a failed approach as soon as it has one, followed by what memory holds: the user's own recent words, how the last session ended, pins and constraints. The hooks run as the same agent as the tools, in your home directory's host settings (for Codex, `CODEX_HOME`) rather than in the project's shared file. Because that file is per user, the hooks apply to every folder you open on that host; each folder is its own project (see [Projects](#projects-one-per-folder)). With `--project NAME` instead, they all save into that one project. Add `--scope project` to put the hooks in this directory's host file instead, or `--no-hooks` to skip them. Add `--no-turn-hook` to leave out the save after each turn, or set `MEMORYKING_TURN_HOOK=off` to turn it off for one session. A user-wide hook stays silent in a directory that has hooks of its own, so a directory set up with `--scope project` is briefed and saved once, by its own hooks, whether or not a user-wide setup exists;
5. schedules local backups of a store it creates: one a day, the newest 14 kept, in `~/.memoryking/default/backups` beside the store, and waits for the first. The summary says so, and that a backup on the same disk does not protect against losing the disk: `--backup-dir DIR` puts them elsewhere (another disk or a synced folder), and `--no-backups` leaves them off. Running setup again on a profile that has no backups, such as one made by hand, turns them on and says so; settings already there are kept. The control directory is not part of a backup and needs a copy of its own (see [Backup and recovery](deployment.md#backup-and-recovery), which also covers restoring);
6. downloads and turns on the semantic-search model (see [step 6](#6-semantic-search-already-on); `--no-semantic` skips it) and prints a short summary, including the command that undoes it.

It also says whether the exact tokenizer is installed. Setup installs no Python package itself: when it is missing, token counts are a disclosed estimate, and the summary gives the command that adds it (the `tokenizers` extra of the same version).

Run it again and nothing changes. `--dry-run` prints every change, including the exact file contents, without making any. `memoryking setup claude-code --remove` (with the same `--project NAME` if you used one) puts every file it edited back byte for byte (and deletes the ones it created); it keeps the store, the credential, the scheduled backups and their setting (and says so), and `memoryking --profile default stop` stops the service. Setup refuses, before creating anything, a location whose socket path would exceed the 100-byte limit (`--data-dir` chooses another).

**Codex: review the hooks once.** Codex (0.129.0 and later) runs a new or changed hook only after you have reviewed it. After setup, start Codex, type `/hooks`, and trust MemoryKing's hooks there; until you do, the memory tools work but sessions are neither briefed nor saved, and Codex gives no error. `memoryking doctor --host codex` says whether that is done. Setup does not do it for you, because the decision is yours.

### An existing installation

Setup is also the way to bring an older installation up to date. When Codex's or Grok Build's `config.toml` already has a `[mcp_servers.memoryking]` entry, or Claude Code a server named `memoryking`, written by an earlier setup or by hand from an older guide (`python -m memoryking.adapters.stdio --socket ... --credential ... --project ...`), setup reads it and goes on with what it uses instead of creating a new store:

- **the store** the entry reaches (its socket's directory, or the store of the profile it names). When no profile names that store yet, setup adds one for it (`default`, or the name given with `memoryking --profile NAME setup ...`) and the agent profile beside it; no store is created and the store's files are not touched;
- **the credential** the entry runs with: the hooks run with the same one, so what the tools save is what the hooks show. When it lacks a capability the memory tools now use, its grant is restated with it; the credential itself does not change;
- **the project** the entry names (or a project per folder, for an entry that uses one).

It then adds only what is missing: the hooks, scheduled backups (beside the store, as for a new one), the semantic-search model when semantic search is on, and it says whether the exact tokenizer is there. The entry itself is left exactly as it is. The summary's `existing installation:` line says which entry was found and what setup uses from it, and `--dry-run` shows the same before anything is written. `--remove` takes out what setup added (the hooks; the entry was never written by it) and keeps the store, the profiles and the backups.

Setup refuses, and says why, rather than guess: when the entry names a store, profile or credential that is not there any more (`existing_store_missing`), when it is a MemoryKing command but which store it uses cannot be told (`existing_entry_unresolved`), when its store belongs to another profile than the one asked for with `--profile` (`existing_entry_other_profile`), or when `--project` asks for another project than the entry's (`existing_entry_differs`). In each case nothing is written; fix or delete the entry, or run setup with the entry's profile. An entry that is not a MemoryKing bridge command at all is kept, and setup prints the command to use instead.

**Claude Code** can have the entry in three places, and setup reads all of them (it never writes them): for you in every folder (`claude mcp add --scope user`, kept in `~/.claude.json`), for you in one folder (what `claude mcp add` does when no scope is given, kept in the same file under that folder), and in a folder's shared `.mcp.json`. With `CLAUDE_CONFIG_DIR` set, `.claude.json` is read there. Which one counts depends on where the hooks go:

- **An entry for every folder**: the hooks use its store, credential and project, as above.
- **An entry for one folder only**: its store and credential are used for every folder, but its project stays that folder's. The hooks file each folder as its own project as usual, that folder is recorded as the project its entry names (`memoryking folders` shows it as pointed), and setup prints, or with `--register` runs, the command that adds the tools for your other folders. Other folders with an entry of their own on the same store keep their projects in the same way. `--project NAME`, with the entry's project, uses that one project everywhere instead. Run in a folder without an entry on a machine with no `default` profile, setup still finds the store through another folder's entry.
- **With `--scope project`** the folder's own entry is followed exactly, project included; when there is only one for every folder, its store is used, and `--project` may name another project of it.

Setup also refuses when this folder's own entry and the one for every folder use two different stores (`existing_entry_unresolved`), when one folder's entry uses another profile than the `default` one you already have (`existing_entry_other_profile`; use `--profile`, or `--scope project` for that folder alone), and when a `.mcp.json` names a store inside its own folder, since that file may have come with a repository. When an entry cannot be followed (a file that is not in the documented form, a command setup does not know, a remote server), setup says so first, with the store it would use or create, and goes on: try `--dry-run`, and stop there if that is not the store you want. Servers that come from a plugin, a claude.ai connector or an organization's managed configuration are not looked at. `memoryking doctor --host claude-code` lists the entries and the hooks in the current folder and checks that they use one store. This follows Claude Code's documentation as of 22 December 2026.

On Windows the same happens with the entry on the Windows side and the store in WSL2 or the container: see the [deployment guide](deployment.md#windows).

The service rebuilds a word index left in an older version's format by itself, in batches, when it starts (`memoryking reindex` is no longer needed after an upgrade, and still starts it at once). Until it finishes, `grep` answers by reading the records the rebuild has not reached and says so in its reply; `status` and `doctor` show the progress. `memoryking doctor` lists the hooks each host has, and warns when a host has the memory tools but no hooks; `memoryking doctor --host codex` checks that Codex's hooks and memory tools use the same store, and `--replay-hooks` replays two Codex sessions through the installed hooks.

### After an upgrade

Upgrade the package the way you installed it (`uv tool upgrade memoryking`, `pip install -U memoryking`), after a backup if you may want to go back: a newer release can move the store to a newer format. The service that is running still has the old code. The next session, memory tool session or command that uses the profile sees that and restarts it on the new version, once, after the requests it has in hand; nothing has to be stopped by hand. A session that is open during the upgrade keeps its memory tools on the old package until you start a new one.

These you restart yourself, and `memoryking --profile default status` and `memoryking --profile default doctor` name the running version, the installed one and the step:

- a service you started with `memoryking serve`, or that a supervisor or a container runs: restart it the way you started it (a container from the new image);
- on macOS, a service that a release before 0.10 started: run `memoryking --profile default stop` once. Later upgrades need nothing;
- a service that could not be restarted: the hooks and commands say so, keep using it and try again after ten minutes. `memoryking --profile default stop` settles it at once.

A service newer than the package is never replaced by the older one.

### Grok Build

`memoryking setup grok-build` does the same for Grok Build 2.0, the `grok` command: the store, the agent credential, the memory tools in `~/.grok/config.toml`, the save hooks in `~/.grok/hooks/memoryking.json`, each folder its own project, backups, `--dry-run` and `--remove`. It has been tried in real Grok Build sessions with `grok` 1.0.106 (the version Grok Build 2.0 reports) on Linux.

One thing works differently. Grok Build does not pass what a hook prints to its model, so a session does not start with a briefing and a prompt brings nothing back by itself. Setup therefore also writes a short rule, `~/.grok/rules/memoryking.md`, which Grok Build reads into every session: it tells the model to look up earlier work with the memory tools when it starts and to save as it goes. The hooks still save every session. Grok Build runs hooks in a folder only after you trust it, so answer its trust question (or type `/hooks-trust`) the first time you open a folder. `memoryking doctor --host grok-build` shows what is set up and what Grok Build loads. A headless run (`grok -p`) may use the memory tools only when started with `--always-approve`.

### Projects: one per folder

Setup without `--project` files memory by folder. A session's folder is the repository it runs in: every worktree and subdirectory of a repository is the same folder, found by looking for `.git` upward (no `git` command is needed), and outside a repository it is the directory itself. The first time a folder is seen, by the session-start or prompt hook, a save hook or the memory tools, it gets a project named after it (`my-app`), and the agent is granted on that project with exactly the capabilities above. A folder never joins an existing project by name: if `my-app` is already a project of another folder, or one you made with `--project`, or holds records, the new project is `my-app-` and six characters taken from the folder's path. Which folder is which project is kept in `folders.json` in the profile's control directory (`~/.memoryking/default/control`), next to the credentials, not in the memory itself.

```sh
.venv/bin/memoryking --profile default folders                          # list folders and projects
.venv/bin/memoryking --profile default folders point ~/work/api shared  # use project "shared" for it
.venv/bin/memoryking --profile default folders remove ~/work/api        # forget the entry
```

`point` is the one way a folder joins a project that exists: it grants the agent on it (making it when new). `remove` forgets the entry only; the project, its memory and the agent's access stay, and the folder gets a new project, under a new name, the next time a session opens it (point it back to keep the old one). Which folder the memory tools use: the bridge takes the directory Claude Code names in `CLAUDE_PROJECT_DIR`, and otherwise the directory the host started it in; the hooks use the `cwd` the host sends them.

Limits: this is for the local store on macOS and Linux with Claude Code, Codex, Grok Build or a host that starts the tools in the session's folder. With the shared PostgreSQL profile `--project NAME` is still required and setup without it stops with `per_folder_unsupported`; Windows works as macOS and Linux do (see [On Windows](#on-windows)). A prompt hook that cannot make a folder's project within its 1.5 second limit adds nothing that once and the next hook finishes it. Setup with `--project NAME` behaves exactly as before and is how to turn per-folder projects off.

Restart the host, ask it to "remember that the deploy script needs the VPN", and later ask what it remembers. To check the service:

```sh
.venv/bin/memoryking --profile default status
```

`status` includes whether the service is running, its version beside the installed one, whether it starts on demand and where its log is (`daemon.log` in the store directory). To rotate the credential later, use `credential issue --rotate` (see the reference below).

### On Windows

Windows runs the agent's side of MemoryKing itself and keeps the memory in WSL2 or Docker Desktop on the same machine, so you need one of those first (`wsl --install` in an administrator terminal, or Docker Desktop with Linux containers). Then, in PowerShell, with [uv](https://docs.astral.sh/uv/) or any Python 3.12:

```powershell
uv venv --seed --python 3.12 .venv
.venv\Scripts\python -I -m pip install memoryking
.venv\Scripts\memoryking setup claude-code
```

As on macOS and Linux, each folder you open is its own project (add `--project NAME` for one project everywhere); `memoryking --relay wsl:Ubuntu folders` lists them. Setup also schedules a daily backup on the WSL2 or container side and says where it goes. Setup says what it found and which one it uses. If you have both WSL2 and Docker Desktop, it asks you to choose by running it again with `--backend wsl:Ubuntu` (your distro's name) or `--backend docker --image memoryking:local` ([the image](deployment.md#windows)). It installs the same MemoryKing version on that side (with its search libraries), creates the store there, downloads the search model there after saying what it fetches (`--no-semantic` skips it), writes the Claude Code hooks and prints the MCP command to run, then checks the whole path and ends with one line:

```text
MemoryKing works: wsl:Ubuntu, project my-app, version 0.10.0 on both sides
```

`--dry-run` shows every change first, and `--remove` undoes the Windows side. `.venv\Scripts\memoryking doctor` reports the back end, both versions and the next step when something is wrong. The [deployment guide](deployment.md#windows) covers upgrades, removal and what is not supported.

## 3. Try the complete example

```sh
.venv/bin/python examples/remember_and_resume.py
```

The walkthrough uses a disposable store and two client connections. It saves an observed failure, retrieves an attributed briefing, saves an unfinished task and resumes it. It verifies that the failed attempt and next action survive. The example uses a disclosed byte-based token estimate, so the core installation needs no optional tokenizer.

This is real storage and client behavior with synthetic task content. It does not run an AI model or establish that a model will make better decisions.

## 4. Check the service

In a second terminal, from the same checkout:

```sh
.venv/bin/python -m memoryking --profile default status
```

This prints the store's history id, position, frontier, job states and a capacity bar for every bounded resource. `--version` prints the installed package version. If anything looks wrong, `memoryking --profile default doctor` checks the installation and names the fix for each failed check.

## 5. Open the dashboard

The dashboard is opt-in. Add `--dashboard-port 8771` to the `setup` command (then `memoryking --profile default stop`; the service restarts on demand with it) and the quickest route signs you in directly:

```sh
.venv/bin/python -m memoryking --profile default dashboard open
```

When no browser can be opened from the terminal, request a code file instead:

```sh
.venv/bin/python -m memoryking dashboard-login \
  --socket "$HOME/.memoryking/default/store/service.sock" \
  --credential "$HOME/.memoryking/default/control/owner.credential" \
  --output "$HOME/.memoryking/default/control/browser-login-1.json"
```

Open the URL printed by the command. Read the private output file locally and enter its `code` in the page. Use the **one-use code**, never the owner credential. The code expires after 60 seconds; request a new file name for another attempt.

The dashboard starts empty. The overview shows capacity use for the tenant's bounded resources and warns at 80 percent. **Task activity** and **Retrieval history** list the projects your account can read, with their record counts; pick one and select **Load**. Each task card opens with "Where this left off", a three-sentence summary the service derives once a task has been idle for half an hour (or when an agent hands it off), followed by the saved state. The browser remembers your last choice. **Memory** shows the project's stored records; its **Ask for a briefing** view runs the same briefing an agent would receive, with its receipt, and can verify the replay, and its **Timeline** view lists every recorded event for the project, newest first. Its **Memory graph** colours each record by how much authority it has (an observation, an accepted claim, a proposal awaiting review, a quarantined claim) and draws the records your briefings used larger; select one and **Show receipts** lists those briefings and opens any of them in Retrieval history. On a phone the views sit in a bar across the top, the cards stack and the graph is shown as a list until you ask for the drawing. **Retrieval history** lists recorded briefings; open one and **Compare with previous briefing** shows which references were added, dropped or kept, and how status and token cost changed. **Team** shows, for one project, who did what in the last thirty days (captures, claims, checkpoints, hand-offs, summaries, provider dispatches), the grants that allow it, a **Revoke** button per principal, and **Export audit**, which downloads a JSON record of the project's events, dispatches, receipts, summaries and grants without any content. The overview lists your readable projects as cards; opening one follows it in every view, and the page address (`#project=NAME`) can be shared. Each view checks your current permissions. They do not discover conversations in other applications automatically.

To explore a populated synthetic dashboard, install the [contributor environment](../CONTRIBUTING.md#setup) and run:

```sh
.venv/bin/python tools/dashboard_demo.py
```

The demo prints its loopback URL and a path to its private bootstrap file. Enter that file's one-use code and select project `demo`. Ctrl-C stops the demo and removes its temporary data. Its sample results are illustrative, not real agent work.

## 6. Semantic search (already on)

There is nothing to install or switch on: semantic search comes with the install, and `memoryking setup` turns it on. Search then finds notes by meaning, not only by shared words ("how do we ship?" finds "the release train leaves on Thursdays").

Setup says what it is about to download before it does: the model's name, size (about 130 MB), licence, host and pinned revision. It fetches the model once into `~/.memoryking/models`, checks every file against a pinned SHA-256 (a file that does not match is discarded, so a damaged model can never be loaded), restarts the service so it loads the model, and switches the project on. Indexing runs in the background and `memoryking status` shows its progress on the `Semantic` line. That one download is the only network request MemoryKing makes; nothing is fetched afterwards, and nothing about your memory is sent anywhere. The model runs on your CPU.

- **Skip it:** `memoryking setup <host> --no-semantic` downloads nothing and leaves search by keywords (`MEMORYKING_SEMANTIC=off` does the same). `--dry-run` says what would be downloaded and downloads nothing.
- **If the download fails** (no network, the host refuses, a checksum does not match), setup still finishes. It says that semantic search is off and why, and that `memoryking semantic enable` retries. Search works by keywords in the meantime.
- **If the libraries are missing** (an install made with `pip install --no-deps`, or a platform with no wheel for one of onnxruntime, numpy or tokenizers), the service still starts and serves keyword search, and `memoryking status` and `memoryking doctor` say so.
- **Later:** `memoryking semantic enable [--project P]` installs and turns it on; `memoryking semantic disable --project P` turns a project off. A briefing uses the semantic channel whenever the project is ready, and falls back to keywords, saying why in the receipt's trace, when it is not.

The `memoryking[embeddings]` extra from earlier previews still installs; it is now empty and kept only for compatibility.

## Reference: doing it by hand

The steps `setup` performs, for when you want other paths or a service run by your own supervisor. Skip creating a store if `setup` already made one.

### Create your own store

Choose **new** directories: MemoryKing refuses to initialize over an existing store.

```sh
.venv/bin/python -m memoryking init \
  --store "$HOME/.memoryking-data" \
  --control "$HOME/.memoryking-control"
```

The output gives the path to an owner credential file. Keep it private. The data directory holds content; the separate control directory holds identity and recovery information. Neither directory may be inside the other. For disk-loss protection, retain control information independently of the content disk as well.

Name the store once so later commands need no paths:

```sh
.venv/bin/python -m memoryking profile add home \
  --store "$HOME/.memoryking-data" \
  --control "$HOME/.memoryking-control" \
  --dashboard-port 8771
```

Start the service:

```sh
.venv/bin/python -m memoryking --profile home serve
```

Without a profile, pass `--store`, `--control` and `--dashboard-port 8771` explicitly; explicit flags always override the profile.

Leave this terminal running, or add `--autostart` to `profile add` so the command line and the MCP bridge start the service in the background when it is down. Ctrl-C stops the service cleanly. Restarting the same command uses the saved store. The socket is `$HOME/.memoryking-data/service.sock`; its full encoded path must fit within 100 bytes. The service completes its own bookkeeping jobs between requests and prunes expired records once an hour, so no separate worker or scheduled cleanup is needed. Add `--log-level info` to see redacted operational events on stderr, or `--trace` to log how long each request took, including time spent waiting for the store.

### Connecting an agent by hand

The [agent guide](agent-guide.md) covers the Python client and MCP stdio bridge. A typical integration saves observations during work, checkpoints before interruption, and requests a briefing and resume packet when work continues.

Agents should not use the owner credential. Issue each one a scoped credential. `capture,read` alone is not enough for an agent that saves progress: `save_progress` needs `checkpoint` and `hand_off` needs `handoff`. Leave out `--expires` unless you want the agent to stop working on a date (a credential issued with `--expires 30d` silently stops after thirty days); `--rotate` replaces a credential and invalidates every earlier one of that principal:

```sh
.venv/bin/python -m memoryking --profile home credential issue agent-1 --project demo --capabilities capture,read,checkpoint,handoff --output "$HOME/.memoryking-control/agent-1.credential"
```

`credential list` shows what is issued and `credential revoke` withdraws one. Register the bridge with `--profile lean` (on the bridge `--profile` chooses the tool set; `--store-profile` names the store) and install the hooks with the same credential, so the hooks and the tools act as one principal: `memoryking hooks install --host claude --scope user --project demo --credential PATH --socket PATH`. The [agent guide](agent-guide.md) has the configuration for each host.

To follow a multi-step piece of work rather than one agent's checkpoint, have the agents keep a structured plan with the `memory_plan` tool described in the [agent guide](agent-guide.md#structured-plans); `.venv/bin/python tools/plans_demo.py` runs a disposable example. In the dashboard, choose the project under **Task activity** and open **Plans**: a phase shows its steps, evidence and progress.

For multiple machines or tenants, use the [shared deployment](deployment.md#shared-postgresql). Do not expose the local loopback dashboard through a network proxy.

## If something goes wrong

| Symptom | First check |
| --- | --- |
| Python version rejected | Use Python 3.12 or 3.13 and create a fresh virtual environment. |
| An unrelated Python package is imported | Run commands with `env -u PYTHONPATH -u PYTHONHOME` before `.venv/bin/python`. |
| Service refuses a directory | Check that data/control are disjoint, owner-private paths and no other daemon owns them. |
| Login code rejected | Obtain a fresh code in a new output file; use the printed origin exactly. |
| Dashboard has no tasks | Connect the correct project and ensure the agent has saved checkpoints. |
| Exact tokenizer unavailable | Install the optional tokenizer lock or use the default `chars-estimate-v1` estimate. |

[Back to README](../README.md) · [Agent guide](agent-guide.md) · [Deployment](deployment.md)
