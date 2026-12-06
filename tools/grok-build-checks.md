# Grok Build checks

What only real Grok Build sessions can show. `tests/test_grok_build.py` covers setup, removal, the hook entries and the hooks' reading of events and transcripts in the shapes Grok Build documents, and `memoryking doctor --host grok-build --replay-hooks` replays the installed hooks; none of that has seen an event or a transcript from a live session. These checks settle what the documentation leaves open (which file a hook's `transcriptPath` names, the folder Grok Build starts the memory tools in, the fields of the start, compaction and end events) and run the moments roadmap item P11-1 asks for: a setup, a session that saves and a later one that recalls, a session kept in parts and resumed, two repositories kept apart, and removal.

Run them on macOS or Linux with Python 3.12, `git`, Grok Build 2.0.13 or later (`grok --version`; write the version down) and a Grok account you can sign in with. A session uses the account's model, so run as few prompts as the checks ask. Use the release candidate or the commit under test installed in a virtual environment (below `MK`, the path of its `memoryking` command). Write down, for each check, passed or what was seen instead, and copy the lines asked for.

**Scratch homes only.** Every check runs in one shell in which `HOME` and `GROK_HOME` point at scratch directories, so your own `~/.grok`, `~/.claude` (Grok Build reads Claude Code's hooks and MCP servers too) and `~/.memoryking` are never read or changed. Do not put the scratch directory under `/tmp`: Grok Build loads no project hooks from a shared temporary directory. Keep its path short (the store's socket path must stay under 100 bytes). Before starting, save a hash of your real configuration so check 12 can show it was not touched:

```sh
REAL_HOME=$HOME
( cd "$REAL_HOME" && ls -la .grok/config.toml .grok/hooks .grok/rules 2>&1; sha256sum .grok/config.toml 2>&1 ) > ~/mkg-real-before.txt
mkdir -p ~/mkg && S=$(cd ~/mkg && pwd)
export HOME=$S/home GROK_HOME=$S/home/.grok GROK_DISABLE_AUTOUPDATER=1
mkdir -p "$HOME/src/alpha" "$HOME/src/beta"
git -C "$HOME/src/alpha" init -q && git -C "$HOME/src/beta" init -q
grok login
```

`grok login` signs in for the scratch `GROK_HOME` only. Every `grok` session below is started with `--no-memory`, which turns off Grok Build's own cross-session memory for that process, so what a later session recalls can only have come from MemoryKing.

## Setup

1. **Dry run.** `cd "$HOME/src/alpha" && printf '# mine\n[ui]\ntheme = "auto"\n' > "$GROK_HOME/config.toml" && sha256sum "$GROK_HOME/config.toml" > "$S/config-before.txt"`, then `$MK setup grok-build --dry-run`. Expected: `[dry run]` lines for the MCP bridge in `.../home/.grok/config.toml`, the hooks in `.../home/.grok/hooks/memoryking.json` and the model instructions in `.../home/.grok/rules/memoryking.md`, each with its full contents; `sha256sum -c "$S/config-before.txt"` says `OK`; `ls "$HOME"` shows no `.memoryking`.
2. **Setup.** `$MK setup grok-build`. Expected: the summary names the three files, says `lean profile; Grok Build lists the tools as memoryking__<tool>`, says the hooks save before compaction, at the end and after each turn, that there is no start briefing or prompt recall, and that the folder must be trusted; scheduled backups on; the last line says MemoryKing works. `$GROK_HOME/config.toml` still begins with `# mine` and `[ui]`, followed by the marked block. Run it again: every file `unchanged`.
3. **What Grok Build loads.** `$MK --profile default doctor --host grok-build`. Expected: the `grok` version, the bridge and hooks files found, `grok inspect` reporting the four hook events (`session_start`, `stop`, `pre_compact`, `session_end`) from the user source, the `memoryking` MCP server from `config.toml`, the rule for the model, and the line `this folder is not trusted by Grok Build yet`. Then `grok mcp list-tools memoryking`: eleven tools. Then `grok mcp doctor memoryking`: the handshake succeeds.

## Sessions

4. **Trust, and a recorder for the live events.** First put a recorder beside the hooks, so the events Grok Build sends are kept as they are (it only copies them; check 11 removes it):

   ```sh
   cat > "$GROK_HOME/hooks/recorder.json" <<'JSON'
   {"hooks": {
     "SessionStart": [{"hooks": [{"type": "command", "command": "cat >> \"$HOME/events.jsonl\"; echo >> \"$HOME/events.jsonl\""}]}],
     "Stop":         [{"hooks": [{"type": "command", "command": "cat >> \"$HOME/events.jsonl\"; echo >> \"$HOME/events.jsonl\""}]}],
     "PreCompact":   [{"hooks": [{"type": "command", "command": "cat >> \"$HOME/events.jsonl\"; echo >> \"$HOME/events.jsonl\""}]}],
     "SessionEnd":   [{"hooks": [{"type": "command", "command": "cat >> \"$HOME/events.jsonl\"; echo >> \"$HOME/events.jsonl\""}]}]
   }}
   JSON
   ```

   Then in `alpha` start `grok --no-memory` and answer the trust question with yes (or type `/hooks-trust`), and `/exit`. Expected: `grok inspect --json` in `alpha` lists the recorder's four hooks beside MemoryKing's, and `projectTrusted` is true; `$HOME/events.jsonl` holds a `session_start` event (write down its fields: the documentation does not give them).
