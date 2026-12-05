# Reports from the Codex session

Newest entry at the bottom, each headed with a UTC time. See `TO_CODEX.md` for the job and the rules.

## 2026-11-27 15:51:13 UTC — Phase 0

- Debian GNU/Linux 13.7; Python 3.12.14; Codex CLI 0.172.0-alpha.2. This is a hosted Codex environment.
- The CLI offers `codex exec` and reports ChatGPT login, but launching another session without a person has not been verified. Its `--ephemeral` option says it avoids persisting session files; the CLI also warns that it could not create PATH aliases because the filesystem is read-only.
- `codex features list` reports `hooks stable true`, and `codex exec --help` describes running enabled hooks and bypassing persisted hook trust. The help inspected does not identify the hooks file, so its location and actual command-hook behavior remain unverified.
- The current Codex configuration exists, the user hooks file is absent, and the configuration directory is not writable in this sandbox. Direct Git network access failed. No setup or test session attempted yet; sessions used: 0.

Question: May the test run in an environment where the Codex configuration and hooks can be changed and restored, and where the repository and model service are reachable? Also, can a test session be run without modifying any other files under the real Codex configuration directory? I will investigate the available non-mutating paths.

## 2026-11-27 15:52:57 UTC — Phase 1, partial

- The test branch head at start was `0eef9f45acb0bd44374fcd9b70e0f37042812116`. Network access was possible with an explicitly network-enabled command; a detached checkout and a fresh Python 3.12 virtual environment were created outside the repository, and editable installation of MemoryKing 0.2.0 succeeded.
- Before setup, the existing Codex config was privately copied outside the repository; the hooks file was absent. A byte comparison currently confirms the config still matches and the hooks file remains absent.
- Dry-run passed. It reported that it would create the scratch store and control data, start a daemon, issue an agent credential, change `~/.codex/config.toml`, create `~/.codex/hooks.json`, and download and enable the pinned semantic model. The proposed managed block was:

```toml
# >>> memoryking setup codex: managed block; undo with `memoryking setup codex --remove`
[mcp_servers.memoryking]
command = "<scratch-venv>/bin/python3.12"
args = ["-m", "memoryking", "mcp", "--store-profile", "default-agent", "--project", "scratch-a", "--profile", "lean"]
# <<< memoryking setup codex
```

- Proposed hooks structure: top-level `hooks` object containing `SessionStart` (matcher `startup|resume|compact`), `PreCompact`, `SessionEnd`, and `UserPromptSubmit`; each contains command hooks, with timeouts of 30, 30, 30, and 5 seconds respectively. The commands invoke `memoryking.hook_cli` with the corresponding event. No file was written by the dry run.
- Real setup and Codex acceptance were not attempted: the sandbox does not allow writing the existing Codex directory, and setup also writes `~/.memoryking/config.toml` and setup bookkeeping. The default profiles file is absent. Source inspection shows setup rejects `MEMORYKING_CONFIG`, so that file cannot simply be redirected with that variable. Semantic status is not yet available. Sessions used: 0.

Question: Can this test be moved to a suitable writable Codex host, or should it use an isolated temporary home and Codex configuration instead? The latter would test an isolated configuration rather than the existing one. Before running a session against the existing configuration, please clarify whether any necessary additional changes under `~/.codex` are authorized; the CLI's ephemeral option promises no session files but does not establish that no other files change.

## 2026-11-27 16:12:46 UTC — Phase 1, isolated setup and login

- Followed the board's isolated-home instruction: copied the original config into a private temporary home, set both `HOME` and `CODEX_HOME`, and used scratch project and data directories. Codex's `exec --help` says `--ignore-user-config` skips `$CODEX_HOME/config.toml` and that authentication still uses `CODEX_HOME`. MemoryKing setup instead resolves its host configuration using the home directory; setting both made the paths agree.
- Real setup succeeded: it created the scratch store and control data, started the daemon, issued an agent credential, changed the isolated `~/.codex/config.toml`, created `~/.codex/hooks.json`, and downloaded and enabled the semantic model. The managed block and hook structure match the preceding dry-run report. Status reported semantic model `bge-small-en-v1-5-onnx`, with 0 vectors for scratch-a.
- `codex mcp list` listed `memoryking` as enabled. In two attempted `codex exec` sessions, using `--ephemeral --dangerously-bypass-hook-trust --skip-git-repo-check`, Codex reported `hook: SessionStart Completed` and `hook: UserPromptSubmit Completed`; it read the isolated `~/.codex/hooks.json` and warned: `clamping SessionEnd hook timeout to 3s`. This establishes dispatch, not delivery of briefing to a model or successful capture. SessionEnd dispatch, payload fields, model-visible tool names and configuration acceptance by a successful model turn remain unverified. The CLI also warned that it refused to create helper binaries under a temporary directory.
- First attempt without copied login failed with HTTP 401: `Missing bearer or basic authentication in header`. After copying the one permitted login file privately, a second attempt failed with HTTP 401: `Could not parse your authentication token. Please try signing in again.` and `Your access token could not be refreshed because you have since logged out or signed in to another account. Please sign in again.` Neither attempt reached a model response. Per the board instruction, stopping further login attempts. Sessions attempted: 2; successful model turns: 0.

