#!/bin/sh
# The agent command of the long-history benchmark on Grok Build: one headless Grok Build session.
#
#   agent_grok.sh WORKDIR PROMPT_FILE ALLOW_FILE
#   agent_grok.sh --check     the grok version, and whether this grok accepts every flag below
#
# The driver (`run --host grok-build`) starts it with a scrubbed environment: a fresh HOME, and
# GROK_HOME set to that home's .grok, which holds the arm's own files and nothing else (for the
# memoryking arm what `memoryking setup grok-build` writes: config.toml with the memory tools,
# hooks/memoryking.json, rules/memoryking.md). It signs in with XAI_API_KEY, passed through, or
# with a link to the auth.json of a `grok login` (LONGHAUL_GROK_LOGIN_HOME, made by the driver).
# The model is `grok-build` unless LONGHAUL_MODEL names another.
#
# Flags and why (Grok Build's headless guide and CLI reference):
#   -p PROMPT --output-format streaming-json   one prompt, then exit; newline-delimited JSON
#       events, which the driver reads (benchmarks/longhaul/grok_stream.py)
#   --max-turns 60          the turn limit of the Claude Code arm
#   --no-memory             Grok Build's own cross-session memory off (as auto-memory is off for
#       Claude Code), so what a session recalls comes only from the arm
#   --trust                 trust the working directory, so the hooks run (they wait for trust)
#   --no-auto-update --disable-web-search --no-subagents   no update check, no web search (the
#       Claude Code arm has none), no subagents (their turns would not count against the limit)
#   --deny "WebFetch(*)"    no fetching (the Claude Code arm cannot fetch either)
#   permissions, by LONGHAUL_GROK_PERMISSIONS:
#     approve (default)  --always-approve: every tool call runs, in every arm alike; shell
#         commands are then not limited to those of the Claude Code arm, so the driver records
#         the tool inputs that reach outside the run (the reach audit, grok_stream.py). Stage T13
#         declares this mode: in a headless session a refused call ends the whole session (on
#         Claude Code the model sees the refusal and carries on), so under rules the commands a
#         model happens to try would decide a run, and differently by arm.
#     rules            --permission-mode default and one --allow per line of ALLOW_FILE: the
#         shell commands of the Claude Code arm (python, grep, ls, cat), the file tools, and
#         every tool the arm's MCP bridge lists; a call no rule allows is refused, which ends
#         the session.
# Hooks: Grok Build gives no hook's output to its model, so there is no start briefing and no
# prompt-time recall; the hooks only save. Session persistence stays on: the hooks read the
# session's transcript, and the fresh home is removed after the run.
set -eu
FLAGS="-p --output-format streaming-json --max-turns --model --no-memory --trust --no-auto-update \
--disable-web-search --no-subagents --deny --allow --permission-mode --always-approve"
if [ "${1:-}" = "--check" ]; then
  grok --version
  help=$(grok --help 2>&1)
  missing=0
  # A flag that `grok --help` does not list may still be one this grok accepts (some are hidden
  # from the help text): it counts as present when `grok FLAG --help` exits 0 while a flag no
  # grok has exits with an error. Whether a hidden flag also takes effect is for the rehearsal
  # to show (for --trust: the hooks ran and `grok inspect` shows the folder trusted).
  if grok --longhaul-no-such-flag --help > /dev/null 2>&1; then strict=0; else strict=1; fi
  for flag in $FLAGS; do
    if printf '%s\n' "$help" | grep -q -e "$flag"; then
      echo "ok      $flag"
    elif [ "$strict" = 1 ] && grok "$flag" --help > /dev/null 2>&1; then
      echo "hidden  $flag (accepted, not in grok --help)"
    else
      echo "MISSING $flag"
      missing=1
    fi
  done
  exit "$missing"
fi
workdir=$1
prompt=$2
allow=$3
# Grok Build loads no hooks from a shared temporary directory (tools/grok-build-checks.md): a
# working directory under one (sticky and writable by all, as /tmp is) would run without them.
# LONGHAUL_GROK_SHARED_TMP=allow skips this, for the tests' fake grok only.
dir=$workdir
[ "${LONGHAUL_GROK_SHARED_TMP:-}" = "allow" ] && dir=/
while [ "$dir" != "/" ] && [ -n "$dir" ]; do
  dir=$(dirname "$dir")
  if [ -n "$(find "$dir" -maxdepth 0 -perm -1002 2>/dev/null)" ]; then
    echo "agent_grok.sh: $workdir is under $dir, a shared temporary directory; give run --work a directory elsewhere" >&2
    exit 2
  fi
done
cd "$workdir"
mode=${LONGHAUL_GROK_PERMISSIONS:-approve}
set --
case $mode in
  rules)
    set -- --permission-mode default
    while IFS= read -r rule || [ -n "$rule" ]; do
      [ -n "$rule" ] && set -- "$@" --allow "$rule"
    done < "$allow"
    ;;
  approve)
    set -- --always-approve
    ;;
  *)
    echo "agent_grok.sh: LONGHAUL_GROK_PERMISSIONS must be rules or approve, not $mode" >&2
    exit 2
    ;;
esac
exec grok -p "$(cat "$prompt")" --model "${LONGHAUL_MODEL:-grok-build}" \
  --output-format streaming-json --max-turns 60 \
  --no-memory --trust --no-auto-update --disable-web-search --no-subagents \
  --deny "WebFetch(*)" "$@"
