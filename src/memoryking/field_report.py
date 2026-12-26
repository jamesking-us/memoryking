"""`memoryking report`: what a problem on somebody's machine needs to be understood, safe to send.

It gathers what `status`, `doctor`, `semantic status` and the hooks' own log know into one JSON
file, and sends it nowhere. What the file may hold is decided by `domain.field_report`, a closed
list of typed fields: numbers, booleans, MemoryKing's own codes and versions. This module only
fills those fields, and every section passes through `checked` before it is kept.

Each section is gathered on its own. One that cannot be (the service is down, the store is
damaged or in an older format, the credential may not count it) is null, and `not_reported` says
why with a code; the rest of the report is still written. Nothing is started, migrated or
changed: the service is asked if it runs, and the store is read read-only beside it.

The credential is the profile's, as `doctor` uses it. An administrator's counts everything. An
agent's counts the records it may read and its own deliveries, and the sections about the whole
store are left out as `not_permitted`.
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import sqlite3
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from memoryking import __version__, daemon, hook_log, hook_spool, profiles
from memoryking.adapters import platform_support
from memoryking.adapters.local_ipc import request
from memoryking.domain import field_report as shape
from memoryking.domain.lexicon import INDEX_CONFIGURATION
from memoryking.domain.local import LocalError

MARK = "memoryking-field-report"
LOG_BYTES = 2_097_152  # of the service's log, its newest part
WHOLE_STORE = (
    "service_log", "store", "credentials", "capacity", "word_index", "semantic", "hook_runs",
    "backups",
)  # fmt: skip


class NotCounted(Exception):
    """A section that cannot be counted, with the reason `not_reported` gives."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def code_of(exc: BaseException) -> str:
    """The fixed code an error is reported by: never its message."""
    if isinstance(exc, NotCounted):
        return shape.one_of(exc.reason, shape.ERRORS)
    if isinstance(exc, LocalError):
        return shape.one_of(exc.code, shape.ERRORS)
    if isinstance(exc, shape.ReportValue):
        return "value_refused"
    if isinstance(exc, sqlite3.OperationalError) and "no such" in str(exc):
        return "older_format"
    if isinstance(exc, sqlite3.Error):
        return "store_unreadable"
    if isinstance(exc, OSError):
        return "file_unreadable"
    return "unexpected"


