"""Whether Codex will run the hooks setup wrote: Codex skips a hook until its user has reviewed it.

What this relies on was read on 2026-12-23, in Codex's hooks guide ("Review and trust hooks") and,
for the form of the record, in the published source of Codex CLI 0.129.0 (the first with a review)
to 0.180.0 (`codex-rs/hooks/src/engine/discovery.rs`, `config_rules.rs`):

- the review is kept in the user's `config.toml` as a table
  `[hooks.state."<hook file>:<event>:<group>:<handler>"]` with a `trusted_hash`, and `enabled =
  false` for a hook the user turned off;
- the hash is over the hook's event, matcher, command, timeout and message, so a hook whose
  definition changed needs a new review;
- a hook with no record, or with another hash, is listed and not run, unless Codex was started
  with `--dangerously-bypass-hook-trust`.

The place and the hash are Codex's own and not a documented interface. So a missing record is
reported as "not reviewed" and another hash as "changed", which a later Codex could make wrong by
moving either; the step given (`/hooks`) then shows the truth. A hook stored by a session started
with `--profile NAME` has its record in that profile's file, which is not read here. This module
only reads: whether to trust a hook is the user's decision.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path
from typing import Any

from memoryking import host_hooks

EVENTS = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "user_prompt_submit",
    "PreCompact": "pre_compact",
    "SessionEnd": "session_end",
    "Stop": "stop",
}
UNMATCHED = ("UserPromptSubmit", "Stop")  # events whose matcher Codex ignores
STEP = "start Codex, type /hooks, and review and trust MemoryKing's hooks there"
SKIPPED = "sessions are neither briefed nor saved, though the memory tools work"


def definition_hash(event: str, matcher: str | None, hook: dict[str, Any]) -> str:
    """The mark Codex keeps for a reviewed command hook."""
    timeout = hook.get("timeout")
    if event == "SessionEnd":
        timeout = min(max(1 if timeout is None else timeout, 1), 3)
    else:
        timeout = max(600 if timeout is None else timeout, 1)
    handler = {
        "type": "command",
        "command": hook.get("command"),
        "timeout": timeout,
        "async": bool(hook.get("async", False)),
    }
    if hook.get("statusMessage") is not None:
        handler["statusMessage"] = hook["statusMessage"]
    limit = hook.get("additionalContextLimit")
    if limit not in (None, 2_500) and event in ("SessionStart", "UserPromptSubmit"):
        handler["additionalContextLimit"] = limit
    identity: dict[str, Any] = {"event_name": EVENTS[event], "hooks": [handler]}
    if matcher is not None and event not in UNMATCHED:
        identity["matcher"] = matcher
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def states(hook_file: Path, config: Path) -> dict[str, str] | None:
    """For each event with a MemoryKing hook in `hook_file`: `reviewed`, `new` (no record of a
    review), `changed` (reviewed in another form) or `off` (turned off in Codex). None when a file
    cannot be read, so nothing can be said."""
    try:
        section = json.loads(hook_file.read_text(encoding="utf-8")).get("hooks", {})
        text = config.read_text(encoding="utf-8") if config.exists() else ""
        records = tomllib.loads(text).get("hooks", {}).get("state", {})
        kept: dict[str, dict[str, Any]] = {}
        for key, record in records.items():
            source, _, rest = key.strip().partition(".json:")
            if rest and isinstance(record, dict):
                if Path(source + ".json").resolve() == hook_file.resolve():
                    kept[rest] = record
        found: dict[str, str] = {}
        rank = ("reviewed", "off", "changed", "new")
        for event, label in EVENTS.items():
            for number, group in enumerate(section.get(event, [])):
                for place, hook in enumerate(group.get("hooks", [])):
                    line = host_hooks.command_line(hook)
                    if host_hooks.MARK not in line or " hook " not in line:
                        continue
                    record = kept.get(f"{label}:{number}:{place}", {})
                    trusted = record.get("trusted_hash")
                    if trusted is None:
                        state = "new"
                    elif trusted != definition_hash(event, group.get("matcher"), hook):
                        state = "changed"
                    else:
                        state = "off" if record.get("enabled") is False else "reviewed"
                    found[event] = max(found.get(event, state), state, key=rank.index)
        return found
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def finding(hook_file: Path, config: Path) -> tuple[bool, str]:
    """(nothing to do, what doctor says of the review)."""
    found = states(hook_file, config)
    if found is None:
        return False, (
            f"whether Codex runs these hooks could not be read from {config}: Codex skips a hook "
            f"until you have reviewed it; to see, {STEP}"
        )

    def named(state: str) -> str:
        return ", ".join(sorted(event for event, s in found.items() if s == state))

    parts = []
    if named("new"):
        parts.append(f"not reviewed in Codex yet: {named('new')}")
    if named("changed"):
        parts.append(f"changed since you reviewed them in Codex: {named('changed')}")
    if named("off"):
        parts.append(f"turned off in Codex: {named('off')}")
    if not parts:
        return True, f"reviewed in Codex ({config})"
    return False, (
        "; ".join(parts) + f". Codex skips such hooks without an error, so what they do is "
        f"missing ({SKIPPED} when it is all of them). To do once: {STEP}"
    )