Question: Can a working authenticated Codex environment be provided for the remaining real-session checks? No other login method has been attempted.

## 2026-11-27 16:13:41 UTC — Phase 2

Not attempted: fact capture, CLI recall counts and source labels, briefing delivery, autonomous recall, and explicit memory tool calls all depend on a working model session. Both permitted login attempts failed as reported in Phase 1. Sessions attempted: 2; successful model turns: 0.

## 2026-11-27 16:13:54 UTC — Phase 3

Not attempted: preference capture, scratch-b setup and briefing, user memory counts and labels, and project isolation. These checks depend on successful authenticated sessions; the board instructs stopping after both login approaches fail. Sessions attempted: 2; successful model turns: 0.

## 2026-11-27 16:14:27 UTC — Phase 4 and final summary

Manual compaction and pre-compaction capture were not attempted because no authenticated session could be started. Removal was run for scratch-a and scratch-b; scratch-a restored the isolated MCP configuration and deleted the isolated hooks file, while scratch-b reported them unchanged and absent. The daemon stop was issued; its process was subsequently observed as a defunct process, not a running daemon. All temporary home, copied login, scratch data and project directories, checkout, virtual environment, and private backup were deleted after comparison.

Before deletion, byte comparisons of the private baseline, restored isolated config, and existing config all matched. Each SHA-256 was `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (the baseline config was empty). Both isolated and existing hooks files were absent, matching their initial state. Sessions attempted: 2; successful model turns: 0.

| Check | Result | Evidence or limit |
| --- | --- | --- |
| Environment and CLI inventory | Passed | Hosted Debian 13.7, Python 3.12.14, Codex 0.172.0-alpha.2. |
| Branch and installation | Passed | Tested setup at `0eef9f45acb0bd44374fcd9b70e0f37042812116` in Python 3.12 venv. |
| Setup dry run and actual setup | Passed | Isolated home; managed block and four hook registrations created. |
| Semantic status | Passed | Model enabled; 0 vectors for scratch-a. |
| MCP registration listing | Passed | Codex listed memoryking enabled; actual model-visible tools unverified. |
| Authenticated noninteractive model turn | Failed | Both permitted login approaches produced HTTP 401. |
| Hook file and exec dispatch | Passed | Isolated `~/.codex/hooks.json` read; SessionStart and UserPromptSubmit reported completed. Hook output delivery and payload field names unverified. |
| SessionEnd dispatch | Not attempted | No successful normal session end observed. |
| Fact capture, recall and briefing delivery | Not attempted | No authenticated model turn. |
| Explicit memory tool save and recall | Not attempted | No authenticated model turn. |
| User preference and cross-project isolation | Not attempted | No authenticated model turn. |
| Manual compaction and pre-compaction capture | Not attempted | No authenticated session. |
| Removal and original config comparison | Passed | Byte comparisons and absence checks above; temporary files deleted. |

This was an isolated-configuration check. MemoryKing setup uses `HOME` rather than `CODEX_HOME`; Codex documents `CODEX_HOME` for user config and authentication. A working authenticated Codex environment is needed to finish the real-session checks.

## 2026-11-27 16:29:47 UTC — Local Phase 0

- Ubuntu 26.04.1 LTS; default Python 3.14.4; Codex CLI 0.166.0. This is a local-machine session running under a restricted filesystem sandbox. `CODEX_HOME` is unset or agrees with the default `~/.codex` location.
- One noninteractive `codex exec` model session completed successfully, with `--dangerously-bypass-hook-trust --skip-git-repo-check --ephemeral`; no person typed into it. Sessions used in this local run: 1.
- `codex features list` says `hooks stable true`. `codex exec --help` documents `--dangerously-bypass-hook-trust` for enabled hooks and `$CODEX_HOME/config.toml` for user config. Current [official hook documentation](https://learn.chatgpt.com/docs/hooks) states user hooks are read from `$CODEX_HOME/hooks.json`, defaulting to `~/.codex/hooks.json`, and also supports inline config; actual behavior of this installed version remains to be tested.
- Test branch head: `0eef9f45acb0bd44374fcd9b70e0f37042812116`. Before setup, the existing config was privately backed up and matched its copy; hooks file was absent. The sandbox prevents writing the real configuration without elevated execution. Python 3.12 is not on the current PATH; installation prerequisites remain to be checked.

## 2026-11-27 16:49:38 UTC — Local Phase 1

- Installed test head `0eef9f45acb0bd44374fcd9b70e0f37042812116` as MemoryKing 0.2.0 in a fresh Python 3.12.14 virtual environment. Dry run reported creation of a scratch store and credential, creation of `~/.codex/hooks.json`, and optional semantic model download. It did **not** propose a managed MCP block: `not written: [mcp_servers.memoryking] already exists in ~/.codex/config.toml`; it printed a command and arguments for manual registration.
- Real setup with `--no-semantic` created the scratch store and control data, started its daemon, issued an agent credential, and created the hooks file; it again left the existing MCP registration unchanged. Status says semantic off, keyword search only. The hooks structure contains `SessionStart` with matcher `startup|resume|compact`, `PreCompact`, `SessionEnd`, and `UserPromptSubmit`, each with a command hook; configured timeouts respectively 30, 30, 30, 5 seconds. The commands use `memoryking.hook_cli` with corresponding event arguments. No managed block was written.
- To avoid connecting test sessions to the pre-existing registration, the acceptance session used a per-invocation `-c` override for `mcp_servers.memoryking` pointing at the scratch bridge. With `--json --dangerously-bypass-hook-trust --skip-git-repo-check --ephemeral`, an authenticated session reported the available tools as `correct`, `feedback`, `fetch`, `forget`, `hand_off`, `propose`, `recall`, `recent`, `remember`, `resume`, and `save_progress`. Codex accepted the hooks file but reported `clamping SessionEnd hook timeout to 3s`; the explicit hook-trust bypass also produced its documented warning. There were unrelated plugin icon and rollout database warnings. No normal managed-block registration was achieved because of the pre-existing entry. Sessions used: 2.

## 2026-11-27 16:51:59 UTC — Local Phase 2

- A non-ephemeral session supplied two invented project facts and ended normally. `memoryking recall` returned a matching `codex-session` observation, with two additional references recorded as duplicates; it contained both user and assistant turns. The three normal session-end measurements so far were 0.073, 0.071 and 0.095 seconds including a small measurement wrapper; all exited 0, below the 3-second limit. The captured turns were present after the first normal session. This is a short-session result, not a guarantee for large transcripts.
- A fresh session answered a question requiring one fact correctly without calling a tool. To distinguish the two briefings, two further ephemeral sessions each ran both hooks but a measurement wrapper suppressed one hook's stdout: with only SessionStart output delivered, the agent correctly answered a different fact; with only UserPromptSubmit output delivered, it correctly answered the first fact. Each unsuppressed hook emitted nonempty output and both calls exited 0. These controlled checks support delivery of each briefing independently. The normal session's start and prompt hooks both ran; their individual contribution was established by the controlled checks rather than the combined session.
- A second turn resumed the fresh session and explicitly called MemoryKing `remember` and `recall`; both succeeded. Codex JSON events named the server `memoryking` and the tools `remember` and `recall`; the agent also called `save_progress`.
- A temporary wrapper recorded event shapes and timings, passed the original hook commands and their output through, and recorded no payload values. Non-ephemeral `SessionStart` fields were `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `model`, `permission_mode`, `source` (all strings); `UserPromptSubmit` added string `turn_id` and `prompt` in place of `source`; `SessionEnd` had string `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `reason`. For ephemeral sessions `transcript_path` was null. `PreCompact` remains unobserved. Sessions used: 6 (the resumed second turn is the same session).

## 2026-11-27 16:53:31 UTC — Local Phase 3

- A normal scratch-a session stated a cross-project date preference; setup for scratch-b reused the scratch store and installed scratch-b hooks. The pre-existing MCP registration again remained unchanged, and the scratch-b session used the per-invocation scratch bridge override.
- `memoryking user show` after the preference session reported 2 user observations, 0 claims, 0 constraints, 0 held and 2 agents. Scratch-b start recall included one `user-codex-preference` item containing the preference; other briefing source counts were `user` 2, `user-codex` 1, and `codex-session` 1. After the scratch-b session, neither its start recall nor a targeted scratch-b query returned the three scratch-a fact canaries; the targeted query returned zero items.
- In scratch-b a session created a header using the requested date convention. The start hook ran and emitted output, and the prompt hook output was suppressed for this test. This is consistent with the preference reaching the session, but the date convention is also a common default, so the header alone does not prove causal reliance on the preference. Despite the instruction not to call memory tools, Codex called `remember` and `save_progress` during this file-writing task; it did not call `recall`. Sessions used: 8.

## 2026-11-27 16:54:39 UTC — Local Phase 4 and summary

- Manual compaction and `PreCompact` payload/capture were not attempted: the installed noninteractive `codex exec` help exposes no manual compaction option, and the board directs an owner-operated step if an interactive session is required. Question: Can the owner run `/compact` in an interactive scratch session after scratch setup is recreated, so its `PreCompact` event and capture can be measured? No automatic-compaction or fabricated hook event is claimed as a substitute.
- Restored the uninstrumented setup-written hooks before removal. `setup codex --remove` for scratch-a reported MCP unchanged and hooks deleted; removal for scratch-b reported MCP unchanged and hooks absent. The scratch daemon reported stopped, and its process was no longer present. Scratch projects, data, checkout, virtual environment and the newly created scratch-only profiles directory were removed.
- Existing config and private baseline SHA-256 both `6e635916b4f7d35f80ddb88b59cac6b9cc6dba4f1abbaa7a75439693546c3f72`; byte comparison passed. `~/.codex/hooks.json` was absent both before and after. No login file was copied or moved. Since the baseline timestamp, observed changes under the Codex directory included session files, SQLite databases and sidecars, cache, plugin and automation files, rules, temporary files and root JSON/backup files; this timestamp-based inventory can include concurrent activity and does not attribute every change to these sessions. Sessions used in local run: 8.

| Check | Result | Evidence or limit |
| --- | --- | --- |
| Local environment and noninteractive authentication | Passed | Ubuntu 26.04.1; Codex 0.166.0; authenticated exec succeeded. |
| Test branch and Python installation | Passed | Requested head, fresh Python 3.12.14 venv. |
| Dry run and scratch setup | Passed | Scratch store, daemon, credential and four hooks created; semantic intentionally off. |
| Automatic MCP registration | Failed | Existing non-managed `memoryking` entry caused setup to leave it unchanged; a per-invocation override connected the scratch server. |
| Codex hook acceptance and dispatch | Passed | User hooks file read; exec dispatched SessionStart, UserPromptSubmit and SessionEnd. PreCompact unverified. |
| Short-session end capture and limit | Passed | Recorded user and assistant turns; measured 0.071–0.095 seconds in three normal sessions including wrapper. Long sessions untested. |
| Start and prompt briefing delivery | Passed | Each independently supported correct answers with the other hook's stdout suppressed. |
| Explicit memory tools | Passed | `memoryking` server `remember` and `recall` succeeded; `save_progress` also called. |
| Preference and project isolation | Passed with limit | Preference appeared in scratch-b start recall; header followed format; scratch-a canaries absent. Header alone cannot establish causal reliance. |
| Manual compaction and PreCompact shape | Not attempted | Requires the requested owner-operated interactive step. |
| Removal and real configuration restoration | Passed | Both config hashes matched baseline; hooks absent as before; scratch daemon stopped and scratch files removed. |

MemoryKing setup uses the home-directory configuration and does not honor `CODEX_HOME`; this run's effective Codex directory agreed with that location. The session used the real configuration, with a temporary per-invocation MCP override to protect the existing registration and store.

## 2026-11-27 17:08:23 UTC — Compaction follow-up, awaiting interactive step

- Recreated a scratch store and private baseline at the same tested head. One additional non-ephemeral exec session completed; total local sessions: 9. The CLI's generated app-server protocol exposes `thread/compact/start`, and the exec-created thread could be resumed through that protocol. However, `hooks/list` reported all four user hooks as `untrusted` even when the app server was launched with the CLI's top-level hook-trust bypass. No compaction request was sent with hooks untrusted, so this does not test `PreCompact`.
- An interactive scratch-session launcher is prepared for the owner to run one short turn, invoke `/compact`, then exit. It installs the instrumented scratch hooks only during that session and removes them on exit if unchanged; while waiting the hooks file is absent and the original config matches its private baseline. The scratch daemon and scratch-only profile remain temporarily in place for this follow-up. After the hand-operated step, the event shape and capture will be checked, setup removed, baseline hashes checked again, and scratch state deleted.

## 2026-11-27 17:08:58 UTC — Compaction follow-up paused

The board's 17:05 reply arrived while the follow-up above was being prepared. It makes the interactive step the owner's decision; no interactive compaction was run. The prepared launcher is no longer active, the scratch daemon was stopped, the scratch setup and scratch-only profiles were removed, and scratch data, checkout and environment were deleted. The config and its private baseline again both hashed to `6e635916b4f7d35f80ddb88b59cac6b9cc6dba4f1abbaa7a75439693546c3f72`; byte comparison passed and the hooks file is absent as before. The total remains 9 local test sessions. If the owner agrees to the hand-operated step, recreate only the setup and pre-compaction instrumentation described in the 17:05 message.

## 2026-11-27 17:16:06 UTC — Interactive compaction completed

- At the owner's explicit request, the local agent operated one interactive Codex session in a scratch project, using `--dangerously-bypass-hook-trust` and a per-invocation scratch MCP override. The session had one short model turn before `/compact` and one after. Codex reported context compacted; the post-compaction answer correctly used a fact from the first turn. The first turn also called `memoryking.remember` despite being asked not to use tools.
- Only `PreCompact` was wrapped to record field shapes and timing. It fired once, exited 0, and took 0.077 seconds including the wrapper. Its payload contained `session_id`, `turn_id`, `transcript_path`, `cwd`, `hook_event_name`, `model`, and `trigger`, all strings. Before the session ended, scratch start recall included one `codex-compact` observation containing the test facts, alongside one each from `user-codex` and `user`; thus the pre-compaction capture was present. After exit, a targeted recall returned one `codex-session` result with four duplicate references. Counts are recall results, not a complete inventory.
- Whether SessionStart ran again with source `compact` and whether its briefing reached the model remain **unverified**: only PreCompact was instrumented, and the correct post-compaction answer could also have come from the compacted conversation or prompt briefing. This interactive result establishes compaction and pre-compaction capture, not independent delivery of that post-compaction start briefing.
- The interactive CLI added a `tui.screen_reader_detection_done` setting to the existing config. After confirming this was the sole parsed change, the original private baseline was restored. Config and baseline SHA-256 both `6e635916b4f7d35f80ddb88b59cac6b9cc6dba4f1abbaa7a75439693546c3f72`, with byte comparison passing; hooks were absent as before. The scratch daemon, profiles, checkout, project, data and virtual environment were removed. Sessions used in the local run: 10.

| Remaining check | Result | Evidence or limit |
| --- | --- | --- |
| Manual compaction and PreCompact capture | Passed | Hook fired once, shape and 0.077-second timing above; `codex-compact` observation present. |
| Post-compaction SessionStart and its briefing | Not verified | No independent instrumentation or discriminating fact for that particular hook invocation. |
| Restoration after interactive session | Passed | Original config hash and bytes restored; original hooks absence restored; scratch state removed. |

## 2026-12-05 15:50:59 UTC — WSL2 MemoryKing 0.5.0 check, phase 0

Ubuntu 20.04.4 LTS on WSL2, kernel `5.15.153.1-microsoft-standard-WSL2`. `codex-cli 0.174.0`. Python 3.12.14 is installed outside the default PATH. uv and Python 3.13 were not found on PATH or in the checked local bin locations. Configuration directory `~/.codex`; CODEX_HOME was initially unset. `~/.memoryking` exists: no.

The [0.174.0 configuration schema](https://raw.githubusercontent.com/openai/codex/rust-v0.174.0/codex-rs/core/config.schema.json) lists these events. `SessionStart` at startup, resume, clear or after compaction; `UserPromptSubmit` on prompt submission; `PreModelRequest` and `PostModelRequest` around a model request; `PreToolUse` and `PostToolUse` around tool execution; `PermissionRequest` when a tool needs approval; `PreCompact` and `PostCompact` around compaction; `SubagentStart` and `SubagentStop` when a subagent starts or finishes; `Interrupt` on active-turn interruption; `Stop` when the assistant finishes a turn; `SessionEnd` when the main session closes. These are documented lifecycle points, with no runtime hook evidence from this check.

With `HOME=/tmp/mkc` and `CODEX_HOME=~/.codex` (expanded absolute path), `codex login status` printed `Logged in using ChatGPT`. The real session launch failed with `Error: failed to initialize in-process app-server client: Read-only file system (os error 30)`, exit 1 and no JSON events. Zero sessions started. Stopped the live tests at this gate.

## 2026-12-05 15:50:59 UTC — WSL2 MemoryKing 0.5.0 check, phase 1

Initialized private scratch Git repositories `alpha` and `beta` and staged the exact current default-branch README prompt as stdin. The older local checkout lacks the “Get started” section. The first launch was rejected by the parser with `error: unexpected argument '-a' found`; moving `-a never` before `exec` got to the app-server startup error in Phase 0. The corrected attempt used `--enable hooks --dangerously-bypass-hook-trust --json -s workspace-write` and persistent-session defaults. No agent received the prompt. No install method, setup summary, doctor output, installed version or MCP tools were observed. No existing `[mcp_servers.memoryking]` entry was found, and no override was used. Zero sessions started.

## 2026-12-05 15:50:59 UTC — WSL2 MemoryKing 0.5.0 check, phase 2

Not attempted after the launch failure. The first-session prompt, note save and recall, tool naming and briefing delivery remain unverified. Zero sessions started.

## 2026-12-05 15:50:59 UTC — WSL2 MemoryKing 0.5.0 check, phase 3

Not attempted after the launch failure. Long-session capture, source counts, hook timing and timeout, background handoff, incremental resume and memory-only recall remain unverified. Zero sessions started.

## 2026-12-05 15:50:59 UTC — WSL2 MemoryKing 0.5.0 check, phase 4

Not attempted after the launch failure. Both isolation directions, the shared date preference and folder mappings remain unverified. Zero sessions started.

## 2026-12-05 15:50:59 UTC — WSL2 MemoryKing 0.5.0 check, phase 5

The private backup matched the final `config.toml` byte for byte. SHA-256 before and after was `0772345e3306d8e0ca26e0c7c5773587247e20372e7da14d7285d41cf2826c88`. `hooks.json` was absent before and after. During the check, the existing Codex session's rollout JSONL and log/state/thread-history SQLite sidecars changed. No test session started. The scratch store was absent and the scratch tree was deleted. Only an existence check was made on `~/.memoryking`. No setup or scratch service started, so the remove and stop commands were not run. Zero sessions started.

| Phase | Check | Result |
| --- | --- | --- |
| 0 | WSL2 environment, CLI and hook inventory | Passed |
| 0 | Scratch-home authentication status | Passed |
| 0 | Start a signed-in `codex exec` session | Failed |
| 1 | Initialize scratch repositories | Passed |
| 1 | Exact setup prompt submitted to agent | Not attempted |
| 1 | Agent commands, install method, setup summary, doctor, installed version and MCP acceptance | Not attempted |
| 2 | Exact first-session prompt, note round trip, tool names and start briefing | Not attempted |
| 3 | Long reply and normal exit, record counts and sources, hook timing, timeout and background worker | Not attempted |
| 3 | Resume, incremental capture and recall of codename and ending | Not attempted |
| 4 | Isolation in both directions, shared ISO 8601 preference and folder mappings | Not attempted |
| 5 | Remove setup and stop scratch service | Not attempted |
| 5 | Config hash, hooks absence, scratch deletion and existing-store protection | Passed |

## 2026-12-05 15:58:45 UTC — WSL2 full-access retry, phase 0

The owner enabled full access. Same WSL2 host and Codex CLI 0.174.0, scratch HOME and real CODEX_HOME. Python 3.12.14 is available and was added to the child session’s PATH. Login status again reported `Logged in using ChatGPT`. The exact setup prompt started a real Codex turn in alpha. The earlier startup error is resolved. Fresh private `config.toml` backup SHA-256 `fc72dc886878208b6d7a4dde9fd74f7ce687d6cf7e925167b66ae903e4a670eb`; `hooks.json` absent and no existing MemoryKing MCP entry. Session count: 1 started.

## 2026-12-05 15:59:21 UTC — WSL2 full-access retry, phase 1

Passed. The agent checked OS, uv, Python and Git status, created a Python 3.12 venv and pip-installed MemoryKing, ran setup dry-run and real setup, checked Git status and the backup directory, then ran doctor. It also used built-in web lookup for the referenced repository/docs. `memoryking --version` independently returned `memoryking 0.5.0`.

Setup output in order, with paths shortened:

- ONNX Runtime warned: `GPU device discovery failed: device_discovery.cc:89 ReadFileContents Failed to open file: "/sys/class/drm/card0/device/vendor"`.
- Downloaded and verified pinned `bge-small-en-v1-5-onnx` (128 MB, MIT, revision `5c38ec7c405e`).
- Store/control created under the scratch home for profile default; daemon started in the background and starts on demand.
- Scheduled backups every 1d, newest 14 retained under the scratch profile's backups directory; first backup made. Same-disk and control-directory cautions printed.
- Limited agent credential issued and the first folder registered as project `alpha`.
- Lean MCP bridge changed `~/.codex/config.toml` (real Codex home).
- Session hooks created `~/.codex/hooks.json` (real Codex home), same principal as bridge; prompt-time recall enabled.
- Semantic search enabled for `alpha`; indexing runs in the background.
- Undo command: `memoryking setup codex --remove`.

Doctor: **13 OK, 1 WARN, 0 FAIL**. `WARN tokenizer exact tokenizer missing; a characters-per-token estimate is used and disclosed`. A new Codex session accepted the server and called its tools. Codex warned that `--dangerously-bypass-hook-trust` permits enabled hooks to run without review; no MCP-registration warning observed. Hooks enabled via `--enable hooks --dangerously-bypass-hook-trust`, JSON event output enabled, persistent sessions. No MCP override needed. Session count: 2 started.

## 2026-12-05 16:00:52 UTC — WSL2 full-access retry, phase 2

Passed the exact first-session prompt and note round trip. Codex called MCP server `memoryking` tools `remember`, `recall`, `feedback`, `fetch` and `save_progress`. Event records use separate server/tool fields and model-facing MCP names use `mcp__memoryking__<tool>`. The setup note was returned by recall and fetch and the agent saved the standing instruction and progress. Session-start output reached the model as a developer message, with status `no_relevant_memory`: no prior fact was available for the model to demonstrate in this session. The next alpha session's start briefing included saved material, independently visible in its model-context record. Session count: 3 started, including the active phase 3 session.

## 2026-12-05 16:03:06 UTC — WSL2 full-access retry, phase 3

Passed on the hook-only repeat. On the first pair of turns the assistant called `remember` and `save_progress` despite the no-tools request, adding one explicit `user` observation per turn. Hook contributions were two `codex-session` and one `user-codex` observations on first exit, and one each on resume. The repeat disabled only the MCP bridge for the long and resumed writing turns using a per-invocation override, leaving hooks enabled and installed files intact. The assistant made no tool calls and produced 716 words with one codename occurrence in the answer.

Normal exit added two `codex-session` records and one `user-codex` record. Process tracing measured about 0.256 s from hook exec to exit 0; the separate background worker exited 0 after about 0.349 s from its own exec. The installed SessionEnd timeout was already 3 s. No timeout or clamp was observed. Resuming the same Codex thread and exiting added one `codex-session` and one `user-codex` record; the new records contained the short exchange and did not repeat the previous codename-bearing turns. A fresh session recovered both the codename and the resumed ending using MemoryKing context and tools. Session count at phase end: 5 distinct sessions, 7 Codex invocations, including two resumes.

## 2026-12-05 16:04:37 UTC — WSL2 full-access retry, phase 4

Passed both directions of isolation. In beta, MemoryKing did not supply alpha’s codename and the agent answered unknown. The beta session saved its invented project fact; in alpha the agent did not recover it and answered unknown. In alpha the assistant saved the standing date-format preference with `scope: user`. A new beta session received the preference in its session-start briefing, returned a one-line header with the date in ISO 8601, and created no file. `folders` listed `alpha → alpha [created]` and `beta → beta [created]`. Session count: 8 distinct sessions, 12 invocations including four resumes.

## 2026-12-05 16:05:10 UTC — WSL2 full-access retry, phase 5

Passed. `setup codex --remove` reported that it restored the MCP bridge configuration and deleted the hooks file. `--profile default stop` returned `{"running": false, "stopped": true}`; the scratch socket was gone. Backup and final `config.toml` compared byte for byte and both had SHA-256 `fc72dc886878208b6d7a4dde9fd74f7ce687d6cf7e925167b66ae903e4a670eb`. `hooks.json` was absent before and after. During the check, the real Codex directory saw session rollout JSONL, model metadata cache, other cache and temporary files, and SQLite databases or sidecars for logs, memories, state and thread history. This inventory includes ongoing activity from the coordinating Codex session. The login file was neither copied nor moved. The scratch tree was deleted, and the original `~/.memoryking` was left untouched apart from checking existence (no). No product changes. Session count: 8 distinct sessions, 12 invocations including four resumes.

| Phase | Check | Result |
| --- | --- | --- |
| 0 | WSL2, CLI version, prerequisites, documented hook lifecycle and signed-in session | Passed |
| 1 | Exact setup prompt, venv install, setup preview and summary, 0.5.0 version | Passed |
| 1 | Doctor and fresh-session MCP registration | Passed |
| 2 | Exact first-session prompt, note save/recall and MCP tool naming | Passed |
| 2 | Session-start briefing delivered | Passed |
| 2 | Prior fact in the first briefing | Not attempted (store had no prior project memory) |
| 3 | First attempt obeyed the no-tools request | Failed (assistant made MCP calls) |
| 3 | Hook-only repeat, long capture in parts, user record, hook timing and worker | Passed |
| 3 | Resume captured only the new turns; fresh session recovered codename and ending | Passed |
| 4 | Isolation in both directions, cross-project date preference and folder mappings | Passed |
| 5 | Remove setup, stop service, verify config and hooks, inventory Codex files, delete scratch and protect the real store | Passed |

## 2026-12-05 20:16:17 UTC — Codex after-turn hook check

WSL2, Codex CLI `0.174.0`. Four distinct live sessions (A–D). Used the Codex stdio app-server so threads stayed open between turns and each process could be controlled separately. Initialized a scratch HOME, scratch Git project and dedicated default MemoryKing profile; pointed Codex at its existing configuration for sign-in. All four runs disabled the MCP bridge per invocation. The observed turns made zero tool calls. Hook trust was supplied only as per-invocation hashes for the five reviewed setup entries. Codex warned that `bubblewrap` was not on PATH and said it would use its bundled copy. No turn failed.

| Step | Result | Evidence |
| --- | --- | --- |
| 1. Install pinned commit | Passed | Recreated the prior Python 3.12 virtual-environment layout after its scratch cleanup. Installed main commit `b1acb7ac2389f7d56e5f978df228e4e975eb8168`. `memoryking --version` printed `memoryking 0.5.0`. |
| 2. Setup and hook entries | Passed | Setup registered five command hooks. See entries below. |
| 3. Hooks only | Passed | MCP registration disabled for all four sessions using a per-invocation override. No tool calls observed. |
| 4. Session A, live counts | Passed | Read-only SQLite count while open: after turn 1, `codex-session` 1; after turn 2, `codex-session` 2. No other sources until close. Observation timestamps were 53 ms and 41 ms after the corresponding Stop started. Clean close added one `user-codex` record. |
| 5. Session B, hard kill | Passed | Sent SIGKILL as soon as `turn/completed` arrived. Codex exited −9. Read-only count found one new `codex-session` record on the next poll, about 52 ms after the process exited. No session-end capture observed. |
| 6. Session C, recall | Passed | Both the SessionStart and first UserPromptSubmit hook context contained both facts. The assistant answered both correctly with the bridge disabled. |
| 7. Timing and next prompt | Passed | Stop runs for five distinct completed turn IDs took 70, 59, 58, 59 and 59 ms. The additional steered response ran another Stop in 60 ms. Codex reported synchronous hook execution. A prompt sent on the first Stop start was acknowledged with the active turn ID before the Stop completion notification. Its UserPromptSubmit hook started after Stop completed. Codex accepted the prompt during Stop and deferred processing until afterward. |
| 8. Environment switch | Passed | With `MEMORYKING_TURN_HOOK=off`, the configured Stop command returned in 38 ms and the open session added zero records over 3 s. Clean close added one `codex-session` and one `user-codex` record, visible after about 103 ms. |
| 9. Setup switch and restore | Passed | `setup codex --no-turn-hook` removed Stop and left every other hook entry unchanged. Plain setup restored the entire original hook document byte for byte. |

Installed entries (all command hooks using `memoryking.hook_cli`, profile `default-agent`, host `codex`, and per-folder user-level scope):

| Event | Hook command | Timeout |
| --- | --- | --- |
| SessionStart | `hook session-start` (matcher `startup\|resume\|compact`) | 30 s |
| UserPromptSubmit | `hook prompt` | 5 s |
| PreCompact | `hook pre-compact` | 30 s |
| SessionEnd | `hook session-end` | 3 s |
| Stop | `hook turn` | 5 s |

After the re-enable check, removed the scratch registration and hooks with `setup codex --remove`. Scratch service stop returned `{"running": false, "stopped": true}`, the socket was gone and the scratch tree was deleted. The pre-test and final `config.toml` matched byte for byte (SHA-256 `fc72dc886878208b6d7a4dde9fd74f7ce687d6cf7e925167b66ae903e4a670eb`); `hooks.json` was absent before and after. Existing MemoryKing data was untouched. Codex retained its own session records. Only this board file was updated.