def median(values: Iterable[int]) -> int:
    ordered = sorted(values)
    return ordered[len(ordered) // 2] if ordered else 0


def p90(values: Iterable[int]) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, len(ordered) * 9 // 10)] if ordered else 0


def whole(value: Any) -> int:
    """A number from a file or a store as a count: 0 for anything that is not one."""
    return value if type(value) is int and 0 <= value < shape.LARGEST else 0


def size_of(path: Path) -> int:
    try:
        return path.lstat().st_size
    except OSError:
        return 0


def tree(path: Path) -> tuple[int, int]:
    """(files, bytes) under a directory, following no link."""
    files = total = 0
    for folder, _, names in os.walk(path):
        for name in names:
            files += 1
            total += size_of(Path(folder) / name)
    return files, total


class Report:
    """One report being gathered, for the store and the credential the arguments name."""

    def __init__(self, args: Any, doctor: Callable[..., list[tuple[str, str, str]]]):
        self.args, self.doctor = args, doctor
        self.missing: dict[str, str] = {}
        self.body: dict[str, Any] = {}
        self.reader: Any = None
        self.token: str | None = None
        self.status: dict[str, Any] | None = None
        self.authority = "none"
        self.sizes: list[int] = []  # records counted in each project

    def section(self, name: str, gather: Callable[[], Any]) -> None:
        """Gather one section, or leave it null with the code of what stopped it."""
        self.body[name] = None
        if name in self.missing:
            return
        try:
            self.body[name] = shape.checked(gather(), shape.REPORT[name], name)
        except Exception as exc:
            self.missing[name] = code_of(exc)

    def build(self) -> dict[str, Any]:
        self.connect()
        store_wide = () if self.authority == "administrator" else WHOLE_STORE
        if self.authority != "none":
            self.missing.update(dict.fromkeys(store_wide, "not_permitted"))
        else:
            why = self.missing.get("authority", "no_store")
            self.missing.update(
                dict.fromkeys((*WHOLE_STORE, "records", "projects", "deliveries"), why)
            )
        self.body["profiles"], self.body["distinct_stores"] = self.known_stores()
        self.section("hosts", hosts)
        self.section("service", self.service)
        self.section("store", self.store)
        for name in ("records", "projects", "credentials", "capacity", "word_index", "semantic"):
            self.section(name, self.counted(getattr(self, name)))
        self.section("deliveries", self.counted(self.deliveries))
        self.section("hook_runs", lambda: hook_runs(Path(self.args.control)))
        self.section("service_log", lambda: service_log(Path(self.args.store) / daemon.LOG))
        self.section("backups", self.backups)
        self.section("doctor", self.checks)
        if self.reader is not None:
            self.reader.close()
        whole_report = {
            "report": MARK,
            "format": shape.FORMAT,
            "created_ms": int(time.time() * 1000),
            "authority": self.authority,
            "versions": versions(),
            "platform": system(),
            **self.body,
            "not_reported": self.missing,
        }
        return dict(shape.checked(whole_report, shape.REPORT))

    # --- The store and who asks -----------------------------------------------------------

    def connect(self) -> None:
        """Find the store and what the credential may count; a failure is a code, not an end."""
        args = self.args
        try:
            if not platform_support.LOCAL_STORE_SUPPORTED or args.relay:
                raise LocalError(platform_support.STORE_UNSUPPORTED)
            if args.profile is None and args.store is None:
                known = profiles.load(args.config)
                args.profile = (
                    "default" if "default" in known else next(iter(known), None)
                )  # the profile setup makes, or the first there is
            profiles.apply(args, args.profile, args.config)
            if args.store is None or args.control is None:
                raise NotCounted("no_store")
            if args.socket is None:
                args.socket = args.store / "service.sock"
        except Exception as exc:
            self.missing["authority"] = code_of(exc)
            args.store = args.control = args.socket = None
            return
        from memoryking.adapters.store_reader import StoreReader
        from memoryking.setup_existing import same_credential

        own = args.control / "owner.credential"
        if args.credential is None:
            args.credential = own
        is_owner = same_credential(args.credential, own) and args.credential.is_file()
        failed: str | None = None
        try:
            self.token = args.credential.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            failed = "credential_unreadable"
        try:
            if not (args.store / "store.sqlite").is_file():
                raise NotCounted("store_missing")
            self.reader = StoreReader(args.store, args.control)
        except Exception as exc:
            damaged = code_of(exc)
            self.missing.update(
                dict.fromkeys(
                    ("records", "projects", "credentials", "capacity", "word_index",
                     "semantic", "deliveries"),
                    damaged,
                )
            )  # fmt: skip
            failed = failed or damaged
        if self.reader is not None and self.token is not None:
            try:
                administrator = self.reader.authorize(self.token)
                self.authority = "administrator" if administrator else "credential"
                return
            except LocalError as exc:
                failed = code_of(exc)
                if exc.code in {"denied", "credential_replaced", "history_changed"}:
                    is_owner = False  # refused, not unchecked
            except Exception as exc:  # an older format, or a damaged grant table or key
                failed = code_of(exc)
        if is_owner and self.reader is not None:
            # Whoever holds the owner's own file is the owner, also where the store is too old
            # or too damaged to check it.
            try:
                self.reader.owner_without_control()
                self.authority = "administrator"
                self.missing["authority"] = failed or "control_unreadable"
                return
            except Exception as exc:
                failed = failed or code_of(exc)
        if is_owner:
            self.authority = "administrator"
        self.missing["authority"] = failed or "credential_unreadable"

    def counted(self, count: Callable[[Any], Any]) -> Callable[[], Any]:
        def gather() -> Any:
            if self.reader is None:
                raise NotCounted("store_unreadable")
            return count(self.reader)

        return gather

    def known_stores(self) -> tuple[int | None, int | None]:
        try:
            known = profiles.load(self.args.config)
        except Exception:
            return None, None
        return len(known), len({str(Path(v["store"]).resolve()) for v in known.values()})

    # --- The sections ---------------------------------------------------------------------

    def service(self) -> dict[str, Any]:
        if self.args.socket is None:
            raise NotCounted(self.missing.get("authority", "no_store"))
        result: dict[str, Any] = {
            "running": daemon.alive(self.args.socket),
            "starts_on_demand": None,
            "answer_ms": None,
            "version": None,
            "version_matches": None,
        }
        if self.args.profile is not None:
            named = profiles.resolve(self.args.profile, self.args.config)
            result["starts_on_demand"] = bool(named.get("autostart"))
        if result["running"] and self.authority == "administrator" and self.token:
            started = time.monotonic()
            try:
                self.status = request(self.args.socket, self.token, "status", {"project": "main"})
                result["answer_ms"] = int((time.monotonic() - started) * 1000)
            except (LocalError, OSError):
                self.status = None  # `doctor` reports the code
        if result["running"]:
            result["version"] = service_version(self.args.store)
            if result["version"] is not None:
                result["version_matches"] = result["version"] == shape.version(__version__)
        return result

    def store(self) -> dict[str, Any]:
        from memoryking.adapters.local_store import SCHEMA_VERSION

        reader = self.reader
        if reader is None:  # the sizes of its files still say something
            self.missing["store"] = self.missing.get("records", "store_unreadable")
        files, size = tree(self.args.store / "blobs")
        return {
            "format": reader.version if reader else None,
            "current_format": SCHEMA_VERSION,
            "position": reader.position() if reader else None,
            "database_bytes": size_of(self.args.store / "store.sqlite"),
            "free_bytes": reader.free_bytes() if reader else None,
            "write_ahead_bytes": size_of(self.args.store / "store.sqlite-wal"),
            "text_files": files,
            "text_bytes": size,
            "control_bytes": tree(self.args.control)[1],
        }

    def projects(self, reader: Any) -> dict[str, Any]:
        from memoryking.adapters.store_reader import user_scopes

        found = reader.readable_projects()
        return {
            "total": len(found) - user_scopes(found),
            "user_scopes": user_scopes(found),
            "largest_records": max(self.sizes, default=0),
        }

    def records(self, reader: Any) -> dict[str, Any]:
        now = int(time.time() * 1000)
        lengths: Counter[str] = Counter()
        ages: Counter[str] = Counter()
        classes: Counter[str] = Counter()
        sources: set[str] = set()
        private = 0
        for project in reader.readable_projects():
            before = sum(lengths.values())
            for size, observed, source, restricted in reader.records(project):
                lengths[shape.length_bucket(size)] += 1
                ages[shape.age_bucket(now - observed)] += 1
                classes[shape.SOURCES.get(source, shape.OTHER)] += 1
                sources.add(source)
                private += restricted
            self.sizes.append(sum(lengths.values()) - before)
        every = self.authority == "administrator"

        def number(statement: str) -> int | None:
            if not every:
                return None
            try:
                return int(reader.number(statement, reader.of))
            except sqlite3.OperationalError:  # a store from before holds or claims existed
                return None

        return {
            "total": sum(lengths.values()),
            "held": number(
                "SELECT count(*) FROM observation_holds h JOIN observations o ON "
                "o.tenant=h.tenant AND o.id=h.id WHERE h.tenant=? AND h.state='held' "
                "AND o.deleted=0"
            ),
            "purged": number("SELECT count(*) FROM observations WHERE tenant=? AND deleted=1"),
            "private": private,
            "claims": number("SELECT count(*) FROM families WHERE tenant=?"),
            "distinct_sources": len(sources),
            "by_length": dict(lengths),
            "by_age": dict(ages),
            "by_source": dict(classes),
        }

    def credentials(self, reader: Any) -> dict[str, Any]:
        principals, grants, expired = reader.grants_held()
        return {"principals": principals, "grants": grants, "expired": expired}

    def capacity(self, reader: Any) -> dict[str, Any]:
        return {
            name: {"used": item["used"], "limit": item["limit"]}
            for name, item in reader.capacity().items()
            if name in shape.CAPACITY
        }

    def word_index(self, reader: Any) -> dict[str, Any]:
        try:
            found = reader.word_index()
        except sqlite3.OperationalError:  # before the index had a state: all of it is old
            total = reader.number(
                "SELECT count(*) FROM observations WHERE tenant=? AND deleted=0", reader.of
            )
            found = {
                "state": "legacy" if total else "current",
                "configuration": "lexical-v1" if total else INDEX_CONFIGURATION,
                "percent_complete": 0 if total else 100,
                "remaining_observations": total,
            }
        return {
            "state": found["state"],
            "configuration": shape.one_of(found["configuration"], ("lexical-v1", "lexical-v2")),
            "percent_complete": found.get("percent_complete", 100),
            "records_left": found.get("remaining_observations", 0),
        }

    def semantic(self, reader: Any) -> dict[str, Any]:
        from memoryking.adapters.local_embeddings import SUPPORTED, model_manifest
        from memoryking.domain.embeddings import fingerprint

        names = {fingerprint(model_manifest(name)): name for name in SUPPORTED}
        live = (self.status or {}).get("semantic")
        # What only the running service knows (whether it progresses), by project and place;
        # the project's name is a key here and goes no further.
        known: dict[tuple[Any, Any], Any] = {}
        if live is not None:
            seen: Counter[str] = Counter()
            for item in live["partitions"]:
                known[item["project"], seen[item["project"]]] = item
                seen[item["project"]] += 1
        place: Counter[str] = Counter()
        indexes = []
        for item in reader.semantic():
            running = known.get((item["project"], place[item["project"]]), {})
            place[item["project"]] += 1
            jobs: Counter[str] = Counter()
            for state, count in item["jobs"].items():
                jobs[shape.one_of(state, shape.JOB_STATES)] += count
            stalled = running.get("stalled", item.get("stalled"))
            error = running.get("error")
            indexes.append(
                {
                    "model": names.get(item["fingerprint"], shape.OTHER),
                    "enabled": item["state"] != "disabled",
                    "in_use": running.get("current_model"),
                    "vectors": item["vectors"],
                    "records": item.get("records", 0),
                    "indexed": item.get("records_indexed", 0),
                    "withheld": item.get("records_withheld", 0),
                    "failed": item.get("records_failed", 0),
                    "left": item.get("records_left", 0),
                    "percent_indexed": item["percent_indexed"],
                    "stalled": stalled,
                    "error": None if error is None else shape.one_of(error, shape.ERRORS),
                    "jobs": dict(jobs),
                    "never_attempted": item["never_attempted"],
                }
            )
        model = None if live is None else live.get("model")
        return {
            "loaded": None if live is None else bool(live.get("loaded")),
            "model": None if model is None else shape.one_of(model, shape.MODELS),
            "indexes": indexes,
        }

    def deliveries(self, reader: Any) -> dict[str, Any]:
        from memoryking.adapters.store_reader import recent

        kinds: dict[str, list[tuple[bool, bool, bool, int, int, int]]] = {}
        for created, size, asked, diagnostics in reader.deliveries():
            try:
                told = json.loads(diagnostics or "{}")
                wanted = json.loads(asked or "{}")
                usage = told.get("usage") or {}
                kind = told.get("kind")
                if kind is None:
                    text = wanted.get("format") == "text"  # else a packet, as the hooks ask for
                    kind = "session_start" if "query" not in wanted else "brief"
                    kind += "_packet" if kind == "brief" and not text else ""
                nothing = told.get("status") == "no_relevant_memory"
                over = usage.get("budget_compliant") is False
                used = whole(usage.get("output_tokens"))
                budget = whole(usage.get("max_output_tokens"))
            except (ValueError, AttributeError, TypeError):
                kind, nothing, over, used, budget = shape.OTHER, False, False, 0, 0
            kinds.setdefault(shape.one_of(kind, shape.DELIVERY_KINDS), []).append(
                (recent(created), nothing, over, used, budget, size)
            )
        return {
            kind: {
                "total": len(items),
                "last_7_days": sum(i[0] for i in items),
                "nothing_relevant": sum(i[1] for i in items),
                "over_budget": sum(i[2] for i in items),
                "at_least_90_percent_of_budget": sum(
                    1 for i in items if i[4] and i[3] * 10 >= i[4] * 9
                ),
                "median_tokens": median(i[3] for i in items),
                "largest_tokens": max(i[3] for i in items),
                "median_budget": median(i[4] for i in items),
                "median_bytes": median(i[5] for i in items),
            }
            for kind, items in kinds.items()
        }

    def backups(self) -> dict[str, Any]:
        from memoryking.backups import existing

        if self.args.backup_dir is None:
            return {"scheduled": False, "complete": 0, "newest_age_hours": None}
        found = existing(self.args.backup_dir)
        age = int(time.time() * 1000) - found[-1][0] if found else None
        return {
            "scheduled": self.args.backup_every is not None,
            "complete": len(found),
            "newest_age_hours": None if age is None else max(0, age) // 3_600_000,
        }

    def checks(self) -> list[dict[str, Any]]:
        from memoryking.hook_check import host_findings

        args = self.args
        findings: list[tuple[str, str, str]] = []
        codes: dict[str, str] = {}
        if args.store is not None:
            ask = self.authority == "administrator"  # the daemon answers `status` to no other
            findings += self.doctor(
                args.store,
                args.control,
                args.socket,
                args.credential if ask else None,
                getattr(args, "embedding_model", None),
                args.backup_dir,
                args.backup_every,
                reranker_model=getattr(args, "reranker_model", None),
                codes=codes,
            )
        findings += host_findings(Path.home(), Path.cwd())
        return [
            {
                "check": shape.one_of(name.replace(" ", "_"), shape.CHECKS),
                "level": level,
                "error": shape.one_of(codes[name], shape.ERRORS)
                if name in codes and level != "ok"
                else None,
            }
            for level, name, _ in findings
        ]


# --- What needs no store ------------------------------------------------------------------


def versions() -> dict[str, Any]:
    from importlib import metadata

    found: dict[str, Any] = {
        "memoryking": shape.version(__version__),
        "python": ".".join(map(str, sys.version_info[:3])),
        "sqlite": shape.version(sqlite3.sqlite_version),
    }
    for name in ("onnxruntime", "numpy", "tokenizers", "tiktoken"):
        try:
            found[name] = shape.version(metadata.version(name))
        except metadata.PackageNotFoundError:
            found[name] = None
    return found


def system() -> dict[str, Any]:
    names = {"linux": "linux", "darwin": "macos", "win32": "windows"}
    machines = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}
    return {
        "system": names.get(sys.platform, shape.OTHER),
        "machine": machines.get(platform.machine().lower(), shape.OTHER),
        "wsl": sys.platform == "linux" and "microsoft" in platform.release().lower(),
        "container": Path("/.dockerenv").exists() or Path("/run/.containerenv").exists(),
    }


