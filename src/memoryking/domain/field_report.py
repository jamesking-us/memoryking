"""What `memoryking report` may hold: a closed list of typed fields, and nothing else.

A report is meant to be sent to someone else, so it must not carry a word a user chose: no
stored text, no question, no name of a project, folder, file, host, user, profile, credential or
source, no path and no identifier. That is not done by cleaning text. A report has no field that
could hold text: every value is a number, a boolean, one of MemoryKing's own fixed codes, or a
version made of digits, and `checked` copies a value into the report only when it is one of
those. A field that is not listed here, a code that is not in its set, or a string where a
number belongs raises `ReportValue`, and nothing of it is written or repeated in the error.

`docs/reference.md` (The field report) lists every field; a test holds the two together.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from memoryking.domain.hints import HINTS

FORMAT = 1
OTHER = "other"
LARGEST = 1 << 53


class ReportValue(ValueError):
    """A value the report has no place for. Names the field, never the value."""


@dataclass(frozen=True)
class Count:
    """A whole number, 0 or more."""


@dataclass(frozen=True)
class Flag:
    """True or false."""


@dataclass(frozen=True)
class Version:
    """Digits and dots, with a pre-release suffix (`0.10.0`, `1.2rc1`)."""


@dataclass(frozen=True)
class Code:
    """One word of a fixed set."""

    words: frozenset[str]


@dataclass(frozen=True)
class Maybe:
    """The value, or null when it is not known or not counted."""

    of: Any


@dataclass(frozen=True)
class Listed:
    """A list of the same thing."""

    of: Any


@dataclass(frozen=True)
class By:
    """A map whose keys are words of a fixed set."""

    words: frozenset[str]
    of: Any


VERSION = re.compile(
    r"[0-9]{1,5}(\.[0-9]{1,8}){1,3}((a|b|rc)[0-9]{1,4})?(\.(post|dev)[0-9]{1,4})?", re.ASCII
)


def version(text: Any) -> str | None:
    """The public part of a version, or None when it is not made as one (a local suffix such as
    `+build` could hold any word, so it is left out)."""
    public = str(text or "").split("+")[0]
    return public if VERSION.fullmatch(public) else None


def one_of(word: Any, words: Iterable[str]) -> str:
    """The word when it is one of the fixed set, else `other`: what a user chose is counted,
    never named."""
    return word if isinstance(word, str) and word in words else OTHER


def words(*items: str) -> frozenset[str]:
    return frozenset(items)


def checked(value: Any, spec: Any, at: str = "report") -> Any:
    """A copy of `value` holding only what `spec` allows; `ReportValue` for anything else."""
    if isinstance(spec, Maybe):
        return None if value is None else checked(value, spec.of, at)
    if isinstance(spec, dict):
        if not isinstance(value, dict) or value.keys() != spec.keys():
            raise ReportValue(at)
        return {name: checked(value[name], part, f"{at}.{name}") for name, part in spec.items()}
    if isinstance(spec, Listed):
        if not isinstance(value, list):
            raise ReportValue(at)
        return [checked(item, spec.of, at + "[]") for item in value]
    if isinstance(spec, By):
        if not isinstance(value, dict) or not all(
            type(key) is str and key in spec.words for key in value
        ):
            raise ReportValue(at)
        return {key: checked(value[key], spec.of, at + ".*") for key in sorted(value)}
    if isinstance(spec, Flag) and type(value) is bool:
        return value
    if isinstance(spec, Count) and type(value) is int and 0 <= value < LARGEST:
        return value
    if isinstance(spec, Code) and type(value) is str and value in spec.words:
        return value
    if isinstance(spec, Version) and type(value) is str and VERSION.fullmatch(value):
        return value
    raise ReportValue(at)


# --- The fixed sets ---------------------------------------------------------------------

HOSTS = ("claude-code", "codex", "grok-build")
_NAMES = ("claude", "codex", "grok")
HOOKS = words("session-start", "prompt", "turn", "pre-compact", "session-end")
# The sources MemoryKing's own hooks and commands write, as they are stored, and what the
# report calls them; any other source was chosen by somebody.
SOURCES = {
    **{f"{n}-{k}": f"{n}-{k}" for n in _NAMES for k in ("session", "compact", "tool")},
    **{f"user-{n}": f"user-{n}" for n in _NAMES},
    **{f"user-{n}-preference": f"user-{n}-preference" for n in _NAMES},
    **{"agent": "agent", "cli": "cli", "setup": "setup"},
}
SOURCE_CLASSES = words(*SOURCES.values(), OTHER)

LENGTHS = (
    (200, "under_200"),
    (500, "under_500"),
    (1_000, "under_1000"),
    (2_000, "under_2000"),
    (4_000, "under_4000"),
    (8_000, "under_8000"),
    (16_000, "under_16000"),
)
LONGEST = "16000_or_more"
LENGTH_BUCKETS = words(*(name for _, name in LENGTHS), LONGEST, "unknown")
DAY_MS = 86_400_000
AGES = (
    (1, "under_1_day"),
    (7, "under_7_days"),
    (30, "under_30_days"),
    (90, "under_90_days"),
    (365, "under_1_year"),
)
OLDEST = "1_year_or_more"
AGE_BUCKETS = words(*(name for _, name in AGES), OLDEST, "in_the_future")


def length_bucket(size: int | None) -> str:
    if size is None:
        return "unknown"
    return next((name for limit, name in LENGTHS if size < limit), LONGEST)


def age_bucket(age_ms: int) -> str:
    if age_ms < 0:
        return "in_the_future"
    return next((name for days, name in AGES if age_ms < days * DAY_MS), OLDEST)


# Why something is missing from a report, beside the service's own error codes.
REASONS = words(
    "not_permitted",  # the credential may not count it
    "no_store",  # no store was found to report on
    "store_missing",  # the profile's store has no database
    "store_unreadable",  # the database is damaged, locked or cannot be opened
    "older_format",  # the store is in an older format that lacks what is counted
    "credential_unreadable",
    "control_unreadable",
    "file_unreadable",
    "value_refused",  # a value did not fit the report's closed list of fields
    "unexpected",
)
ERRORS = words(*HINTS, *REASONS, OTHER)

SECTIONS = words(
    "hosts", "service", "store", "records", "projects", "credentials", "capacity", "word_index",
    "semantic", "deliveries", "hook_runs", "service_log", "backups", "doctor", "authority",
)  # fmt: skip
MODELS = words("bge-small-en-v1-5-onnx", "minilm-l6-v2-onnx", OTHER)
JOB_STATES = words("pending", "leased", "complete", "noop", "dead", "withheld", OTHER)
DELIVERY_KINDS = words(
    "brief",
    "brief_packet",
    "session_start",
    "grep",
    "atlas",
    "checkpoint_resume",
    "adapter_resume",
    OTHER,
)
CHECKS = words(
    "python", "store_directory", "control_directory", "directory_layout", "socket_path", "socket",
    "schema", "lexical_index", "journal", "clock", "tokenizer", "embeddings_runtime",
    "embedding_model", "reranker_model", "backups", "capacity", "daemon", "service",
    "semantic_index",
    "claude_hooks", "claude_store", "codex_hooks", "codex_store", "grok_hooks", "grok_store",
    OTHER,
)  # fmt: skip
CAPACITY = words(
    "jobs", "rendered_artifacts", "rendered_bytes", "operation_intents", "processing_usage",
    "checkpoints", "checkpoint_bytes", "handoffs", "handoff_views", "experience_records",
)  # fmt: skip
# Lines of the service's log that tell of trouble, by the name of their event.
LOG_EVENTS = words(
    "internal_error", "service_busy", "attempt_failed", "paused", "enable_skipped", "child_failed"
)
# Names of the exceptions Python and SQLite raise by themselves; any other is `other`.
EXCEPTIONS = words(
    "AssertionError", "AttributeError", "BlockingIOError", "BrokenPipeError", "ConnectionError",
    "ConnectionRefusedError", "ConnectionResetError", "DatabaseError", "FileExistsError",
    "FileNotFoundError", "ImportError", "IndexError", "IntegrityError", "InterfaceError",
    "IsADirectoryError", "KeyError", "LocalError", "MemoryError", "ModuleNotFoundError",
    "NotADirectoryError", "NotSupportedError", "OSError", "OperationalError", "OverflowError",
    "PermissionError", "ProgrammingError", "RecursionError", "RuntimeError", "TimeoutError",
    "TypeError", "UnicodeDecodeError", "UnicodeEncodeError", "ValueError", "ZeroDivisionError",
)  # fmt: skip

# --- The fields -------------------------------------------------------------------------

COUNT, FLAG = Count(), Flag()
ERROR = Code(ERRORS)

REPORT: dict[str, Any] = {
    "report": Code(words("memoryking-field-report")),
    "format": COUNT,
    "created_ms": COUNT,
    # What was counted: everything (`administrator`), only what the credential may read
    # (`credential`), or nothing of a store (`none`).
    "authority": Code(words("administrator", "credential", "none")),
    "versions": {
        "memoryking": Maybe(Version()),
        "python": Maybe(Version()),
        "sqlite": Maybe(Version()),
        "onnxruntime": Maybe(Version()),
        "numpy": Maybe(Version()),
        "tokenizers": Maybe(Version()),
        "tiktoken": Maybe(Version()),
    },
    "platform": {
        "system": Code(words("linux", "macos", "windows", OTHER)),
        "machine": Code(words("x86_64", "arm64", OTHER)),
        "wsl": FLAG,
        "container": FLAG,
    },
    "profiles": Maybe(COUNT),
    "distinct_stores": Maybe(COUNT),
    "hosts": Maybe(
        By(
            words(*HOSTS),
            {
                "hooks": Listed(Code(HOOKS)),
                "memory_tools": FLAG,
                "one_store": Maybe(FLAG),
            },
        )
    ),
    "service": Maybe(
        {
            "running": FLAG,
            "starts_on_demand": Maybe(FLAG),
            "answer_ms": Maybe(COUNT),
            "version": Maybe(Version()),
            "version_matches": Maybe(FLAG),
        }
    ),
    "store": Maybe(
        {
            "format": Maybe(COUNT),
            "current_format": COUNT,
            "position": Maybe(COUNT),
            "database_bytes": COUNT,
            "free_bytes": Maybe(COUNT),
            "write_ahead_bytes": COUNT,
            "text_files": COUNT,
            "text_bytes": COUNT,
            "control_bytes": COUNT,
        }
    ),
    "records": Maybe(
        {
            "total": COUNT,
            "held": Maybe(COUNT),
            "purged": Maybe(COUNT),
            "private": COUNT,
            "claims": Maybe(COUNT),
            "distinct_sources": COUNT,
            "by_length": By(LENGTH_BUCKETS, COUNT),
            "by_age": By(AGE_BUCKETS, COUNT),
            "by_source": By(SOURCE_CLASSES, COUNT),
        }
    ),
    "projects": Maybe({"total": COUNT, "user_scopes": COUNT, "largest_records": COUNT}),
    "credentials": Maybe({"principals": COUNT, "grants": COUNT, "expired": COUNT}),
    "capacity": Maybe(By(CAPACITY, {"used": COUNT, "limit": COUNT})),
    "word_index": Maybe(
        {
            "state": Code(words("current", "rebuilding", "legacy")),
            "configuration": Code(words("lexical-v1", "lexical-v2", OTHER)),
            "percent_complete": COUNT,
            "records_left": COUNT,
        }
    ),
    "semantic": Maybe(
        {
            "loaded": Maybe(FLAG),
            "model": Maybe(Code(MODELS)),
            "indexes": Listed(
                {
                    "model": Code(MODELS),
                    "enabled": FLAG,
                    "in_use": Maybe(FLAG),
                    "vectors": COUNT,
                    "records": COUNT,
                    "indexed": COUNT,
                    "withheld": COUNT,
                    "failed": COUNT,
                    "left": COUNT,
                    "percent_indexed": COUNT,
                    "stalled": Maybe(Code(words("no_jobs", "no_progress"))),
                    "error": Maybe(ERROR),
                    "jobs": By(JOB_STATES, COUNT),
                    "never_attempted": COUNT,
                }
            ),
        }
    ),
    "deliveries": Maybe(
        By(
            DELIVERY_KINDS,
            {
                "total": COUNT,
                "last_7_days": COUNT,
                "nothing_relevant": COUNT,
                "over_budget": COUNT,
                "at_least_90_percent_of_budget": COUNT,
                "median_tokens": COUNT,
                "largest_tokens": COUNT,
                "median_budget": COUNT,
                "median_bytes": COUNT,
            },
        )
    ),
    "hook_runs": Maybe(
        {
            "by_hook": By(
                HOOKS,
                {
                    "total": COUNT,
                    "last_7_days": COUNT,
                    "failed": COUNT,
                    "median_ms": COUNT,
                    "p90_ms": COUNT,
                    "largest_ms": COUNT,
                    "median_output_chars": COUNT,
                    "failures": By(ERRORS, COUNT),
                },
            ),
            "in_background": COUNT,
            "background_failures": By(ERRORS, COUNT),
            "unreadable_lines": COUNT,
            "captures_waiting": COUNT,
            "captures_retried": COUNT,
        }
    ),
    "service_log": Maybe(
        {
            "bytes": COUNT,
            "events": By(LOG_EVENTS, COUNT),
            "errors": By(ERRORS | EXCEPTIONS, COUNT),
        }
    ),
    "backups": Maybe({"scheduled": FLAG, "complete": COUNT, "newest_age_hours": Maybe(COUNT)}),
    "doctor": Maybe(
        Listed(
            {
                "check": Code(CHECKS),
                "level": Code(words("ok", "warn", "fail")),
                "error": Maybe(ERROR),
            }
        )
    ),
    # A section that is null, or that could be filled only in part, and why.
    "not_reported": By(SECTIONS, ERROR),
}


def fields(spec: Any = None, at: str = "") -> list[str]:
    """Every field of the report by its path, for the reference and its test."""
    spec = REPORT if spec is None else spec
    if isinstance(spec, Maybe):
        return fields(spec.of, at)
    if isinstance(spec, dict):
        return [
            path
            for name, part in spec.items()
            for path in fields(part, f"{at}.{name}" if at else name)
        ]
    if isinstance(spec, Listed):
        return fields(spec.of, at + "[]")
    if isinstance(spec, By):
        return fields(spec.of, at + ".*")
    return [at]
