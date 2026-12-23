"""The records a note that was just saved repeats, or gives another value for (P14-6).

An agent that saves a note through the lean `remember` or `correct` tool, or the CLI's `capture`,
asks this (inspection action `repeats`) about the note it saved and gets the earlier records to
name in its reply. The rule that compares two notes is `domain/repeats.py`; this finds what to
compare and applies the reader's rights.

Whose eyes. It is a read by the principal that saved the note, with its own receipt: it needs
`read` on the project, starts from the saved record itself (which that principal must be able to
read: a held note, or one saved for other readers only, is answered with nothing), and takes
candidates with the filter of a briefing's search (project, position, readers, holds, deletion),
then the same checks once more before a text is read (`_visible`; a replaced record and one the
reader asked to have retired are left out). The searches are chosen from the note's own words
alone, so a record the reader may not read changes neither what is found nor what is said.

What is compared. Earlier records of the note's own project or user scope. Records the host hooks
wrote are neither checked nor named (`HOOK_SOURCES`): a conversation says everything the agent
then saves, so every note would repeat one, and no one would replace a transcript. Nor are
third-party texts (`domain.provenance`): what a page says is no note of this project's.

Bounds. The work stops after `BUDGET_MS`, looked at between the searches and before each record
is read, and says so (`checked`: `partial`); at most `PER_SEARCH` records, the shortest, are
read for each of at most nine searches of the word index. One search is not broken off, so a very
large store can overrun the bound by the length of one; the caller has a bound of its own
(`lean.earlier`). While the index is rebuilt after an upgrade only a byte for byte repeat is
looked for.

Not by meaning. Closeness of the installed model's vectors was tried as a third signal and left
out: at the median a repeat in other words was no closer than a note about something near (the
numbers are in `benchmarks/longhaul/results/2026-12-23-offline-saved-again-p14-6.md`)."""

from __future__ import annotations

from itertools import combinations
from typing import Any

from memoryking.adapters.corrections import Corrections
from memoryking.adapters.retrieval import Retrieval
from memoryking.application import lexical_index
from memoryking.application.store_core import StoreCore, Visibility
from memoryking.domain.local import LocalError, is_user_project
from memoryking.domain.provenance import is_third_party
from memoryking.domain.repeats import CHANGED, REPEAT, Note, compare, normal

BUDGET_MS = 150  # the longest the check works before it answers with what it has
PER_SEARCH = 60  # records read for one search, the shortest that match
SHOWN = 3  # records named at most
MAX_POSITION = 9_007_199_254_740_991
EXCERPT = 160  # characters of the older note's sentence that are shown
HOSTS = ("claude", "codex", "grok")
HOOK_SOURCES = tuple(
    source
    for host in HOSTS
    for source in (
        f"{host}-session",
        f"{host}-compact",
        f"{host}-tool",
        f"user-{host}",
        f"user-{host}-preference",
        f"user-{host}-accepted-preference",
    )
)


def _own(store: StoreCore, who: dict[str, Any], args: dict[str, Any], at: int) -> Any:
    """The saved record, when the caller may read it, in the project or its own user scope."""
    row = store.db.execute(
        "SELECT * FROM observations WHERE tenant=? AND id=?", (who["tenant"], args["observation"])
    ).fetchone()
    if (
        row is None
        or row["project"] not in (args["project"], store.user_scope(who, "read", at))
        or not store._visible(who, row, at)
    ):
        raise LocalError("unavailable")
    return row


def _skipped(source: str) -> bool:
    return source in HOOK_SOURCES or is_third_party(source)


def find(
    store: StoreCore,
    who: dict[str, Any],
    args: dict[str, Any],
    at: int,
) -> dict[str, Any]:
    """The earlier records to name, best first; runs inside the caller's transaction."""
    store.visibility = Visibility()  # holds and grants are asked once for all candidates
    try:
        return _find(store, who, args, at)
    finally:
        store.visibility = None