def service_version(store: Path) -> str | None:
    """The version the running service wrote beside its pid when it started, or None for one
    that wrote none (a release that did not say)."""
    try:
        record = json.loads((store / "daemon.json").read_text(encoding="utf-8"))
        if record["pid"] == daemon.read_pid(store):
            return shape.version(record["version"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def hosts() -> dict[str, Any]:
    """Each host's MemoryKing hooks and memory tools, and whether both use one store."""
    from memoryking import hook_check

    def one_store(bridge: list[str] | None, found: dict[str, Any], host: str) -> bool | None:
        lines = hook_check.codex_store(bridge, found, host)
        return None if not lines else not any(line.startswith("FAIL") for line in lines)

    def described(found: dict[str, Any], bridges: list[list[str]], host: str) -> dict[str, Any]:
        same = [one_store(bridge, found, host) for bridge in bridges]
        return {
            "hooks": sorted(found),
            "memory_tools": bool(bridges),
            "one_store": False if False in same else True if True in same else None,
        }

    home, cwd = Path.home(), Path.cwd()

    def hooks_in(paths: list[Path], read: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
        for path in paths:
            try:
                if path.is_file() and (found := read(path)):
                    return found
            except (OSError, ValueError, AttributeError, TypeError):
                continue
        return {}

    claude = hooks_in(
        [cwd / ".claude" / "settings.json", home / ".claude" / "settings.json"],
        hook_check.commands,
    )
    entries, _ = hook_check.claude_entries(hook_check.on_windows())
    codex_files, codex_config = hook_check.codex_places(cwd)
    grok_files, grok_configs = hook_check.grok_places(cwd)
    codex_bridge = hook_check.grok_bridge(codex_config)
    grok_bridge = next((b for p in grok_configs if (b := hook_check.grok_bridge(p))), None)
    return {
        "claude-code": described(
            claude, [hook_check.claude_bridge(entry) for entry in entries], "claude-code"
        ),
        "codex": described(
            hooks_in(codex_files, hook_check.commands),
            [codex_bridge] if codex_bridge else [],
            "codex",
        ),
        "grok-build": described(
            hooks_in(grok_files, hook_check.grok_hooks),
            [grok_bridge] if grok_bridge else [],
            "grok-build",
        ),
    }


def hook_runs(control: Path) -> dict[str, Any]:
    """The hooks' own log and the captures still waiting for a worker, as numbers."""
    from memoryking.adapters.store_reader import recent

    runs: dict[str, list[dict[str, Any]]] = {}
    background = unreadable = 0
    background_failures: Counter[str] = Counter()
    for line in hook_log.lines(control):
        kind = line.get("kind") if isinstance(line, dict) else None
        if not isinstance(kind, str) or kind not in shape.HOOKS:
            unreadable += 1
            continue
        if line.get("background") is True:
            background += 1
            if line.get("code") is not None:
                background_failures[shape.one_of(line["code"], shape.ERRORS)] += 1
            continue
        runs.setdefault(kind, []).append(line)
    waiting = retried = 0
    spool = control / hook_spool.DIRECTORY
    if spool.is_dir() and not spool.is_symlink():
        handle = platform_support.open_directory_nofollow(spool)
        try:
            for name in os.listdir(handle):
                if hook_spool.NAME.match(name):
                    waiting += 1
                    record = hook_spool._read(handle, name) or {}
                    retried += whole(record.get("tries")) > 0
        finally:
            os.close(handle)
    by_hook = {}
    for kind, items in runs.items():
        took = [whole(i.get("ms")) for i in items]
        failures = Counter(
            shape.one_of(i["code"], shape.ERRORS) for i in items if i.get("code") is not None
        )
        by_hook[kind] = {
            "total": len(items),
            "last_7_days": sum(recent(whole(i.get("at"))) for i in items),
            "failed": sum(failures.values()),
            "median_ms": median(took),
            "p90_ms": p90(took),
            "largest_ms": max(took),
            "median_output_chars": median(whole(i.get("chars")) for i in items),
            "failures": dict(failures),
        }
    return {
        "by_hook": by_hook,
        "in_background": background,
        "background_failures": dict(background_failures),
        "unreadable_lines": unreadable,
        "captures_waiting": waiting,
        "captures_retried": retried,
    }


LOG_LINE = re.compile(r"component=\w+ event=(\w+)(?:.*? error=(\w+))?")


def service_log(path: Path) -> dict[str, Any]:
    """How often the service's log tells of trouble, by event and by error name."""
    events: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    size = size_of(path)
    if size and not path.is_symlink():
        with path.open("rb") as stream:
            stream.seek(max(0, size - LOG_BYTES))
            for raw in stream.read(LOG_BYTES).decode("utf-8", errors="replace").splitlines():
                found = LOG_LINE.search(raw)
                if found is None or found.group(1) not in shape.LOG_EVENTS:
                    continue
                events[found.group(1)] += 1
                if found.group(2):
                    known = shape.ERRORS | shape.EXCEPTIONS
                    errors[shape.one_of(found.group(2), known)] += 1
    return {"bytes": size, "events": dict(events), "errors": dict(errors)}


# --- The command --------------------------------------------------------------------------


def summary(report: dict[str, Any]) -> str:
    """The report in a few lines, from the checked values only."""
    lines = [
        f"MemoryKing {report['versions']['memoryking']}, Python {report['versions']['python']}, "
        f"{report['platform']['system']}"
    ]
    set_up = [
        name + ("" if item["hooks"] else " (no hooks)") + ("" if item["memory_tools"] else " (no memory tools)")
        for name, item in (report["hosts"] or {}).items()
        if item["hooks"] or item["memory_tools"]
    ]  # fmt: skip
    lines.append("Hosts      " + (", ".join(set_up) or "none set up"))
    if report["service"]:
        lines.append("Service    " + ("running" if report["service"]["running"] else "not running"))
    if report["store"]:
        lines.append(
            f"Store      format {report['store']['format']} "
            f"(this version's is {report['store']['current_format']}), "
            f"{report['store']['database_bytes'] / 1_048_576:.1f} MiB"
        )
    if report["records"]:
        projects = (report["projects"] or {}).get("total", 0)
        lines.append(f"Records    {report['records']['total']:,} in {projects:,} project(s)")
    if report["word_index"]:
        lines.append(
            f"Word index {report['word_index']['state']}, {report['word_index']['records_left']:,} left"
        )
    if report["semantic"]:
        indexes = [i for i in report["semantic"]["indexes"] if i["enabled"]]
        left = sum(i["left"] for i in indexes)
        lines.append(f"Semantic   {len(indexes)} index(es) on, {left:,} records left")
    if report["hook_runs"]:
        runs = report["hook_runs"]["by_hook"].values()
        lines.append(
            f"Hooks      {sum(r['total'] for r in runs):,} runs in the log, "
            f"{sum(r['failed'] for r in runs):,} failed"
        )
    if report["doctor"] is not None:
        bad = [f"{d['check']} {d['level']}" for d in report["doctor"] if d["level"] != "ok"]
        lines.append("Doctor     " + (", ".join(bad) or "nothing found"))
    if report["authority"] == "credential":
        lines.append(
            "Counted    only what this credential may read; run it with the owner's profile for "
            "the whole store"
        )
    if report["not_reported"].get("authority") == platform_support.STORE_UNSUPPORTED:
        lines.append(
            "Counted    only what this side has; the store is on the other side (WSL2 or the "
            "container): run it there for the rest"
        )
    if report["not_reported"]:
        lines.append(
            "Left out   "
            + ", ".join(f"{name} ({why})" for name, why in report["not_reported"].items())
        )
    return "\n".join(lines)


def write(path: Path, text: str) -> None:
    """Write the report whole or not at all; only an earlier report is replaced."""
    if path.is_symlink() or path.exists():
        kept = False
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                kept = MARK.encode() in stream.read(200)
        if not kept:
            raise LocalError("report_output_exists")
    temporary = path.with_name(f".{MARK}-{secrets.token_hex(8)}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def run(args: Any, doctor: Callable[..., list[tuple[str, str, str]]]) -> int:
    """`memoryking report`. `doctor` is the command's own list of checks."""
    report = Report(args, doctor).build()
    write(args.output, json.dumps(report, indent=2) + "\n")
    print(summary(report))
    print(f"\nWrote {args.output.resolve()}")
    print(
        "It holds only numbers, yes or no, versions and MemoryKing's own codes: no stored text, "
        "names or paths. Nothing was sent; read it, then send it yourself if you want to."
    )
    return 0
