#!/bin/sh
# The agent command of the long-history benchmark on Codex: one headless Codex session.
#
#   agent_codex.sh WORKDIR PROMPT_FILE
#   agent_codex.sh --check     the codex version, and whether it has every flag and setting below;
#                              no model is called
#
# The driver (`run --host codex`) starts it with a scrubbed environment: a fresh HOME, and
# CODEX_HOME set to that home's .codex, which holds the arm's own files and nothing else (for the
# memoryking arm what `memoryking setup codex` writes: config.toml with the memory tools and
# hooks.json). It signs in with CODEX_API_KEY, passed through, or with a link to the auth.json of a
# `codex login` (LONGHAUL_CODEX_LOGIN_HOME, made by the driver). LONGHAUL_MODEL names the model
# and LONGHAUL_CODEX_EFFORT the reasoning effort; without them Codex chooses.
#
# Flags and settings, the same in every arm, and why (Codex's documentation, read 2026-12-23:
# non-interactive mode, hooks, configuration reference, command-line reference):
#   exec --json           one prompt, then exit; JSON events, one a line (codex_stream.py)
#   --skip-git-repo-check the working directory is no git repository
#   --dangerously-bypass-hook-trust   run the hooks of CODEX_HOME/hooks.json: Codex skips a hook
#       until it was reviewed in `/hooks`, which a fresh home never was; the documentation names
#       this flag for automation whose hooks are vetted elsewhere, and these are MemoryKing's own
#   --sandbox workspace-write         commands may write in the working directory and the run's own
#       temporary directory only, and have no network
#   approval_policy="never"           nothing asks a person: what is not allowed fails, and the
#       model sees the failure. MemoryKing's tools need no approval by Codex's rule for a tool's
#       annotations (tests/test_longhaul_codex.py holds them to it)
#   sandbox_workspace_write.exclude_slash_tmp=true    /tmp, where the seeded stores are, is not
#       writable (it can still be read: the reach audit counts what reaches outside the run)
#   web_search="disabled"             no web search (the other hosts' arms have none)
#   features.memories=false           Codex's own memory off, so what a session recalls comes only
#       from the arm
#   features.multi_agent=false        no subagents; features.apps=false: no account connectors
#   check_for_update_on_startup=false no update check
#   cli_auth_credentials_store="file" the sign-in is read from CODEX_HOME, never from a keyring
# Codex has no turn limit and no budget flag: the driver's --timeout is the only limit. Never
# --ephemeral (no session file, so nothing is saved to memory) or --ignore-user-config (it drops
# the memory tools).
set -eu
SETTINGS='approval_policy="never"
sandbox_workspace_write.exclude_slash_tmp=true
web_search="disabled"
features.memories=false
features.multi_agent=false
features.apps=false
check_for_update_on_startup=false
cli_auth_credentials_store="file"'
if [ "${1:-}" = "--check" ]; then
  codex --version
  help=$(codex exec --help 2>&1)
  missing=0
  for flag in --json --skip-git-repo-check --dangerously-bypass-hook-trust --sandbox --model \
    --config; do
    if printf '%s\n' "$help" | grep -q -e "$flag"; then echo "ok      $flag"
    else echo "MISSING $flag"; missing=1; fi
  done
  features=$(codex features list 2>&1) || features=
  for feature in hooks memories multi_agent apps; do
    if printf '%s\n' "$features" | grep -q -e "^$feature[[:space:]]"; then
      echo "ok      feature $feature"
    else echo "MISSING feature $feature"; missing=1; fi
  done
  exit "$missing"
fi
workdir=$1
prompt=$2
cd "$workdir"
set --
[ -n "${LONGHAUL_MODEL:-}" ] && set -- "$@" --model "$LONGHAUL_MODEL"
[ -n "${LONGHAUL_CODEX_EFFORT:-}" ] &&
  set -- "$@" -c "model_reasoning_effort=\"$LONGHAUL_CODEX_EFFORT\""
while IFS= read -r setting; do
  set -- "$@" -c "$setting"
done <<END
$SETTINGS
END
exec codex exec --json --skip-git-repo-check --dangerously-bypass-hook-trust \
  --sandbox workspace-write "$@" "$(cat "$prompt")"
