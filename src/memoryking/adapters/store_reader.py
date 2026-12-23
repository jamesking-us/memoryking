"""A store read without its service: read-only, and under the same authorization.

The service holds a store's ownership lock while it runs, and a store that is damaged or in an
older format cannot be opened by it at all. `StoreReader` opens the database read-only beside a
running service, or without one, writes nothing (no migration, no receipt, no anchor), and
decides who may read what with the service's own rules (`StoreCore._auth`). Only counts leave
it; it is what `memoryking report` counts with.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from memoryking.adapters.blobs import locate
from memoryking.adapters.local_files import Control
from memoryking.application import lexical_index
from memoryking.application.storage import SQLiteDialect
from memoryking.application.store_core import READABLE, StoreCore
from memoryking.domain.local import LocalError, SystemClock, is_user_project

WEEK_MS = 7 * 86_400_000


class StoreReader(StoreCore):
    """Counts of one store for the holder of one credential."""

    def __init__(self, root: Path, control: Path):
        self.root, self.control_path = root, control
        self.clock = SystemClock()
        self.dialect = SQLiteDialect()
        self.db = sqlite3.connect(f"file:{_quoted(root / 'store.sqlite')}?mode=ro", uri=True)
        self.db.row_factory = sqlite3.Row
        self.token = ""
        self.principal: str | None = None  # None: everything may be counted
        self.of = ""
        try:
            self.version = int(self.db.execute("PRAGMA user_version").fetchone()[0])
            meta = dict(self.db.execute("SELECT key,value FROM meta").fetchall())
            self.store_id, self.incarnation = meta["store"], meta["incarnation"]
        except Exception:
            self.db.close()
            raise

    def close(self) -> None:
        self.db.close()

    def authorize(self, token: str) -> bool:
        """Take the credential; True when it is an administrator's, and everything may be
        counted. Raises what the service would for a credential it refuses."""
        self.control = Control(self.control_path)
        at = self.clock.utc_ms()
        identity = self._decode(token, "credential")
        self.token, self.of = token, identity["tenant"]
        try:
            self._auth(token, "admin", "*", at)
            return True
        except LocalError as exc:
            if exc.code != "denied":
                raise
        if identity.get("generation", 0) != self._generation(self.of, identity["principal"]):
            raise LocalError("credential_replaced")
        self.principal = identity["principal"]
        return False

    def owner_without_control(self) -> None:
        """The owner's own credential file, when the control directory that would check it is
        damaged or the store's format is
        too old for the check: the only tenant the store has is the owner's."""
        tenants = self.db.execute("SELECT tenant FROM tenants").fetchall()
        if len(tenants) != 1:
            raise LocalError("denied")
        self.of = tenants[0][0]

    def readable_projects(self) -> list[str]:
        """The projects that hold records and that this credential may read."""
        found = [
            str(row[0])
            for row in self.db.execute(
                "SELECT DISTINCT project FROM observations WHERE tenant=? AND deleted=0", (self.of,)
            ).fetchall()
        ]
        if self.principal is None:
            return found
        at = self.clock.utc_ms()
        kept = []
        for project in found:
            try:
                self._auth(self.token, "read", project, at)
            except LocalError:
                continue
            kept.append(project)
        return kept

    def number(self, statement: str, *values: Any) -> int:
        return int(self.db.execute(statement, values).fetchone()[0] or 0)

    def records(self, project: str) -> Iterator[tuple[int | None, int, str, bool]]:
        """(bytes of text, when it was observed, source, whether it names its readers) of each
        record in the project that this credential may read. Never the text."""
        limit: tuple[Any, ...] = () if self.principal is None else (self.principal,)
        directory = self.root / "blobs" / self.of
        for row in self.db.execute(
            "SELECT o.blob,o.observed_at_ms,o.source,o.readers,(SELECT p.byte_count FROM "
            "projection_items p WHERE p.tenant=o.tenant AND p.observation=o.id) AS size "
            "FROM observations o WHERE o.tenant=? AND o.project=? AND o.deleted=0"
            + (READABLE if limit else ""),
            (self.of, project, *limit),
        ):
            size = row["size"]
            if size is None and row["blob"]:
                try:
                    size = locate(directory, row["blob"]).stat().st_size
                except OSError:
                    size = None
            yield (
                size,
                int(row["observed_at_ms"]),
                str(row["source"]),
                row["readers"] not in (None, "null"),
            )

    def grants_held(self) -> tuple[int, int, int]:
        """(principals, grants, grants that have expired)."""
        principals, grants = self.db.execute(
            "SELECT count(DISTINCT principal),count(*) FROM grants WHERE tenant=?", (self.of,)
        ).fetchone()
        expired = self.number(
            "SELECT count(*) FROM grants WHERE tenant=? AND expires IS NOT NULL AND expires<=?",
            self.of,
            self.clock.utc_ms(),
        )
        return int(principals), int(grants), expired

    def capacity(self) -> dict[str, dict[str, Any]]:
        return self._capacity(self.of)

    def word_index(self) -> dict[str, Any]:
        return lexical_index.describe(self.db, self.of)

    def position(self) -> int:
        return self.number("SELECT position FROM tenants WHERE tenant=?", self.of)

    def semantic(self) -> list[dict[str, Any]]:
        """Each semantic index with its fingerprint, its jobs by state and those never tried."""
        items: list[dict[str, Any]] = self._semantic(self.of, self.position())["partitions"]
        rows = self.db.execute(
            "SELECT project,fingerprint,generation FROM embedding_partitions "
            "WHERE tenant=? AND incarnation=? ORDER BY project,fingerprint",
            (self.of, self.incarnation),
        ).fetchall()
        for item, row in zip(items, rows, strict=True):
            key = (self.of, row["project"], row["fingerprint"], row["generation"])
            item["fingerprint"] = row["fingerprint"]
            item["jobs"] = dict(
                self.db.execute(
                    "SELECT state,count(*) FROM embedding_jobs WHERE tenant=? AND project=? "
                    "AND fingerprint=? AND generation=? GROUP BY state",
                    key,
                ).fetchall()
            )
            item["never_attempted"] = self.number(
                "SELECT count(*) FROM embedding_jobs WHERE tenant=? AND project=? AND "
                "fingerprint=? AND generation=? AND state='pending' AND attempts=0",
                *key,
            )
        return items

    def deliveries(self) -> Iterator[tuple[int, int, str | None, str | None]]:
        """(when, bytes, request, diagnostics) of each retained delivery: the credential's own,
        or everybody's for an administrator. The caller takes numbers and fixed words from the
        two JSON texts and drops them."""
        limit: tuple[Any, ...] = () if self.principal is None else (self.principal,)
        for row in self.db.execute(
            "SELECT created,length(body),request_json,diagnostics FROM rendered_artifacts "
            "WHERE tenant=? AND state='retained'" + (" AND principal=?" if limit else ""),
            (self.of, *limit),
        ):
            yield int(row[0]), int(row[1] or 0), row[2], row[3]

    def free_bytes(self) -> int:
        """Bytes in the database file that no longer hold anything."""
        return self.number("PRAGMA freelist_count") * self.number("PRAGMA page_size")


def _quoted(path: Path) -> str:
    from urllib.parse import quote

    return quote(str(path))


def user_scopes(projects: list[str]) -> int:
    return sum(is_user_project(project) for project in projects)


def recent(at_ms: int) -> bool:
    return int(time.time() * 1000) - at_ms < WEEK_MS