def _find(
    store: StoreCore,
    who: dict[str, Any],
    args: dict[str, Any],
    at: int,
) -> dict[str, Any]:
    db, tenant = store.db, who["tenant"]
    started = store.clock.monotonic_ms()

    def late() -> bool:
        return store.clock.monotonic_ms() - started > BUDGET_MS

    own = _own(store, who, args, at)
    project = own["project"]
    empty = {"items": [], "more": False, "recorded_ms": _recorded(db, own)}
    if _skipped(own["source"]):
        return {**empty, "checked": "not_checked"}
    note = Note(store.blobs.get(tenant, own["blob"]).decode())
    replaces = (
        db.execute(
            "SELECT 1 FROM supersessions WHERE tenant=? AND replacement=?", (tenant, own["id"])
        ).fetchone()
        is not None
    )
    scope = (tenant, project, own["position"] - 1, who["principal"])
    written = "o.source NOT IN (" + ",".join("?" for _ in HOOK_SOURCES) + ") AND "
    newest = " ORDER BY o.position DESC,o.id DESC LIMIT ?"
    # A note that states one fact is short, and in a long one a few common words meet by chance.
    shortest = " ORDER BY size,o.position DESC,o.id DESC LIMIT ?"
    checked = "complete"
    found: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    identical: set[str] = set()

    def look(ids: list[str]) -> bool:
        """Compare these records; False when the time is over."""
        fresh = [i for i in ids if i not in seen]
        seen.update(fresh)
        hidden, _ = Corrections(store).screen(who, fresh, MAX_POSITION, at)
        rows = store.observation_rows(tenant, [i for i in fresh if i not in hidden])
        for ident in fresh:
            row = rows.get(ident)
            if row is None or _skipped(row["source"]) or not store._visible(who, row, at):
                continue
            if late():
                return False
            text = store.blobs.get(tenant, row["blob"]).decode()
            verdict = compare(note, text)
            if verdict is None:
                continue
            whole = normal(text) == note.normal
            if replaces and whole and row["principal"] == who["principal"]:
                continue  # the agent saved this text, then saved it again to replace an older note
            if whole:
                identical.add(ident)
            found[ident] = _item(row, *verdict)
        return True

    same = db.execute(
        Retrieval.SCOPE + written + "o.blob=?" + newest,
        (*scope, *HOOK_SOURCES, own["blob"], SHOWN + 1),
    ).fetchall()
    in_time = look([r["id"] for r in same])
    if lexical_index.state(db, tenant)[0] != lexical_index.CURRENT:
        checked = "index_rebuilding"
    else:
        done: set[tuple[tuple[str, ...], int]] = set()
        for words, count in note.searches:
            if (tuple(words), count) in done or len(words) < count:
                continue
            done.add((tuple(words), count))
            if not in_time or late():
                in_time = False
                break
            rows = db.execute(
                Retrieval.MATCHED
                + written
                + "o.id=lexical.id AND lexical.tenant=? AND "
                + store.dialect.lexical_boolean()
                + shortest,
                (
                    *scope,
                    *HOOK_SOURCES,
                    tenant,
                    store.dialect.lexical_any([list(g) for g in combinations(words, count)]),
                    PER_SEARCH,
                ),
            ).fetchall()
            in_time = look([r["id"] for r in rows])
    if not in_time:
        checked = "partial"
    order = {CHANGED: 0, REPEAT: 1}
    items = sorted(
        found.values(),
        key=lambda i: (order[i["kind"]], i["id"] not in identical, -i["position"]),
    )
    return {**empty, "items": items[:SHOWN], "more": len(items) > SHOWN, "checked": checked}


def _recorded(db: Any, row: Any) -> int | None:
    event = db.execute(
        "SELECT at_ms FROM events WHERE tenant=? AND position=?", (row["tenant"], row["position"])
    ).fetchone()
    return None if event is None else int(event[0])


def _item(row: Any, kind: str, basis: str) -> dict[str, Any]:
    text = " ".join(basis.split())
    return {
        "id": row["id"],
        "kind": kind,
        "source": row["source"],
        "position": row["position"],
        "observed_at_ms": row["observed_at_ms"],
        "excerpt": text if len(text) <= EXCERPT else text[: EXCERPT - 1] + "\u2026",
        **({"scope": "user"} if is_user_project(row["project"]) else {}),
    }