5. **A session that saves.** In `alpha`, start `grok --no-memory` and say: "Remember for this project: the quokka service listens on port 4917, and its deploys are blocked on Fridays." Let it answer, then `/exit`. Expected, from the scratch shell:
   - `$HOME/events.jsonl` holds a `stop` event with `"reason":"end_turn"` and, at exit, a `stop` with `shutdown` or `channel_closed` and a `session_end`. Copy one event of each kind into the result, and write down every field name of the `session_start`, `pre_compact` (check 7) and `session_end` events: the documentation does not give them.
   - The `transcriptPath` of the `end_turn` event: write down which file it names (`updates.jsonl`, `chat_history.jsonl`, another, or none) and copy its first five lines. If it is empty or missing, the hooks store nothing; write that down and stop the session checks here.
   - `$MK --profile default folders` lists `.../src/alpha  ->  alpha  [created]`.
   - `$MK --profile default recall --project alpha --query "quokka port"` shows the sentence, from source `grok-session`, once, and the user's turn is not repeated across several records.
   - Whether the model called `memoryking__remember` itself (the session's tool calls show it): write it down; the hooks store the turn either way.
6. **A later session that recalls.** In `alpha`, start `grok --no-memory` again and ask: "Which port does the quokka service use, and when are its deploys blocked?" Expected: the answer names 4917 and Fridays, and the session's tool calls show it used `memoryking__recall` (through `use_tool`) before answering, because of the rule; there is no briefing at the start. If it answers without calling a memory tool, write that down: it means the rule did not reach the model, or the model ignored it.
7. **A session kept in parts, and resumed.** In `alpha`, start `grok --no-memory` and have a session long enough to be stored in several parts: paste or ask for ten answers of about 400 words each about made-up components, with one sentence among them that says "The kestrel queue drains every 90 seconds." Type `/compact`, then two more turns, then `/exit`. Then `grok --no-memory -c` (or `grok --no-memory --resume`, choosing it), add one more turn, and `/exit`. Expected: `events.jsonl` has a `pre_compact` event (write its fields down) and the resumed session's events carry the same session id as before; `$MK --profile default recall --project alpha --query "kestrel queue drains"` finds the sentence once; the parts from before and after the compaction and after the resume are each stored once (no part's text appears twice in `recall --project alpha --query` for a sentence from it); and a new session in `alpha` asked "How often does the kestrel queue drain?" answers 90 seconds through `memoryking__recall`.
8. **Where the memory tools run.** In `beta`, trust it (as in check 4), start `grok --no-memory` and say: "Use the memoryking recall tool to look up the quokka port. Do not guess." Expected: the tool finds nothing, because `beta` is its own project; `$MK --profile default folders` lists `.../src/beta  ->  beta  [created]`. If the tool answers with 4917, the bridge did not run in `beta`: write down which folder it used (`ls -l /proc/$(pgrep -f memoryking.mcp_bridge | head -1)/cwd` on Linux while the session is open), because per-folder projects then need `--project NAME` or `--scope project` for Grok Build, which the guides must say.
9. **Two repositories kept apart.** Still in `beta`, say: "Remember for this project: the quokka service in this repository listens on port 6020." `/exit`. Then a new session in `alpha` asking for the quokka port, and one in `beta`. Expected: `alpha` answers 4917 and `beta` 6020, each through `memoryking__recall`, and neither mentions the other's port. `$MK --profile default recall --project beta --query "quokka port"` shows only 6020.

## Doctor and the replay

10. **Doctor and the hook replay.** In `alpha`: `$MK --profile default doctor --host grok-build --replay-hooks`. Expected: each step passes (the start hook prints nothing, a turn, a compaction, the session-end `Stop` stores nothing, the end, a second start, and the bridge recalls what was saved), ending `hooks replay: pass`. The replay saves into the project of the folder it runs in, so `alpha` now also holds one made-up `release-<tag> deploy window` fact; that is expected. Then compare the shapes it sends with what check 5 recorded: every field the hooks read (`hookEventName`, `sessionId`, `cwd`, `transcriptPath`, `reason`) must be in the live events with the same name; write down any that differ.

## Removal

11. **Remove.** Delete the recorder: `rm "$GROK_HOME/hooks/recorder.json"`. Then in `alpha`: `$MK setup grok-build --remove`. Expected: the summary says the hooks, the rule and the MCP bridge were removed, and that the store, the credential and the backups are kept. `sha256sum -c "$S/config-before.txt"` says `OK` (the file as check 1 wrote it, byte for byte); `ls "$GROK_HOME/hooks" "$GROK_HOME/rules"` shows no `memoryking.json` or `memoryking.md` (or the directories are gone if setup made them); `grok inspect --json` lists no `memoryking` hook or MCP server; `grok mcp list` shows no `memoryking`. A session in `alpha` starts and runs one prompt with no hook error. Then `$MK --profile default stop`.
12. **Your own configuration was not touched.** Reset the shell to your real home (`export HOME=$REAL_HOME; unset GROK_HOME`), then run the command that made `~/mkg-real-before.txt` again into `~/mkg-real-after.txt` and `diff ~/mkg-real-before.txt ~/mkg-real-after.txt`. Expected: no difference. Then remove the scratch directory (`rm -rf ~/mkg ~/mkg-real-*.txt`) once the results are written down.

Write the results into the roadmap's P11-1 entry: the Grok Build version, each check passed or what was seen, the recorded event fields and the transcript file. If check 5 or 8 found something the guides do not say, change the hooks or the guides first and run the affected checks again.
