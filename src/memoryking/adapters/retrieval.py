"""Local lexical compilation, immutable rendered artifacts and authorized inspection."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

from memoryking.adapters.corrections import Corrections
from memoryking.adapters.dense_search import claim_scores as dense_claim_scores
from memoryking.adapters.dense_search import search as dense_search
from memoryking.adapters.episodes import Episodes
from memoryking.adapters.knowledge_store import Knowledge
from memoryking.adapters.local_store import (
    ARTIFACT_BYTES_LIMIT,
    ARTIFACT_LIMIT,
    RETRY_MS,
    uid,
)
from memoryking.adapters.token_count import counter
from memoryking.application import lexical_index
from memoryking.application.retention import index_receipt
from memoryking.application.store_core import StoreCore, Visibility
from memoryking.contracts.canonical import canonical_bytes, canonical_hash
from memoryking.domain import telling
from memoryking.domain.anchors import KINDS as ANCHOR_KINDS
from memoryking.domain.anchors import anchors_in
from memoryking.domain.breadth import wants_breadth
from memoryking.domain.briefing import (
    COMPILER,
    CONFIGURATION,
    FURTHER,
    LEGACY_CONFIGURATION,
    MORE,
    NARROW,
    NEIGHBOUR_OF,
    TELL,
    budget_scope,
    counted,
    least_budget,
    pack,
    relevance,
    term_window,
    terms,
)
from memoryking.domain.briefing_dates import section_trace
from memoryking.domain.briefing_text import Page, render_brief, textualize
from memoryking.domain.duplicates import duplicate_clusters, family, holders, shape
from memoryking.domain.lexicon import (
    ASKING,
    QUERY_TERM_LIMIT,
    RESCUE_PASSAGES,
    STOP,
    Corpus,
    Scorer,
    Term,
    idf,
    index_text,
    query_terms,
    rescued,
    words_in,
)
from memoryking.domain.lexicon import K1 as BM25_K1
from memoryking.domain.lexicon import B as BM25_B
from memoryking.domain.local import Decision, LocalError, Released, is_user_project
from memoryking.domain.passages import EXCERPT_BYTES, further, split
from memoryking.domain.passages import excerpt as quote
from memoryking.domain.provenance import HOOK_PART, HOST_CAPTURE, USER_TURNS, is_third_party
from memoryking.domain.restatement import WINDOW as RESTATEMENT_WINDOW
from memoryking.domain.restatement import later_first
from memoryking.domain.selectors import bindings
from memoryking.domain.timeexpr import Understanding, in_ranges, resolve

# Salience: a bounded, documented nudge from use, never a rewrite of the record.
# How the lexical and semantic channels are combined; the receipt's rank stage names it.
# Chosen on the pooled LongMemEval oracle set against equal-weight reciprocal-rank fusion
# (`equal_channel_rrf60_v1`, still selectable); see docs/reference.md. A convex combination of
# the lexical score over the best lexical score and the similarity scaled over the semantic
# candidates, equal weights; ties break as before, so the order is deterministic.
DEFAULT_FUSION: dict[str, Any] = {
    "name": "convex_lex50_v1",
    "method": "convex",
    "lexical": 1,
    "dense": 1,
}
TEXT_EXCERPT_BYTES = 2500  # longest quote of one observation in a text briefing that names no count
FURTHER_COUNT = 3  # further passages of one long record a text briefing may quote (measured)
FURTHER_BYTES = 700  # longest of them
FURTHER_SHARE = 0.3  # share of the best passage's score from which another passage is quoted
TEXT_FIRST_BYTES = 600  # first allocation of a long record there, widened with what is left
BREADTH_FIRST_BYTES = 500  # the same for a question that asks for a count (see domain.breadth)
# A text briefing that names no count, over candidates of which at least this share (a quarter) are
# short records, halves the fused score of every record longer than LONG_RECORD_BYTES, except the
# best LONG_RECORD_KEEP of the list: a short statement whose score is more than half of a long
# record's is then ranked first. Where most candidates are long (whole sessions stored as one
# record, as the hooks store them) nothing is changed. Set by measurement (docs/reference.md,
# Context coverage).
LONG_RECORD_BYTES = 600
LONG_RECORD_SHARE_PPM = 500_000
LONG_RECORD_KEEP = 1
LONG_RECORD_SHORT_PPM = 250_000
NEIGHBOURS = 2  # turns on each side of a shown result that may fill what is left of a budget
RERANK_WINDOW = 16  # fused candidates the cross-encoder reorders
FILL_LIMIT = 32  # items a text briefing may hold when the caller names no count (the maximum)
TERM_ROWS = 4096  # matches of one query word read for candidate selection (newest first beyond it)
# Places among the 256 candidates kept for long records. A record of more than six passages is
# scored by its best passage (`lexicon.rescued`), but the candidate order only knows its whole
# length, so its place there understates it: the best of those the cut would leave out are
# candidates too.
LONG_PLACES = 32
LONG_INDEX_CHARS = 9000  # index text of about six passages (words and stems)
# Share of a record's score that is how much of the question its best single sentence holds; the
# rest is its word score over the whole text (or its best passage). The sentence counts twice
# the bag of words: on the development seeds of the long-history checks two thirds and three
# quarters did about equally well and half a little worse (see docs/design.md).
SENTENCE_SHARE_PPM = 666_667
SELECT_ROWS = 16384  # matches read for candidate selection in all, the rarest words first
# The relevance floor of a briefing that names no floor of its own: a word that at least this
# share of the records the reader may see hold (and at least GENERAL_MIN_RECORDS) is general, and
# a record that holds only general words of the query is not shown for it. In a project of a
# few hundred records a word missing from all of them says little (an everyday word such as
# "write" or "load" may simply not have come up), so a word is general only when more records
# hold it than a briefing takes as candidates; with 32 the floor set aside records that the
# long-history benchmark's careful queries needed (measured, see docs/design.md). The share is
# a sixth: at a fifth, "app" in 19 % of a store's notes let a question about its dark mode, never
# discussed, fill a page. Words that only shape a question ("so far") are not counted.
GENERAL_SHARE = 1 / 6
GENERAL_MIN_RECORDS = 256
# With semantic search on, a record passes the relevance floor by meaning when its similarity
# to the question is at least this (cosine, in millionths). Set above the closest record to any
# question about something never recorded on the synthetic store of short notes (0.72 with the
# default model), so a nearest neighbour never stands in for an answer; a lower similarity is
# no evidence that a record is about the question. A model whose similarities run lower is
# only stricter.
FLOOR_SIMILARITY_PPM = 750_000
INDEX_CHARS_PER_WORD = 12  # characters of index text per counted word, about (stems and stop words)
FOLD_WINDOW = 64  # ranked items compared for repeats (a comparison is quadratic)
HEAD_WINDOW = 64  # ranked items compared for near-identical statements
SIMILAR_AT = 0.6  # word overlap (Jaccard) from which two items count as the same statement
SIMILAR_CAP = 2  # near-identical statements that keep their rank before the rest follow
# Best matches that keep their rank whatever they repeat, in a text briefing that names neither
# count nor floor: a note that changes a value says nearly what the note it changes says. On the
# development seeds of the long-history checks 8 and 12 did about equally well, 0 and 4 worse.
LEAD_KEPT = 8
SPREAD_BAND = 0.7  # share of the best remaining score from which items count as near-equal
SPREAD_SHARE = 0.5  # share of an item's own words that is new from which it adds all it can
SPREAD_CROWD = 16  # near-equal items from which they count as a crowd to be spread
SPREAD_COMMON = 0.3  # words in more than this share of a large pool tell its items apart not at all
SPREAD_POOL = 24  # items from which a word counts as common to the pool
LABEL_PAGE = 4  # records on a page from which each says what it names
LABEL_NAMES = 3  # names a record's label holds at most
LABEL_CHARS = 48  # characters of one name in a label
SCORED = 8  # questions whose records' scores are kept for their next page
SCORED_RECORDS = 1024  # records of one such question from which it starts again
RERANK_TEXT_BYTES = 16384  # the reranker's per-text limit
SALIENCE_WEIGHT = (
    45_000  # a tenth of a typical full match (about 1/(K1+1) of the scale), in millionths
)
LEGACY_SALIENCE_WEIGHT = (
    100_000  # the same tenth, on the lexical-v1 scale where a full match is 1.0
)
SALIENCE_WINDOW_MS = 90 * 86_400_000  # deliveries older than this do not count
SALIENCE_HALF_LIFE_MS = 30 * 86_400_000  # use fades by half every thirty days
ARCHIVE_AFTER_MS = 180 * 86_400_000  # never-used records older than this rank last
ARCHIVAL_PENALTY = 4_000_000  # below any reachable score; archival stays searchable
# Time in the question: records whose time falls in a range the query names are raised by this
# share of the best score in the candidate list, so a date never beats a clearly better match
# on words but does decide between near-equal ones. A hard filter only on an explicit time_range.
TIME_BOOST_PPM = 250_000
# Deliveries that are not a briefing's citations: an atlas page depends on every node it shows,
# and a line search on every record a literal word matched, so neither says a record was used.
NOT_CITATIONS = frozenset({"atlas", "grep"})
VALIDATOR = Draft202012Validator(
    json.loads(Path(__file__).with_name("retrieval.schema.json").read_text(encoding="utf-8"))
)


class _Inference(Exception):
    """Control flow, never an error: the briefing needs a model's answer and must not wait for
    it inside the transaction. `execute` abandons the attempt (rolling back everything, nothing
    was persisted or released), runs `compute` with no gate and no store lock held, and starts a
    fresh attempt that finds the answer in its memo."""

    def __init__(self, key: tuple[Any, ...], compute: Callable[[], Any]):
        super().__init__("model inference outside the transaction")
        self.key, self.compute = key, compute


# Attempts that may wait for a model before it is run inside the transaction as before.
INFERENCE_ATTEMPTS = 3
# Whole-briefing retries after PostgreSQL picks this transaction as a deadlock victim.
DEADLOCK_ATTEMPTS = 3


MAX_MS = 9007199254740991


def search_text(query: str, understanding: Understanding | None) -> str:
    """The words to search: the query without its date expressions, unless nothing is left."""
    if understanding is not None and understanding.expressions:
        if terms(understanding.remaining):
            return understanding.remaining
    return query


def short_quote(
    full: str,
    parts: list[Any],
    passage_scores: list[int],
    scorer: Callable[[str], int],
    score: int,
    long_range: tuple[int, int],
    size: int = TEXT_FIRST_BYTES,
) -> dict[str, Any] | None:
    """The first `size` bytes of a long record's quote (its best passage), as a text and byte
    range, or None when the quote is no longer than that already."""
    passages = parts or split(full)
    scores = passage_scores
    if not parts:
        scores = [scorer(full[p.start : p.end]) for p in passages] if score else [0] * len(passages)
    first, last = quote(full, passages, scores, size)
    if (first, last) == long_range:
        return None
    start = len(full[:first].encode())
    return {
        "text": full[first:last],
        "excerpt_start_byte": start,
        "excerpt_end_byte": start + len(full[first:last].encode()),
    }


def further_quotes(
    full: str, parts: list[Any], passage_scores: list[int], long_range: tuple[int, int]
) -> list[dict[str, Any]]:
    """More quotes of a long record, each a text and byte range of its own: passages outside the
    long quote that match nearly as well as its best (see `passages.further`)."""
    quotes = []
    for first, last in further(
        full, parts, passage_scores, long_range, FURTHER_BYTES, FURTHER_COUNT, FURTHER_SHARE
    ):
        start = len(full[:first].encode())
        text = full[first:last]
        quotes.append(
            {
                "text": text,
                "excerpt_start_byte": start,
                "excerpt_end_byte": start + len(text.encode()),
            }
        )
    return sorted(quotes, key=lambda q: q["excerpt_start_byte"])


class Retrieval:
    def __init__(self, store: StoreCore):
        self.s, self.db, self.k = store, store.db, Knowledge(store)
        # Model answers computed outside the transaction for this call; None runs a model
        # inline (callers that are not `execute`, and the last attempt).
        self.models: dict[tuple[Any, ...], Any] | None = None
        if not hasattr(store, "retrieval_cache"):
            store.retrieval_cache = {}
        if not hasattr(store, "retrieval_scores"):
            store.retrieval_scores = {}

    def execute(self, credential: str, command: dict[str, Any]) -> Released:
        if len(canonical_bytes(command)) > 131072 or not VALIDATOR.is_valid(command):
            raise LocalError("invalid_request")
        if command["incarnation"] != self.s.incarnation:
            raise LocalError("history_changed")
        memo: dict[tuple[Any, ...], Any] = {}
        waited = deadlocks = 0
        while True:
            # The last attempt runs models inline, so the loop always ends in a release.
            self.models = memo if waited < INFERENCE_ATTEMPTS else None
            try:
                return self._execute(credential, command)
            except _Inference as need:
                waited += 1
                try:
                    memo[need.key] = need.compute()
                except LocalError as exc:
                    memo[need.key] = exc
            except Exception as exc:
                # A victim of PostgreSQL's deadlock detector wrote nothing and released nothing.
                if getattr(exc, "sqlstate", None) != "40P01" or deadlocks >= DEADLOCK_ATTEMPTS:
                    raise
                deadlocks += 1
            finally:
                self.models = None

    @contextmanager
    def _visibility(self) -> Iterator[None]:
        self.s.visibility = Visibility()
        try:
            yield
        finally:
            self.s.visibility = None

    def _execute(self, credential: str, command: dict[str, Any]) -> Released:
        action, args = command["action"], command["args"]
        access_id = uid("rcpt")
        # The memo lives inside the transaction (the store lock or the tenant gate is held),
        # so another request's briefing can never see this one's answers.
        with self.s.transaction() as decision, self._visibility():
            at = decision.evaluated_ms
            who = self.s._auth(credential, "read", args["project"], at)
            self._expire(at, who["tenant"])
            predecessor = None
            if action == "rerun":
                previous = self.db.execute(
                    "SELECT incarnation FROM rendered_artifacts WHERE tenant=? AND principal=? AND project=? AND id=?",
                    (who["tenant"], who["principal"], args["project"], args["predecessor"]),
                ).fetchone()
                if previous is None:
                    raise LocalError("replay_missing")
                if previous["incarnation"] != self.s.incarnation:
                    raise LocalError("history_changed")
                # Linking an owned tombstone does not read the expired/purged body.
                # All new inputs are explicit and undergo fresh eligibility below.
                predecessor = args["predecessor"]
                if args["brief"]["project"] != args["project"]:
                    raise LocalError("invalid_request")
                args = args["brief"]
                action = "brief"
            deps: list[dict[str, str]] = []
            if action in {"brief", "fetch", "atlas", "start", "grep"}:
                if action == "grep":
                    from memoryking.adapters.line_search import query as grep

                    raw, diag, deps = grep(self, who, args, decision, access_id)
                elif action == "start":
                    from memoryking.adapters.session_start import start

                    raw, diag, deps = start(self, who, args, decision, access_id)
                    raw, diag = self.textual(args, "brief", raw, diag)
                elif action == "atlas":
                    from memoryking.adapters.atlas import query

                    raw, diag, deps = query(self, who, args, decision, access_id)
                elif action == "brief":
                    raw, diag, deps = self._brief(who, args, decision, access_id)
                    raw, diag = self.textual(args, "brief", raw, diag)
                else:
                    raw, diag, deps = self._fetch(who, args, decision, access_id)
                diag["predecessor"] = predecessor
                self._retain(who, args, access_id, raw, diag, deps, at)
            elif action in {"replay", "receipt"}:
                row = self._artifact(who, args["project"], args["receipt"], at)
                deps = json.loads(row["dependencies"])
                if action == "replay":
                    raw = bytes(row["body"])
                else:
                    raw = canonical_bytes(
                        {
                            "receipt": row["id"],
                            "diagnostics": json.loads(row["diagnostics"]),
                            "rendered_hash": row["body_hash"],
                            "expires_ms": row["expires"],
                            "access_receipt": access_id,
                            "evaluated_ms": at,
                            "deadline_ms": decision.deadline_ms,
                            "replay": "available",
                        }
                    )
            else:
                raw = canonical_bytes(
                    {
                        "items": self.list_receipts(who, args["project"], at),
                        "access_receipt": access_id,
                    }
                )
            epochs = self.db.execute(
                "SELECT policy_epoch,purge_epoch FROM tenants WHERE tenant=?", (who["tenant"],)
            ).fetchone()
            self.db.execute(
                "INSERT INTO receipts(tenant,id,principal,incarnation,evaluated,deadline,policy_epoch,purge_epoch,response_hash,observation_ids) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    who["tenant"],
                    access_id,
                    who["principal"],
                    self.s.incarnation,
                    at,
                    decision.deadline_ms,
                    *epochs,
                    hashlib.sha256(raw).hexdigest(),
                    json.dumps([d["id"] for d in deps if d["kind"] == "observation"]),
                ),
            )
            index_receipt(self.db, who["tenant"], access_id)
            self.s.fault("after_validation")
        self.s._expose()
        return Released(raw, decision, self.s.clock, access_id)

    def _auto_dense(self, who: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        """Embed the query with the daemon's model when the project has a partition for it.

        Only when the caller sent no `dense` request: an explicit request, including an
        explicit vector, is never overridden. Without a model or a matching experimental
        partition the briefing stays lexical, exactly as before.
        """
        embedder = self.s.embedder
        self.lexical_only = None
        if "dense" in args:
            return args
        if embedder is None:
            self.lexical_only = "no_model_loaded"
            return args
        row = self.db.execute(
            "SELECT 1 FROM embedding_partitions WHERE tenant=? AND project=? AND fingerprint=? AND state='experimental' AND incarnation=?",
            (who["tenant"], args["project"], embedder.fingerprint, self.s.incarnation),
        ).fetchone()
        if row is None:
            self.lexical_only = "project_not_enabled"
            return args
        key = ("embed", embedder.fingerprint, args["query"])
        if self.models is not None and key not in self.models:
            raise _Inference(key, lambda: self._embed(embedder, args["query"]))
        vector = (
            self.models[key] if self.models is not None else self._embed(embedder, args["query"])
        )
        if vector is None:  # a model failure degrades to lexical retrieval, never a refusal
            self.lexical_only = "query_embedding_failed"
            return args
        return {
            **args,
            "dense": {
                "fingerprint": embedder.fingerprint,
                "query_hash": canonical_hash(args["query"]),
                "vector": vector,
                "origin": "service_model",
            },
        }

    @staticmethod
    def _embed(embedder: Any, query: str) -> list[int] | None:
        try:
            batch = (
                embedder.embed([query], kind="query")
                if getattr(embedder, "kinds", False)
                else embedder.embed([query])
            )
            return cast("list[int]", batch.vectors[0])
        except Exception:
            return None

    @staticmethod
    def renderer(args: dict[str, Any]) -> Callable[[dict[str, Any]], str] | None:
        """What the budget counts: the text the model reads when the caller asked for text."""
        if args.get("format") != "text":
            return None
        dates, page = Retrieval._dates(args), Page()
        return lambda packet: render_brief(packet, dates, page)[0]

    def textual(
        self, args: dict[str, Any], kind: str, raw: bytes, diag: dict[str, Any]
    ) -> tuple[bytes, dict[str, Any]]:
        """Render the packet as cited Markdown when the caller asked for text."""
        if args.get("format") != "text":
            return raw, diag
        count, _ = counter(args["tokenizer"])
        dates = self._dates(args)
        packet = json.loads(raw)
        envelope = textualize(packet, kind, count, dates)
        raw = canonical_bytes(envelope)
        added = section_trace(envelope["text"]) if dates and packet.get("mode") != "start" else None
        diag = {
            **diag,
            **({"dates_and_counts": added} if added else {}),
            "format": "text",
            "usage": {
                **diag.get("usage", {}),
                "output_tokens": envelope["usage"]["output_tokens"],
                "serialized_bytes": len(raw),
            },
        }
        return raw, diag

    def _make_room(self, who: dict[str, Any], incoming: int) -> int:
        """Evict the oldest retained artifacts at capacity, the caller's own first.

        Replay of an evicted receipt reports replay_expired. A caller looping on brief
        therefore consumes its own retention before anyone else's.
        """
        if incoming > ARTIFACT_BYTES_LIMIT:
            raise LocalError("retention_capacity")
        evicted = 0
        while True:
            count, size = self.db.execute(
                "SELECT count(*),coalesce(sum(length(body)),0) FROM rendered_artifacts WHERE tenant=? AND state='retained'",
                (who["tenant"],),
            ).fetchone()
            if count < ARTIFACT_LIMIT and size + incoming <= ARTIFACT_BYTES_LIMIT:
                return evicted
            oldest = (
                self.db.execute(
                    "SELECT id FROM rendered_artifacts WHERE tenant=? AND principal=? AND state='retained' ORDER BY created,id LIMIT 1",
                    (who["tenant"], who["principal"]),
                ).fetchone()
                or self.db.execute(
                    "SELECT id FROM rendered_artifacts WHERE tenant=? AND state='retained' ORDER BY created,id LIMIT 1",
                    (who["tenant"],),
                ).fetchone()
            )
            if oldest is None:
                raise LocalError("retention_capacity")
            self.db.execute(
                "UPDATE rendered_artifacts SET state='evicted',body=NULL,request_json=NULL,diagnostics=NULL,dependencies='[]' WHERE tenant=? AND id=?",
                (who["tenant"], oldest["id"]),
            )
            evicted += 1

    def _expire(self, at: int, tenant: str) -> None:
        # The tenant predicate lets the partial index over retained rows answer it.
        self.db.execute(
            "UPDATE rendered_artifacts SET state='expired',body=NULL,request_json=NULL,diagnostics=NULL,dependencies='[]' WHERE tenant=? AND state='retained' AND expires<=?",
            (tenant, at),
        )

    def _artifact(self, who: dict[str, Any], project: str, receipt: str, at: int) -> sqlite3.Row:
        row = self.db.execute(
            "SELECT * FROM rendered_artifacts WHERE tenant=? AND id=? AND principal=? AND project=?",
            (who["tenant"], receipt, who["principal"], project),
        ).fetchone()
        if row is None:
            raise LocalError("replay_missing")
        if row["incarnation"] != self.s.incarnation:
            raise LocalError("history_changed")
        if row["state"] == "purged":
            raise LocalError("replay_purged")
        if row["state"] in {"expired", "evicted"} or at >= row["expires"]:
            raise LocalError("replay_expired")
        if row["body"] is None or hashlib.sha256(row["body"]).hexdigest() != row["body_hash"]:
            raise LocalError("replay_integrity_failure")
        for dep in json.loads(row["dependencies"]):
            self._dependency(who, dep, at)
        return cast(sqlite3.Row, row)

    def _dependency(self, who: dict[str, Any], dep: dict[str, str], at: int) -> None:
        if dep["kind"] == "observation":
            row = self.db.execute(
                "SELECT * FROM observations WHERE tenant=? AND id=?", (who["tenant"], dep["id"])
            ).fetchone()
            if row is None or not self.s._visible(who, row, at):
                raise LocalError("replay_denied")
        elif dep["kind"] == "experience_record":
            from memoryking.adapters.experience_records import ExperienceRecords

            ExperienceRecords(self.s).verify_dependency(who, dep["id"], at)
        elif dep["kind"] == "procedure_activation":
            from memoryking.adapters.experience import Experience

            Experience(self.s).verify_dependency(who, dep["id"], at)
        elif dep["kind"] == "code_validation":
            from memoryking.adapters.repository_store import Repository

            Repository(self.s).verify_proof(who, dep["id"], at)
        elif dep["kind"] == "handoff_view":
            from memoryking.adapters.handoff import Handoff

            Handoff(self.s).verify_dependency(who, dep["id"], at)
        elif dep["kind"] == "checkpoint":
            row = self.db.execute(
                "SELECT * FROM checkpoints WHERE tenant=? AND id=?", (who["tenant"], dep["id"])
            ).fetchone()
            if (
                row is None
                or row["incarnation"] != self.s.incarnation
                or row["state"] != "available"
                or row["body"] is None
                or who["principal"] not in json.loads(row["readers"])
                or hashlib.sha256(row["body"].encode()).hexdigest() != row["body_hash"]
            ):
                raise LocalError("replay_denied")
            token = self.s._token("credential", tenant=who["tenant"], principal=who["principal"])
            self.s._subject_auth(token, "read", row["project"], at)
            for source in json.loads(row["dependencies"]):
                self._dependency(who, source, at)
        else:
            revision = self.k._revision(who["tenant"], dep["id"])
            if (
                not self.k._available(who, revision, at)
                or self.k._state(who["tenant"], dep["id"], 9007199254740991)[1]
            ):
                raise LocalError("replay_denied")

    def list_receipts(self, who: dict[str, Any], project: str, at: int) -> list[dict[str, Any]]:
        items = []
        for candidate in self.db.execute(
            "SELECT id FROM rendered_artifacts WHERE tenant=? AND principal=? AND project=? AND incarnation=? AND state='retained' AND expires>? ORDER BY created DESC,id DESC LIMIT 32",
            (who["tenant"], who["principal"], project, self.s.incarnation, at),
        ).fetchall():
            try:
                row = self._artifact(who, project, candidate["id"], at)
            except LocalError:
                continue
            diag = json.loads(row["diagnostics"])
            items.append(
                {
                    "receipt": row["id"],
                    "created_ms": row["created"],
                    "expires_ms": row["expires"],
                    "rendered_hash": row["body_hash"],
                    "status": diag["status"],
                    "usage": diag["usage"],
                    "cache": diag.get("cache", "not_applicable"),
                }
            )
        return items

    def citations(self, who: dict[str, Any], project: str, at: int) -> dict[str, int]:
        """How many of the caller's retained briefings, fetches and reruns depend on each record.

        Atlas pages depend on every node they show, so they are not citations. Only the
        caller's own artifacts count: a receipt is private to the principal that holds it.
        """
        counts: dict[str, int] = {}
        for row in self.db.execute(
            "SELECT diagnostics,dependencies FROM rendered_artifacts WHERE tenant=? AND principal=? AND project=? AND incarnation=? AND state='retained' AND expires>?",
            (who["tenant"], who["principal"], project, self.s.incarnation, at),
        ).fetchall():
            if json.loads(row["diagnostics"]).get("kind") in NOT_CITATIONS:
                continue
            for dep in json.loads(row["dependencies"]):
                counts[dep["id"]] = counts.get(dep["id"], 0) + 1
        return counts

    def list_citations(
        self, who: dict[str, Any], project: str, node: str, at: int
    ) -> list[dict[str, Any]]:
        """The caller's retained receipts that depend on one record, newest first.

        Each receipt is re-authorized exactly as `receipts` does, so a record whose
        evidence the caller may no longer read yields no receipt.
        """
        if not re.fullmatch(r"[A-Za-z0-9_.:|-]{1,256}", node):
            raise LocalError("invalid_request")
        items = []
        for candidate in self.db.execute(
            "SELECT id,diagnostics,dependencies FROM rendered_artifacts WHERE tenant=? AND principal=? AND project=? AND incarnation=? AND state='retained' AND expires>? ORDER BY created DESC,id DESC",
            (who["tenant"], who["principal"], project, self.s.incarnation, at),
        ).fetchall():
            if json.loads(candidate["diagnostics"]).get("kind") in NOT_CITATIONS:
                continue
            kinds = [d["kind"] for d in json.loads(candidate["dependencies"]) if d["id"] == node]
            if not kinds:
                continue
            try:
                row = self._artifact(who, project, candidate["id"], at)
            except LocalError:
                continue
            diag = json.loads(row["diagnostics"])
            items.append(
                {
                    "receipt": row["id"],
                    "created_ms": row["created"],
                    "expires_ms": row["expires"],
                    "rendered_hash": row["body_hash"],
                    "status": diag["status"],
                    "usage": diag["usage"],
                    "dependency_kind": kinds[0],
                    "format": diag.get("format", "json"),
                }
            )
            if len(items) >= 32:
                break
        return items

    def _retain(
        self,
        who: dict[str, Any],
        args: dict[str, Any],
        receipt: str,
        raw: bytes,
        diag: dict[str, Any],
        deps: list[dict[str, str]],
        at: int,
    ) -> None:
        self._make_room(who, len(raw))
        if len(canonical_bytes(diag)) > 65536:
            raise LocalError("diagnostic_limit")
        self.db.execute(
            "INSERT INTO rendered_artifacts(tenant,id,principal,project,incarnation,created,expires,state,body,body_hash,request_json,diagnostics,dependencies) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                who["tenant"],
                receipt,
                who["principal"],
                args["project"],
                self.s.incarnation,
                at,
                at + RETRY_MS,
                "retained",
                raw,
                hashlib.sha256(raw).hexdigest(),
                json.dumps(args),
                json.dumps(diag),
                json.dumps(deps),
            ),
        )

    def _base(
        self, args: dict[str, Any], decision: Decision, receipt: str, usage: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "version": 1,
            "status": "partial",
            "receipt": receipt,
            "incarnation": self.s.incarnation,
            "evaluated_ms": decision.evaluated_ms,
            "deadline_ms": decision.deadline_ms,
            "usage": {
                **usage,
                "max_output_tokens": args["max_output_tokens"],
                "budget_compliant": True,
                "provider_usage": "unknown",
            },
            "warnings": ["untrusted_evidence", "host_and_protocol_tokens_excluded"]
            + (["token_estimate_no_exact_guarantee"] if usage["counting"] != "exact" else []),
            "constraints": [],
            "conflicts": [],
            "guidance": [],
        }

    def _brief(
        self,
        who: dict[str, Any],
        args: dict[str, Any],
        decision: Decision,
        receipt: str,
        *,
        ranking_override: dict[str, Any] | None = None,
    ) -> tuple[bytes, dict[str, Any], list[dict[str, str]]]:
        at, tenant = decision.evaluated_ms, who["tenant"]
        start = self.s.clock.monotonic_ms()
        bindings(args["bindings"])
        count, usage = counter(args["tokenizer"])
        from memoryking.adapters.ranking import Ranking

        tenant_row = self.db.execute("SELECT * FROM tenants WHERE tenant=?", (tenant,)).fetchone()
        source = tenant_row["position"]
        lexical_current = lexical_index.state(self.db, tenant)[0] == lexical_index.CURRENT
        configuration = CONFIGURATION if lexical_current else LEGACY_CONFIGURATION
        if "as_of_ms" in args:
            # One instant stands for both clocks: the history frontier as it was then
            # (the last event recorded by that wall time) and the claim validity time.
            if "recorded_position" in args or "valid_ms" in args:
                raise LocalError("invalid_request")
            # Event times never decrease with position (the clock refuses to go back), so
            # the last event at or before the instant is the newest one the index finds.
            latest = self.db.execute(
                "SELECT position FROM events WHERE tenant=? AND at_ms<=? ORDER BY at_ms DESC,position DESC LIMIT 1",
                (tenant, args["as_of_ms"]),
            ).fetchone()
            frontier = 0 if latest is None else latest[0]
            args = {**args, "recorded_position": int(frontier), "valid_ms": args["as_of_ms"]}
        ranking: dict[str, Any] = (
            ranking_override
            if ranking_override is not None
            else {"state": "historical_override_disabled", "adjustments": {}}
            if "recorded_position" in args or "valid_ms" in args
            else Ranking(self.s).active(who, args["project"], at)
        )
        consistency = args.get("consistency", {})
        target_position = source
        if token := consistency.get("at_least_watermark"):
            target = self.s._decode(token, "watermark")
            if target["tenant"] != tenant:
                raise LocalError("denied")
            if target["position"] > source:
                raise LocalError("index_not_ready")
            target_position = target["position"]
        recorded = args.get("recorded_position", source)
        if recorded > source:
            raise LocalError("invalid_recorded_position")
        args = self._auto_dense(who, args)
        # Dates in the question, resolved against the briefing's reference instant.
        understanding = resolve(args["query"], args.get("as_of_ms", at))
        dense = dense_search(self.s, who, args, recorded, target_position)
        missing = [
            c
            for c in consistency.get("required_channels", ["lexical"])
            if c == "dense" and dense["availability"] != "ready"
        ]
        if missing and consistency.get("on_timeout", "error") != "partial":
            # A disabled channel cannot advance during a wait; fail without holding
            # the release gate or pretending an absent provider is merely indexed.
            raise LocalError("index_not_ready")
        scope: dict[str, Any] = {
            k: args[k]
            for k in ("project", "bindings", "task", "run", "valid_ms", "recorded_position")
            if k in args
        }
        mandatory = self.k.query(who, scope, at, constraints=True)
        if (
            args.get("freshness", "any") == "attested"
            and mandatory["status"] == "complete"
            and any(not item["attestations"] for item in mandatory["items"])
        ):
            mandatory = {"status": "blocked", "reason": "verification_unavailable", "items": []}
        policy_finished = self.s.clock.monotonic_ms()
        base = self._base(args, decision, receipt, usage)
        base.update(
            objective=args["query"],
            coverage={
                "lexical": "ready",
                "dense": dense["availability"],
                "optional": "uncalibrated",
                "required_missing": missing,
            },
            snapshot={
                "source_position": source,
                "recorded_position": recorded,
                "valid_ms": args.get("valid_ms", at),
                **({"as_of_ms": args["as_of_ms"]} if "as_of_ms" in args else {}),
            },
        )
        diag: dict[str, Any] = {
            "configuration": configuration,
            "compiler": COMPILER,
            "selector_version": "1",
            "store": self.s.store_id,
            "incarnation": self.s.incarnation,
            "actor": who["principal"],
            "project": args["project"],
            "source_position": source,
            "source_watermark": self.s._token("watermark", tenant=tenant, position=source),
            "channel_frontiers": {
                "lexical": {"position": source, "configuration": configuration},
                "dense": {key: value for key, value in dense.items() if key != "scores"},
            },
            "policy_epoch": tenant_row["policy_epoch"],
            "purge_epoch": tenant_row["purge_epoch"],
            "corpus_generation": source,
            "constraint_generation": mandatory.get("constraint_generation"),
            "evaluated_ms": at,
            "deadline_ms": decision.deadline_ms,
            "valid_ms": args.get("valid_ms", at),
            "recorded_position": recorded,
            **({"as_of_ms": args["as_of_ms"]} if "as_of_ms" in args else {}),
            "repository_validation": "exact_snapshot_for_declared_code_dependencies",
            "model_fingerprints": [dense["fingerprint"]] if "fingerprint" in dense else [],
            "scope_assumptions": ["local_default_workspace"],
            "cache": "not_used",
            "trace": [],
        }
        if term_window(search_text(args["query"], understanding))[1]:
            # Long queries are searched on their leading terms; the cut is disclosed.
            diag["query_terms_truncated"] = QUERY_TERM_LIMIT
        groups: list[list[dict[str, Any]]] = []
        behind: dict[str, list[str]] = {}
        drafted: list[list[dict[str, Any]]] = []
        contiguous = False
        paging: dict[str, Any] | None = None
        if mandatory["status"] != "complete":
            base.update(status="blocked", reason=mandatory["reason"])
            if mandatory.get("unbound_fields"):
                base["unbound_fields"] = mandatory["unbound_fields"]
            # Only explicitly authorized conflicts are ever present in this result.
            if mandatory["reason"] == "unresolved_conflict":
                base["constraints"] = [self._claim(i) for i in mandatory["items"]]
                base["conflicts"] = mandatory.get("conflicts", [])
        else:
            base["constraints"] = [self._claim(i) for i in mandatory["items"]]
            knowledge = self.k.query(who, scope, at, constraints=False)
            from memoryking.adapters.experience import Experience

            if "recorded_position" not in args and "valid_ms" not in args:
                procedures = Experience(self.s).query(who, scope, at)
                knowledge["items"].extend(procedures["items"])
                if procedures["status"] != "complete":
                    base["warnings"].append("procedure_guidance_withheld")
                    knowledge["status"] = "blocked"
                    knowledge["reason"] = procedures.get("reason", "procedure_guidance_withheld")
            else:
                base["warnings"].append("procedures_require_current_query")
            if args.get("freshness", "any") == "attested":
                original = knowledge["items"]
                knowledge["items"] = [i for i in original if i["attestations"]]
                if len(knowledge["items"]) != len(original):
                    knowledge["status"] = "blocked"
                    knowledge["reason"] = "verification_unavailable"
            eligibility_finished = self.s.clock.monotonic_ms()
            groups, trace, cache, behind = self._candidates(
                who,
                args,
                knowledge,
                source,
                recorded,
                at,
                dense,
                ranking,
                evaluation=ranking_override is not None,
                lexical_current=lexical_current,
                configuration=configuration,
                understanding=understanding,
            )
            if (
                "recorded_position" not in args
                and "valid_ms" not in args
                and args.get("freshness", "any") != "attested"
            ):
                # Off unless an admin turned the project's tier on; then unreviewed drafts
                # follow the accepted guidance in a section of their own.
                from memoryking.adapters.unreviewed import Unreviewed

                drafted = Unreviewed(self.s).groups(who, args, at, recorded)
                if drafted:
                    groups = [*groups, *drafted]
                    base["warnings"].append("unreviewed_drafts_included")
            for stage in trace:
                if stage.get("stage") == "rerank_v1" and "model" in stage:
                    diag["model_fingerprints"].append(stage["model"])
                if stage.get("stage") == "paging":
                    # More records matched than this page holds (or this is a later page): the
                    # packet says how many matched and where this page starts. A text page is
                    # packed from the top without gaps, so what the budget cuts is where the
                    # next page begins. When the window of newest candidates was full, more
                    # matched than were compared: the count is a floor and says so.
                    paging = stage
                    own = sum(
                        1
                        for g in groups
                        if not (
                            len(g) == 1
                            and g[0].get("selection_reason") in {"neighbouring_turn", FURTHER}
                        )
                    )
                    more = stage["matched"] > stage["offset"] + own
                    contiguous = more and args.get("format") == "text"
                    if more or stage["offset"]:
                        base["page"] = {"matched": stage["matched"], "offset": stage["offset"]}
                        if any(t.get("candidate_limit_reached") for t in trace):
                            base["page"]["at_least"] = True
            diag.update(
                trace=[
                    {
                        "stage": "authorization_and_policy",
                        "duration_ms": max(0, policy_finished - start),
                    },
                    {
                        "stage": "claim_eligibility",
                        "duration_ms": max(0, eligibility_finished - policy_finished),
                    },
                    *trace,
                    {
                        "stage": "optional_search_expand_rank",
                        "duration_ms": max(0, self.s.clock.monotonic_ms() - eligibility_finished),
                    },
                ],
                cache=cache,
            )
            if knowledge["status"] != "complete":
                base["warnings"].append("optional_eligibility_incomplete")
            floored = next((t for t in trace if "relevance_floor" in t), None)
            if (
                # Under the relevance floor only a record that holds a word no visible record
                # holds, or one close in meaning, passes, so a full window of which none passed
                # means none could; a semantic neighbour below the floor does not count. With
                # semantic search asked for, only a ready index answers so: one still being
                # built may hold the record.
                (
                    not floored["passed_relevance_floor"]
                    and (
                        "dense" not in args or any(t.get("availability") == "ready" for t in trace)
                    )
                    if floored is not None
                    else not any(t.get("visible_candidates", 0) for t in trace)
                    and not any(t.get("candidate_limit_reached", False) for t in trace)
                    and "dense" not in args
                )
                and not base["constraints"]
                and knowledge["status"] == "complete"
                and not missing
                and not drafted
            ):
                base["status"] = "no_relevant_memory"
                base["coverage"]["optional"] = (
                    "no_particular_overlap"
                    if any("relevance_floor" in t for t in trace)
                    else "no_literal_overlap"
                )
                unrecorded = next(
                    (t["unrecorded_words"] for t in trace if t.get("unrecorded_words")), None
                )
                if unrecorded:
                    # The words no readable record holds, so the reader can ask again in
                    # other words when the subject was recorded differently.
                    base["coverage"]["unrecorded_words"] = unrecorded
            else:
                # Literal overlap is useful evidence, not a held-out task-coverage calibration.
                base["status"] = "partial"
                base["warnings"].append("optional_coverage_uncalibrated")
            if knowledge.get("conflicts"):
                base["warnings"].append("optional_conflict_possible")
            if any(t.get("candidate_limit_reached", False) for t in trace):
                base["warnings"].append("optional_candidate_limit")
        render = self.renderer(args)
        raw, used, selected, omitted = pack(
            base, groups, count, args["max_output_tokens"], render, contiguous
        )
        if (
            paging is not None
            and not contiguous
            and args.get("format") == "text"
            and "optional_group_budget" in omitted
        ):
            # The budget cut a page that was the whole list: pack again from the top without
            # gaps, so the text can say where the records it left out begin.
            base["page"] = {"matched": paging["matched"], "offset": paging["offset"]}
            if any(t.get("candidate_limit_reached") for t in trace):
                base["page"]["at_least"] = True
            raw, used, selected, omitted = pack(
                base, groups, count, args["max_output_tokens"], render, True
            )
        output = json.loads(raw)
        rendered_items = output["constraints"] + selected
        deps = self._dependencies(rendered_items)
        for item in rendered_items:
            # Records an item stands for (duplicates, older versions, cited evidence) are
            # still what the briefing depends on: a purge of any of them retires it.
            for reference in behind.get(item["reference"], []):
                if {"kind": "observation", "id": reference} not in deps:
                    deps.append({"kind": "observation", "id": reference})
        deps.sort(key=lambda d: (d["kind"], d["id"]))
        if ranking["state"] == "experimental":
            deps.append({"kind": "experience_record", "id": ranking["configuration"]})
        diag["ranking_experiment"] = {
            key: value for key, value in ranking.items() if key != "adjustments"
        }
        diag.update(
            status=output["status"],
            minimum_required_tokens=output.get("minimum_required_tokens"),
            budget_count_scope=budget_scope(output),
            usage={**output["usage"], "output_tokens": used, "serialized_bytes": len(raw)},
            coverage=output["coverage"],
            selected=[
                {
                    "reference": i["reference"],
                    "authority": i["authority"],
                    "reason": i["selection_reason"],
                    "score_ppm": i.get("lexical_score_ppm"),
                }
                for i in rendered_items
            ],
            omissions=sorted(set(omitted)),
            duration_ms=max(0, self.s.clock.monotonic_ms() - start),
        )
        return raw, diag, deps

    def _claim(self, item: dict[str, Any]) -> dict[str, Any]:
        body = item["body"]
        return {
            "reference": item["revision"],
            "authority": item["authority"],
            "family": item["family"],
            "text": body["text"],
            "selector": body["selector"],
            "valid_start": body["valid_start"],
            "valid_end": body["valid_end"],
            "task": body["task"],
            "run": body["run"],
            "applicability": item["applicability"],
            "code_validation": item.get("code_validation", []),
            "issuer_authority": body["authority"],
            "effect": body["effect"],
            "rule_key": body["rule_key"],
            "rule_value": body["rule_value"],
            "evidence": body["evidence"],
            "assurance": "reviewed_not_code_verified",
            "attestations": item["attestations"],
            "selection_reason": "mandatory_registry"
            if body["kind"] == "constraint"
            else "literal_overlap",
            "conflicts": [],
            **({"scope": "user"} if is_user_project(item.get("project", "")) else {}),
            **(
                {
                    "procedure": body["procedure"],
                    "activation": item["activation"],
                    "procedure_family_version": item["family_version"],
                    "execution_privileges": False,
                }
                if body["kind"] == "procedure"
                else {}
            ),
        }

    # What a reader may see of the project's observations, as conditions on `o`.
    VISIBLE = (
        "o.tenant=? AND o.project=? AND o.deleted=0 "
        "AND o.position<=? AND (o.readers='null' OR EXISTS(SELECT 1 FROM json_each(o.readers) WHERE value=?)) "
        "AND NOT EXISTS(SELECT 1 FROM observation_holds h WHERE h.tenant=o.tenant AND h.id=o.id AND h.state='held') AND "
    )
    SCOPE = "SELECT o.id,o.position FROM observations o WHERE " + VISIBLE
    # The same, for the records the full-text index matches, with the length of each one's
    # index text (an estimate of its length in words for the candidate order). The index is
    # read first and each match looked up by key.
    MATCHED = (
        "SELECT o.id,o.position,length(lexical.text) AS size FROM lexical CROSS JOIN observations o WHERE "
        + VISIBLE
    )
    # How many records the reader may see hold a word, and how many there are.
    COUNTED = "SELECT count(*) FROM lexical CROSS JOIN observations o WHERE " + VISIBLE
    READABLE = "SELECT count(*) FROM observations o WHERE " + VISIBLE

    @staticmethod
    def _dates(args: dict[str, Any]) -> bool:
        """Whether a text briefing carries the section of dates and counts (`domain.briefing_dates`).
        Only when the request asks for it (`dates_and_counts: "on"`): a comparison with a reader
        showed no gain from it, so a briefing is without it by default. Never for a named count,
        which is the caller's own list, and not for the JSON form."""
        return (
            args.get("format") == "text"
            and args.get("top_k") is None
            and args.get("dates_and_counts") == "on"
        )

    @staticmethod
    def _breadth(args: dict[str, Any]) -> bool:
        """Whether this is a text briefing, with no count named, for a question that asks for a
        count or a total (see `domain.breadth`)."""
        return (
            args.get("format") == "text"
            and args.get("top_k") is None
            and wants_breadth(args["query"])
        )

    @staticmethod
    def _lower_long(
        ranked: list[tuple[int, str, list[dict[str, Any]]]],
    ) -> tuple[list[tuple[int, str, list[dict[str, Any]]]], int, int]:
        """The list with the fused score of each observation of more than `LONG_RECORD_BYTES`,
        except the best `LONG_RECORD_KEEP` of the list, taken to `LONG_RECORD_SHARE_PPM` of itself
        (half): a short statement whose score is more than half of a long record's then comes
        before it. Also how many were lowered and the share of the candidates that are short
        records, in millionths. Only a list in which at least `LONG_RECORD_SHORT_PPM` of the
        candidates are short is changed.

        A long record, such as a long answer of an assistant, matches a question by its topic
        and tends to stand above the short statements that hold the facts a count or an ordering
        needs, which then fall beyond what a budget holds. When most candidates are long there are
        no such statements to put first, and the same factor on nearly every record would only
        raise the best one. The order is only changed here: nothing is dropped, an accepted claim
        and a short record keep their score, and the first record of the list keeps its place, so
        the one long record that answers a question stays first."""
        short = sum(
            1
            for _, _, g in ranked
            if len(g) == 1
            and g[0]["authority"] == "observed_episode"
            and g[0].get("source_bytes", 0) <= LONG_RECORD_BYTES
        )
        share = short * 1_000_000 // len(ranked) if ranked else 0
        if share < LONG_RECORD_SHORT_PPM:
            return ranked, 0, share
        lowered = 0
        out = ranked[:LONG_RECORD_KEEP]
        for score, reference, group in ranked[LONG_RECORD_KEEP:]:
            if (
                len(group) == 1
                and group[0]["authority"] == "observed_episode"
                and group[0].get("source_bytes", 0) > LONG_RECORD_BYTES
            ):
                score = score * LONG_RECORD_SHARE_PPM // 1_000_000
                lowered += 1
            out.append((score, reference, group))
        return out, lowered, share

    @staticmethod
    def tier_sizes(count: int) -> list[int]:
        """How many of the rarest terms each conjunction of the tiered selection keeps: all
        of them, then fewer.

        The first few steps drop one term at a time (the most common goes first); later
        steps halve, so a long query costs a bounded number of searches."""
        if count <= 0:
            return []
        sizes = list(range(count, max(count - 4, 0), -1))
        size = count - 4
        while size > 1:
            size = (size + 1) // 2
            sizes.append(size)
        if sizes[-1] != 1:
            sizes.append(1)
        return list(dict.fromkeys(sizes))

    @staticmethod
    def _when(args: dict[str, Any]) -> tuple[str, tuple[int, ...]]:
        """The SQL clause (and its parameters) for an explicit `time_range`, else nothing."""
        window = args.get("time_range")
        if not window:
            return "", ()
        return "o.observed_at_ms>=? AND o.observed_at_ms<=? AND ", (
            window.get("from_ms", 0),
            window.get("to_ms", MAX_MS),
        )

    @staticmethod
    def _time_boost(
        understanding: Understanding | None,
        window: dict[str, int] | None,
        ranked: list[tuple[int, str, list[dict[str, Any]]]],
        observed: dict[str, int],
        rank_key: Any,
    ) -> tuple[dict[str, Any], list[tuple[int, str, list[dict[str, Any]]]]]:
        """Raise matches whose time is in a range the question names (never filters).

        An observation counts by its observed time; a claim by its validity interval, and only
        when that interval has a bound (an open-ended claim is in no particular time)."""
        trace: dict[str, Any] = {"stage": "time_v1", "language": "en"}
        if window:
            trace["explicit_range"] = {
                "from_ms": window.get("from_ms", 0),
                "to_ms": window.get("to_ms", MAX_MS),
                "filter": "hard",
            }
        if understanding is None or not understanding.expressions:
            trace["state"] = "no_time_in_query"
            return trace, ranked
        trace.update(understanding.trace())
        ranges = understanding.ranges
        top = max((score for score, _, _ in ranked), default=0)
        bonus = top * TIME_BOOST_PPM // 1_000_000
        boosted = 0
        rescored = []
        for score, reference, group in ranked:
            hit = False
            for entry in group:
                if entry.get("authority") == "observed_episode":
                    when = observed.get(reference)
                    hit = hit or (when is not None and in_ranges(ranges, when, when))
                elif entry.get("valid_start") is not None or entry.get("valid_end") is not None:
                    hit = hit or in_ranges(ranges, entry["valid_start"], entry["valid_end"])
            if hit and score > 0:
                for entry in group:
                    entry["in_time_range"] = True
                score += bonus
                boosted += 1
            rescored.append((score, reference, group))
        trace.update(state="applied", boost_ppm_of_best=TIME_BOOST_PPM, boosted=boosted)
        return trace, sorted(rescored, key=rank_key)

    def _select(
        self,
        who: dict[str, Any],
        args: dict[str, Any],
        recorded: int,
        qterms: list[Term],
        corpus: Corpus,
        anchors: list[str],
    ) -> tuple[list[str], dict[str, Any]]:
        """Candidate observations by informativeness, not recency.

        Exact anchors first. Then the records that hold the most of the query's weight (the
        sum of the inverse document frequencies of the query words each holds), read from
        the whole store, the newest first among equals; with `match` all, the records that
        hold every word, newest first. The result names the query words no record the
        reader may see holds (`unmatched`), for the relevance floor. A briefing that names
        its own floor (`min_score_ppm`) gets the cheaper tiered selection
        (`_tiers`). Every search carries the full authorization filter (tenant, project, not deleted,
        recorded position, readers, not held) before its limit, so a reader never competes
        with, or is crowded out by, records they cannot read."""
        tenant, project = who["tenant"], args["project"]
        when, bounds = self._when(args)
        when, bounds = self._named(args, tenant, when, bounds)
        scope = (tenant, project, recorded, who["principal"], *bounds)
        chosen: dict[str, int] = {}
        every = args.get("match") == "all"
        if anchors and not every:
            hits: dict[str, int] = {}
            position: dict[str, int] = {}
            for anchor in anchors:
                for row in self.db.execute(
                    self.SCOPE
                    + when
                    + "o.id IN(SELECT id FROM anchors WHERE tenant=? AND anchor=?) ORDER BY o.position DESC,o.id DESC LIMIT 257",
                    (*scope, tenant, anchor),
                ).fetchall():
                    hits[row["id"]] = hits.get(row["id"], 0) + 1
                    position[row["id"]] = row["position"]
            for found in sorted(hits, key=lambda i: (-hits[i], -position[i], i))[:128]:
                chosen[found] = position[found]
        # Rarest first; a term no document holds (frequency zero) goes last.
        ordered = sorted(
            qterms, key=lambda t: (corpus.frequency(t.key) == 0, corpus.frequency(t.key), t.key)
        )
        if args.get("min_score_ppm") and not every:
            return self._tiers(ordered, chosen, scope, when, tenant, len(qterms))
        if every:
            # Every word or no record: the one search that holds all the terms, newest first.
            expression = self.s.dialect.lexical_expression([t.alternatives() for t in ordered])
            for row in self.db.execute(
                self.SCOPE
                + when
                + "o.id IN(SELECT id FROM lexical WHERE tenant=? AND "
                + self.s.dialect.lexical_boolean()
                + ") ORDER BY o.position DESC,o.id DESC LIMIT ?",
                (*scope, tenant, expression, 257 + len(chosen)),
            ).fetchall():
                chosen.setdefault(row["id"], row["position"])
            ids = list(chosen)
            ids = ids[:256] + (ids[256:257] if len(ids) > 256 else [])
            return ids, {"searches": 1, "terms": len(qterms)}
        # Candidates from the whole store, by how much of the query each record holds: every
        # record that holds a word of the query counts the word's weight (its inverse document
        # frequency, as one occurrence counts in BM25 for a record of its length), and the
        # records that hold the most weight become candidates, the newest first among equals. Each word's matches are read whole up to TERM_ROWS (beyond that,
        # its newest), the rarest words first, up to SELECT_ROWS in all; a word that common
        # weighs little. A newest-first window per search step left an older record that holds
        # the query's rarer words out whenever a common word's newest matches filled the pool.
        weight: dict[str, float] = {}
        latest: dict[str, int] = {}
        norm: dict[str, float] = {}
        sizes: dict[str, int] = {}
        unmatched: list[str] = []
        held: dict[str, int] = {}  # records the reader may see that hold each word
        uncounted: list[Term] = []  # words whose matches were not all read
        average = corpus.tokens / corpus.documents if corpus.documents and corpus.tokens else 0.0

        def held_once(size: int) -> float:
            """What one occurrence of a word counts in a record of `size` index characters,
            as BM25 counts it (`domain.lexicon.score`): a long record holds more of the
            query's words by its length alone, so each counts for less there."""
            if average <= 0:
                return 1.0
            length = 1.0 - BM25_B + BM25_B * (size / INDEX_CHARS_PER_WORD) / average
            return (BM25_K1 + 1.0) / (1.0 + BM25_K1 * length)

        read = ran = windowed = skipped = 0
        for term in ordered:
            room = min(TERM_ROWS, SELECT_ROWS - read)
            if room <= 0:
                skipped += 1
                uncounted.append(term)
                continue
            expression = self.s.dialect.lexical_expression([term.alternatives()])
            ran += 1
            rows = self.db.execute(
                self.MATCHED
                + when
                + "o.id=lexical.id AND lexical.tenant=? AND "
                + self.s.dialect.lexical_boolean()
                + " ORDER BY o.position DESC,o.id DESC LIMIT ?",
                (*scope, tenant, expression, room + 1),
            ).fetchall()
            if len(rows) > room:
                windowed += 1
                uncounted.append(term)
                rows = rows[:room]
            read += len(rows)
            share = idf(corpus, term.key)
            if not ASKING.issuperset(term.words):
                held[term.key] = len(rows)
                if not rows:
                    unmatched.append(term.key)
            for row in rows:
                if row["id"] not in latest:
                    latest[row["id"]] = row["position"]
                    sizes[row["id"]] = int(row["size"] or 0)
                    norm[row["id"]] = held_once(sizes[row["id"]])
                weight[row["id"]] = weight.get(row["id"], 0.0) + share * norm[row["id"]]
        best = [
            i
            for i in sorted(weight, key=lambda i: (-round(weight[i], 9), -latest[i], i))
            if i not in chosen
        ]
        head = max(0, 256 - LONG_PLACES - len(chosen))
        long = [i for i in best[head:] if sizes[i] > LONG_INDEX_CHARS][:LONG_PLACES]
        for found in [*best[:head], *long, *best[head:]]:
            if len(chosen) > 256:
                break
            chosen.setdefault(found, latest[found])
        ids = list(chosen)
        ids = ids[:256] + (ids[256:257] if len(ids) > 256 else [])
        return ids, {
            "searches": ran,
            "terms": len(qterms),
            "matched_records": len(weight),
            "rows_read": read,
            "terms_windowed": windowed,
            "terms_skipped": skipped,
            "unmatched": sorted(unmatched),
            "general": self._general(
                unmatched,
                held,
                [t for t in uncounted if not ASKING.issuperset(t.words)],
                scope,
                when,
            ),
        }

    def _readable_corpus(
        self,
        who: dict[str, Any],
        project: str,
        user: str | None,
        qterms: list[Term],
        corpus: Corpus,
    ) -> Corpus:
        """The project's statistics with the query words that only records hidden from this
        reader hold counted as held by none. Scores are given to the reader, and a word's
        presence in the project changes them, so without this a score would tell whether a
        record the reader may not see holds a word."""
        frequencies = {}
        for term in qterms:
            count = corpus.frequency(term.key)
            if count:
                expression = self.s.dialect.lexical_expression([term.alternatives()])
                if not any(
                    self.db.execute(
                        self.MATCHED
                        + "o.id=lexical.id AND lexical.tenant=? AND "
                        + self.s.dialect.lexical_boolean()
                        + " LIMIT 1",
                        (who["tenant"], scope, MAX_MS, who["principal"], who["tenant"], expression),
                    ).fetchone()
                    for scope in dict.fromkeys([project, *([user] if user else [])])
                ):
                    count = 0
            frequencies[term.key] = count
        return Corpus(corpus.documents, corpus.tokens, frequencies)

    def _general(
        self,
        unmatched: list[str],
        held: dict[str, int],
        uncounted: list[Term],
        scope: tuple[Any, ...],
        when: str,
    ) -> bool:
        """Whether some word of the query is in no record the reader may see and every other
        word is general: held by at least GENERAL_SHARE of the records the reader may see, and
        by at least GENERAL_MIN_RECORDS of them. Every number is counted under the reader's
        authorization (and the time asked for), never taken from the project's statistics, so
        records hidden from the reader neither set the floor nor lift it. Words that only shape
        the question (`lexicon.ASKING`) are left out on both sides. The counts are only
        made when the words read so far leave the question open. Never where the reader may
        see no record at all: nothing is there to hold back, and an empty store's answer is
        the plain one."""
        if not unmatched:
            return False
        readable = int(self.db.execute(self.READABLE + when + "1=1", scope).fetchone()[0])
        if not readable:
            return False
        partly = {term.key for term in uncounted}
        counts = {key: n for key, n in held.items() if key not in partly}
        if any(0 < n < GENERAL_MIN_RECORDS for n in counts.values()):
            return False
        for term in uncounted:
            counts[term.key] = int(
                self.db.execute(
                    self.COUNTED
                    + when
                    + "o.id=lexical.id AND lexical.tenant=? AND "
                    + self.s.dialect.lexical_boolean(),
                    (*scope, scope[0], self.s.dialect.lexical_expression([term.alternatives()])),
                ).fetchone()[0]
            )
        general = max(GENERAL_SHARE * readable, GENERAL_MIN_RECORDS)
        return all(n >= general for key, n in counts.items() if key not in unmatched)

    def _tiers(
        self,
        ordered: list[Term],
        chosen: dict[str, int],
        scope: tuple[Any, ...],
        when: str,
        tenant: str,
        terms: int,
    ) -> tuple[list[str], dict[str, Any]]:
        """The tiered selection, for a briefing that names its own floor (`min_score_ppm`, as
        the prompt hook does): the records holding every query term, then all but the most
        common one, and so on down to the rarest alone, then the other terms one at a time
        from rare to common, the newest first within a step, until 256 are chosen. It is
        cheaper than reading the whole store: on long histories the whole-store selection
        made each page of the prompt hook 0.1 to 0.2 seconds slower, which its 1.5-second
        deadline cannot spare."""
        searches = [ordered[:n] for n in self.tier_sizes(len(ordered))]
        searches += [[term] for term in ordered[1:7]]
        ran = 0
        for group in searches:
            if len(chosen) > 256:
                break
            expression = self.s.dialect.lexical_expression([t.alternatives() for t in group])
            ran += 1
            for row in self.db.execute(
                self.SCOPE
                + when
                + "o.id IN(SELECT id FROM lexical WHERE tenant=? AND "
                + self.s.dialect.lexical_boolean()
                + ") ORDER BY o.position DESC,o.id DESC LIMIT ?",
                (*scope, tenant, expression, 257 + len(chosen)),
            ).fetchall():
                chosen.setdefault(row["id"], row["position"])
        ids = list(chosen)
        ids = ids[:256] + (ids[256:257] if len(ids) > 256 else [])
        return ids, {"rule": "informative_tiers_v1", "searches": ran, "terms": terms}

    @staticmethod
    def _floor(
        args: dict[str, Any], qterms: list[Term], selection: dict[str, Any]
    ) -> list[Term] | None:
        """The words of the relevance floor, or None where no floor applies.

        The floor applies when some word of the query is in no record the reader may see
        (`unmatched`, from the candidate search) and every other word is general (`_general`).
        A word most records hold says little about what one is about, so such a question is
        about something never recorded, and a record passes only if it holds one of the
        unmatched words (a reviewed claim can) or, with semantic search on, is at least
        FLOOR_SIMILARITY_PPM similar to the question. It applies to a briefing that names no
        floor of its own (`min_score_ppm`, which the prompt hook names) and asks no exact match
        or file."""
        if (
            not selection.get("general")
            or args.get("min_score_ppm")
            or args.get("match") == "all"
            or args.get("file")
        ):
            return None
        unmatched = set(selection["unmatched"])
        return [t for t in qterms if t.key in unmatched] or None

    @staticmethod
    def _named(
        args: dict[str, Any], tenant: str, when: str, bounds: tuple[int, ...]
    ) -> tuple[str, tuple[Any, ...]]:
        """`when` and its parameters with the caller's `file` added: only observations that name
        that file, symbol or ticket exactly (the anchors found when the record was captured)."""
        name = args.get("file")
        if not name:
            return when, bounds
        return (
            when + "o.id IN(SELECT id FROM anchors WHERE tenant=? AND anchor=?) AND ",
            (*bounds, tenant, name),
        )

    def _legacy_select(
        self,
        who: dict[str, Any],
        args: dict[str, Any],
        recorded: int,
        query: list[str],
        anchors: list[str],
    ) -> list[str]:
        """The pre-lexical-v2 selection, kept for a store whose index is not rebuilt yet."""
        tenant = who["tenant"]
        when, bounds = self._when(args)
        when, bounds = self._named(args, tenant, when, bounds)
        scope = (tenant, args["project"], recorded, who["principal"], *bounds)
        coverage: dict[str, int] = {}
        position: dict[str, int] = {}
        limited = False
        for term in query:
            rows = self.db.execute(
                self.SCOPE
                + when
                + "o.id IN(SELECT id FROM lexical WHERE tenant=? AND "
                + self.s.dialect.lexical_match()
                + ") ORDER BY o.position DESC,o.id DESC LIMIT 257",
                (*scope, tenant, '"' + term.replace('"', '""') + '"'),
            ).fetchall()
            limited = limited or len(rows) > 256
            for row in rows:
                coverage[row["id"]] = coverage.get(row["id"], 0) + 1
                position[row["id"]] = row["position"]
        # An anchor in the query gets its own newest-first window and counts double.
        for anchor in anchors:
            rows = self.db.execute(
                self.SCOPE
                + when
                + "o.id IN(SELECT id FROM anchors WHERE tenant=? AND anchor=?) ORDER BY o.position DESC,o.id DESC LIMIT 257",
                (*scope, tenant, anchor),
            ).fetchall()
            limited = limited or len(rows) > 256
            for row in rows:
                coverage[row["id"]] = coverage.get(row["id"], 0) + 2
                position[row["id"]] = row["position"]
        ordered = sorted(coverage, key=lambda i: (-coverage[i], -position[i], i))
        return ordered[:256] + (ordered[256:257] if limited or len(ordered) > 256 else [])

    def _candidates(
        self,
        who: dict[str, Any],
        args: dict[str, Any],
        knowledge: dict[str, Any],
        source: int,
        recorded: int,
        at: int,
        dense: dict[str, Any],
        ranking: dict[str, Any],
        *,
        evaluation: bool = False,
        lexical_current: bool = False,
        configuration: str = LEGACY_CONFIGURATION,
        understanding: Understanding | None = None,
    ) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]], str, dict[str, list[str]]]:
        tenant = who["tenant"]
        # Date words are not search words: "last week" must not look for "week".
        words = search_text(args["query"], understanding)
        query = terms(words)
        qterms = query_terms(words) if lexical_current else []
        window = args.get("time_range")
        if window:
            span = [(window.get("from_ms", 0), window.get("to_ms", MAX_MS))]
            knowledge = {
                **knowledge,
                "items": [
                    i
                    for i in knowledge["items"]
                    if in_ranges(span, i["body"]["valid_start"], i["body"]["valid_end"])
                ],
            }
        anchors = anchors_in(args["query"])[:16]
        candidates = knowledge["items"]
        # Term weights come from whole-project statistics (not what this reader may see) and
        # only ever shape order and scores; no count is copied into a packet or trace, and a
        # word that no record the reader may see holds weighs as a word nobody wrote. A
        # historical view uses today's statistics, which the trace says.
        corpus = (
            lexical_index.corpus(self.db, tenant, args["project"], [t.key for t in qterms])
            if qterms
            else Corpus()
        )

        # The principal's own scope, when it acts for a user: matching observations from it
        # join the project's, labelled, and the cached selection depends on which scope it is.
        user = self.s.user_scope(who, "read", at)
        corpus = self._readable_corpus(who, args["project"], user, qterms, corpus)

        scores_of = Scorer(qterms, corpus)

        def scorer(text: str) -> int:
            return scores_of.score(text) if lexical_current else relevance(query, text)

        def ranked_score(text: str, value: int) -> int:
            """A record's score for the order: its word score `value` and how much of the
            question its best sentence holds, SENTENCE_SHARE_PPM of the latter. A briefing that
            names its own floor keeps the word score alone, the scale its floor was set on (and
            its time)."""
            if not value or not lexical_current or args.get("min_score_ppm"):
                return value
            sentence = scores_of.sentence(text)
            return max(1, value + (sentence - value) * SENTENCE_SHARE_PPM // 1_000_000)

        every = args.get("match") == "all"
        named = args.get("file")

        def holds_all(text: str) -> bool:
            """Whether the text holds every word of the query (as the search reads words)."""
            if qterms:
                have = set(index_text(text).split())
                return all(any(a in have for a in t.alternatives()) for t in qterms)
            have = set(re.findall(r"[^\W_]+", text.casefold()))
            return all(q in have for q in query)

        def asked(text: str) -> bool:
            """Whether a claim's text meets what the caller required (`match`, `file`)."""
            return (not every or holds_all(text)) and (
                not named or named.casefold() in text.casefold()
            )

        key = canonical_hash(
            {
                "tenant": who["tenant"],
                "principal": who["principal"],
                "store": self.s.store_id,
                "incarnation": self.s.incarnation,
                "generation": source,
                "configuration": configuration,
                "compiler": COMPILER,
                "request": args,
                "user_scope": user,
                "eligible": [[i["revision"], i.get("body_hash")] for i in candidates],
            }
        )
        cache = self.s.retrieval_cache
        entry = cache.get(key)
        hit = entry is not None and at < entry["expires"]
        selection: dict[str, Any] = {}
        if hit and entry is not None:
            ids = entry["ids"]
            selection = entry.get("selection", {})
        else:
            ids = []
            if query and args.get("freshness", "any") != "attested":
                if lexical_current:
                    ids, selection = self._select(who, args, recorded, qterms, corpus, anchors)
                else:
                    ids = self._legacy_select(who, args, recorded, query, anchors)
                if user is not None and user != args["project"]:
                    mine = {**args, "project": user}
                    if lexical_current:
                        extra, theirs = self._select(who, mine, recorded, qterms, corpus, anchors)
                        # a word the user scope holds is not missing
                        missing = set(selection.get("unmatched", []))
                        both = missing & set(theirs.get("unmatched", []))
                        selection["unmatched"] = sorted(both)
                        # ... and one only it holds is not general either
                        selection["general"] = bool(selection.get("general")) and both == missing
                    else:
                        extra = self._legacy_select(who, mine, recorded, query, anchors)
                    ids = list(dict.fromkeys([*ids, *extra]))
            if len(cache) >= 64:
                cache.pop(next(iter(cache)))
            cache[key] = {"expires": at + 60000, "ids": ids, "selection": selection}
        floor = (
            self._floor(args, qterms, selection)
            if lexical_current and "unmatched" in selection
            else None
        )
        floor_on = floor is not None

        def close(similarity: int | None) -> bool:
            """Whether a record passes the relevance floor by meaning: its similarity to the
            question (semantic search) is at least FLOOR_SIMILARITY_PPM. Without the floor
            every semantic neighbour may be ranked, as before."""
            return similarity is not None and (not floor_on or similarity >= FLOOR_SIMILARITY_PPM)

        def relevant(text: str) -> bool:
            """The relevance floor: whether the text holds a word of the query that no record
            the reader may see holds (a reviewed claim can). When the floor applies, the
            query's other words are general, so a question about something never recorded
            finds nothing rather than records that share only its general words."""
            if floor is None:
                return True
            have = set(index_text(text).split())
            return any(any(a in have for a in t.alternatives()) for t in floor)

        anchor_sets: dict[str, set[str]] = {}
        if anchors and ids:
            for row in self.db.execute(
                "SELECT id,anchor FROM anchors WHERE tenant=? AND id IN ("
                + ",".join("?" for _ in ids)
                + ")",
                (who["tenant"], *ids),
            ).fetchall():
                anchor_sets.setdefault(row["id"], set()).add(row["anchor"])
        by_id = {i["revision"]: i for i in candidates}
        adjacency: dict[str, set[str]] = {i: set() for i in by_id}
        for left, right in knowledge.get("conflicts", []):
            if left in by_id and right in by_id:
                adjacency[left].add(right)
                adjacency[right].add(left)
        unresolved: set[str] = set()
        conflict_work = 0
        # Resolve registered endpoints directly, including those with no query
        # similarity. Invisible disagreement cannot be silently presented as a
        # single uncontested claim. A generic incomplete marker reveals no peer.
        for revision in by_id:
            if by_id[revision]["body"]["kind"] == "procedure":
                continue  # The procedure registry already resolved all active peers.
            edges = self.db.execute(
                "SELECT left_revision,right_revision FROM conflicts WHERE tenant=? AND position<=? AND (left_revision=? OR right_revision=?) LIMIT 257",
                (who["tenant"], recorded, revision, revision),
            ).fetchall()
            if len(edges) > 256:
                unresolved.add(revision)
                continue
            for edge in edges:
                peer = edge[1] if edge[0] == revision else edge[0]
                if peer in by_id:
                    continue  # Applicability-qualified visible edges already resolved above.
                other = self.k._revision(who["tenant"], peer)
                lifecycle, quarantine = self.k._state(who["tenant"], peer, recorded)
                if lifecycle != "accepted":
                    continue
                if other["body"] is None:
                    unresolved.add(revision)
                    continue
                body = json.loads(other["body"])
                if any(body[k] is not None and body[k] != args.get(k) for k in ("task", "run")):
                    continue
                conflict_work += len(args["bindings"]) * (
                    sum(len(c["all_of"]) for c in body["selector"]["any_of"])
                    + 128
                    * self.db.execute(
                        "SELECT count(*) FROM replacements WHERE tenant=? AND predecessor=? AND position<=?",
                        (who["tenant"], peer, recorded),
                    ).fetchone()[0]
                )
                if conflict_work > 65536:
                    unresolved.add(revision)
                    continue
                if any(
                    self.k._eligible(other, body, b, args.get("valid_ms", at), recorded, who, at)
                    != "false"
                    for b in args["bindings"]
                ):
                    unresolved.add(revision)
        # Registered same-family disagreement must be expanded independent of rank.
        # The live evaluator supplies applicability-qualified edges; suppressed or
        # unavailable endpoints never become text or counts in this trace.
        ranked: list[tuple[int, str, list[dict[str, Any]]]] = []
        # Equal scores order by authority (accepted knowledge before unreviewed
        # observations), then newest recorded first, then the reference for determinism.
        tie: dict[str, tuple[Any, ...]] = {}
        visited: set[str] = set()
        claim_dense: dict[str, int] = {}
        if "dense" in args and by_id:
            claim_dense = dense_claim_scores(
                self.s, who, args, list(by_id), len(args["dense"]["vector"])
            )
        below_floor = 0
        for key_id, item in by_id.items():
            if not asked(item["body"]["text"]):
                continue
            if not close(claim_dense.get(key_id)) and not relevant(item["body"]["text"]):
                below_floor += 1
                continue
            score = scorer(item["body"]["text"])
            if (not score and key_id not in claim_dense) or key_id in visited:
                continue
            group_ids, pending = set(), [key_id]
            while pending:
                current = pending.pop()
                if current not in group_ids:
                    group_ids.add(current)
                    pending.extend(adjacency[current] - group_ids)
            visited |= group_ids
            group = []
            for revision in self._newest_revision_first(by_id, group_ids):
                claim = self._claim(by_id[revision])
                claim_text = by_id[revision]["body"]["text"]
                claim["lexical_score_ppm"] = ranked_score(claim_text, scorer(claim_text))
                claim["conflicts"] = sorted(adjacency[revision])
                claim["conflict_resolution"] = (
                    "incomplete" if group_ids & unresolved else "complete"
                )
                if revision in claim_dense:
                    claim["dense_score_ppm"] = claim_dense[revision]
                if revision != key_id:
                    claim["selection_reason"] = "conflict_expansion"
                elif not claim["lexical_score_ppm"]:
                    claim["selection_reason"] = "semantic_similarity"
                group.append(claim)
            score = max(claim["lexical_score_ppm"] for claim in group)
            lead = min(group_ids)
            tie[lead] = (0, -max(by_id[i].get("created_position", 0) for i in group_ids), lead)
            ranked.append((score, lead, group))
        dense_scores = dense["scores"]
        positions: dict[str, int] = {}
        families: dict[str, tuple[str, str, str]] = {}
        observed: dict[str, int] = {}
        # Corrections: a record with a visible replacement, or one this reader asked to have
        # retired, is left out; one someone else asked to retire is marked (see corrections.py).
        # A caller that asked for every word or a named file gets records the search itself
        # found for that; a semantic neighbour that nothing required is not one of them.
        pool = ids[:256] if every or named else [*ids[:256], *dense_scores]
        corrected, retiring = Corrections(self.s).screen(
            who, list(dict.fromkeys(pool)), recorded, at
        )
        considered = [o for o in dict.fromkeys(pool) if o not in corrected]
        rows = self.s.observation_rows(who["tenant"], considered)
        # A text briefing that names no count is limited by its budget, so it quotes a long
        # observation more briefly and holds more of them.
        quoted = (
            TEXT_EXCERPT_BYTES
            if args.get("format") == "text" and args.get("top_k") is None
            else EXCERPT_BYTES
        )
        # A question that asks for a count is answered by many short statements: a long record
        # is first quoted more briefly still.
        first_bytes = BREADTH_FIRST_BYTES if self._breadth(args) else TEXT_FIRST_BYTES

        def measured(full: str, long: bool) -> tuple[int, list[Any], list[int]]:
            """A text's score for the order, its passages when it is `long`, and their scores.

            Only a long observation is read as passages: to quote the one that answers, and
            (lexical-v2 rescue) to score a long capture by its best passage when that beats
            the whole, which length normalisation would otherwise bury."""
            parts = split(full) if long else []
            passage_scores = [0] * len(parts)
            if parts and lexical_current:
                passage_scores = scores_of.read(full, [full[p.start : p.end] for p in parts])
                score = rescued(scorer(full), passage_scores)
            else:
                score = scorer(full)
                if parts and score:
                    passage_scores = [scorer(full[p.start : p.end]) for p in parts]
            return ranked_score(full, score), parts, passage_scores

        known = (
            self._scored(
                qterms,
                corpus,
                [
                    *(who["tenant"], who["principal"], args["project"], user),
                    *(quoted, bool(args.get("min_score_ppm"))),
                ],
            )
            if lexical_current
            else {}
        )
        for observation in considered:
            row = rows.get(observation)
            if row is None or not self.s._visible(who, row, at):
                continue
            if window and not (
                window.get("from_ms", 0) <= row["observed_at_ms"] <= window.get("to_ms", MAX_MS)
            ):
                continue
            observed[observation] = row["observed_at_ms"]
            positions[observation] = row["position"]
            families[observation] = family(row["principal"], row["source"], row["source_event"])
            tie[observation] = (1, 0, -row["position"], observation)
            raw = self._blob(row)
            # A whole atomic excerpt has attribution and bounds; never a paraphrase.
            full = raw.decode()
            if every and not holds_all(full):
                continue
            kept = known.get(observation)
            if kept is None or kept[0] != row["revision"]:
                kept = known[observation] = (row["revision"], *measured(full, len(raw) > quoted))
            _, score, parts, passage_scores = kept
            anchor_hits = 0
            if anchors:
                # Exact overlap of the query's anchors with the record's, in millionths. It is
                # one more kind of evidence beside the words, so the two combine (one minus the
                # chance that neither is right) instead of the larger replacing the other: a
                # question that names a file still finds every record naming it, and the words
                # of the question order them, where taking the larger gave every such record the
                # same score. Records that still tie (every anchor matched) go by their word
                # score, then recency.
                anchor_hits = sum(1 for a in anchors if a in anchor_sets.get(observation, ()))
                exact = anchor_hits * 1000000 // len(anchors)
                tie[observation] = (1, -score, -row["position"], observation)
                score = exact + score * (1000000 - exact) // 1000000
                if anchor_hits and parts:
                    # An anchor hit steers the quote to the passage that names it.
                    folded = [full[p.start : p.end].casefold() for p in parts]
                    passage_scores = [
                        max(
                            value,
                            sum(1 for a in anchors if a.casefold() in text)
                            * 1000000
                            // len(anchors),
                        )
                        for value, text in zip(passage_scores, folded, strict=True)
                    ]
            if not close(dense_scores.get(observation)) and not anchor_hits and not relevant(full):
                below_floor += 1
                continue
            first, last = quote(full, parts, passage_scores, quoted) if parts else (0, len(full))
            excerpt_text = full[first:last]
            offset = len(full[:first].encode())
            if score or observation in dense_scores:
                short: dict[str, Any] = {}
                if (
                    quoted == TEXT_EXCERPT_BYTES
                    and TEXT_FIRST_BYTES
                    and len(raw) > TEXT_FIRST_BYTES
                ):
                    # The short form of the quote: a first allocation that lets the packer hold
                    # more records, widened to the long form with what the budget leaves. It is
                    # made only for a record the packer takes short.
                    short = {
                        NARROW: partial(
                            short_quote,
                            full,
                            parts,
                            passage_scores,
                            scorer,
                            score,
                            (first, last),
                            first_bytes,
                        )
                    }
                if (
                    quoted == TEXT_EXCERPT_BYTES
                    and len(parts) > RESCUE_PASSAGES
                    and any(passage_scores)
                ):
                    # Other passages that match, quoted beside it when the budget has room.
                    short[MORE] = partial(
                        further_quotes, full, parts, passage_scores, (first, last)
                    )
                if lexical_current:
                    origin = str(row["source"])
                    short[TELL] = telling.Told(
                        full,
                        scores_of.shares,
                        bool(HOST_CAPTURE.match(origin) or USER_TURNS.match(origin)),
                    )
                ranked.append(
                    (
                        score,
                        observation,
                        [
                            {
                                "reference": observation,
                                "authority": "observed_episode",
                                "text": excerpt_text,
                                "actor": row["principal"],
                                "source": row["source"],
                                "observed_at_ms": row["observed_at_ms"],
                                "assurance": "actor_reported",
                                "selection_reason": "anchor_match"
                                if anchor_hits
                                else "literal_overlap"
                                if score
                                else "semantic_similarity",
                                "lexical_score_ppm": score,
                                **(
                                    {"retirement_requested": True}
                                    if observation in retiring
                                    else {}
                                ),
                                **(
                                    {"dense_score_ppm": dense_scores[observation]}
                                    if observation in dense_scores
                                    else {}
                                ),
                                "excerpt_start_byte": offset,
                                "excerpt_end_byte": offset + len(excerpt_text.encode()),
                                "source_bytes": len(raw),
                                "content_hash": row["blob"],
                                **({"scope": "user"} if is_user_project(row["project"]) else {}),
                                **short,
                            }
                        ],
                    )
                )
        rank_key = lambda item: (-item[0], tie.get(item[1], (2, 0, item[1])))  # noqa: E731
        ranked.sort(key=rank_key)
        fusion = getattr(self.s, "fusion", None) or DEFAULT_FUSION
        if "dense" in args:
            # Similarity never changes authority, policy completeness or registered
            # conflict expansion; it only orders what is already eligible.
            dense_all = dict(dense_scores)
            for _, reference, group in ranked:
                best = max((c.get("dense_score_ppm", 0) for c in group), default=0)
                if reference not in dense_all and best:
                    dense_all[reference] = best
            dense_order = {
                reference: rank
                for rank, reference in enumerate(
                    sorted(dense_all, key=lambda r: (-dense_all[r], r)), 1
                )
            }
            lexical_order = {
                reference: rank
                for rank, (_, reference, _) in enumerate(
                    (item for item in ranked if item[0] > 0), 1
                )
            }
            top_lexical = max((item[0] for item in ranked), default=0) or 1
            d_low, d_high = min(dense_all.values(), default=0), max(dense_all.values(), default=0)
            spread = (d_high - d_low) or 1
            lexical_weight, dense_weight = fusion["lexical"], fusion["dense"]

            def fused(score: int, reference: str) -> int:
                return int(fuse(score, reference))

            def fuse(score: int, reference: str) -> Any:
                if fusion["method"] == "convex":
                    lex = score / top_lexical if reference in lexical_order else 0.0
                    sem = (
                        (dense_all[reference] - d_low) / spread if reference in dense_order else 0.0
                    )
                    return round(
                        1_000_000
                        * (lexical_weight * lex + dense_weight * sem)
                        / (lexical_weight + dense_weight)
                    )
                k = fusion["k"]
                return round(
                    (lexical_weight * 1_000_000 // (k + lexical_order[reference]))
                    if reference in lexical_order
                    else 0
                ) + round(
                    (dense_weight * 1_000_000 // (k + dense_order[reference]))
                    if reference in dense_order
                    else 0
                )

            ranked = [
                (fused(score, reference), reference, group) for score, reference, group in ranked
            ]
            ranked.sort(key=rank_key)
            if args.get("format") == "text" and args.get("top_k") is None:
                ranked, lowered, short_ppm = self._lower_long(ranked)
                ranked.sort(key=rank_key)
                prior = {
                    "over_bytes": LONG_RECORD_BYTES,
                    "share_ppm": LONG_RECORD_SHARE_PPM,
                    "kept": LONG_RECORD_KEEP,
                    "needs_short_ppm": LONG_RECORD_SHORT_PPM,
                    "short_ppm": short_ppm,
                    "lowered": lowered,
                }
            else:
                prior = None
        time_trace, ranked = self._time_boost(understanding, window, ranked, observed, rank_key)
        historical = "recorded_position" in args or "valid_ms" in args
        salience_trace: dict[str, Any] = {"stage": "salience_v1"}
        if historical:
            salience_trace["state"] = "disabled_for_historical_view"
        elif evaluation:
            # A ranking experiment compares two arms that must differ only by the
            # adjustment under test; use-based strength would make the first arm's
            # own delivery tilt the second.
            salience_trace["state"] = "disabled_for_ranking_evaluation"
        elif ranking["state"] != "disabled":
            # An explicit, frozen ranking policy supersedes the implicit nudge: the
            # operator's recorded decision is the only adjustment in force.
            salience_trace["state"] = "disabled_for_active_ranking_policy"
        elif args.get("salience") != "on":
            # Off unless the caller asks: a briefing's order must not depend on what
            # earlier briefings delivered unless that is what the caller wants.
            salience_trace["state"] = "off_unless_requested"
        else:
            salience_weight = SALIENCE_WEIGHT if lexical_current else LEGACY_SALIENCE_WEIGHT
            salience = self._salience(who, args["project"], positions, at)
            archival = 0
            rescored = []
            for score, reference, group in ranked:
                item = salience.get(reference)
                if item is None:
                    rescored.append((score, reference, group))
                    continue
                for entry in group:
                    entry["salience"] = {
                        "strength_ppm": item["strength_ppm"],
                        "tier": item["tier"],
                        "deliveries_90d": item["deliveries"],
                        "helpful_votes": item["helpful"],
                    }
                score += salience_weight * item["strength_ppm"] // 1_000_000
                if item["tier"] == "archival":
                    # Still searchable and cited when nothing else matches; ranked last.
                    score -= ARCHIVAL_PENALTY
                    archival += 1
                rescored.append((score, reference, group))
            ranked = sorted(rescored, key=rank_key)
            salience_trace.update(
                weight_ppm=salience_weight,
                delivery_window_days=SALIENCE_WINDOW_MS // 86_400_000,
                half_life_days=SALIENCE_HALF_LIFE_MS // 86_400_000,
                archive_after_days=ARCHIVE_AFTER_MS // 86_400_000,
                archival_candidates=archival,
            )
        rerank_trace: dict[str, Any] = {"stage": "rerank_v1"}
        reranker = self.s.reranker
        if args.get("rerank") != "on":
            # Off unless asked: a model's opinion of relevance enters a briefing only
            # when the caller wants it, and the trace says so either way.
            rerank_trace["state"] = "off_unless_requested"
        elif evaluation:
            rerank_trace["state"] = "disabled_for_ranking_evaluation"
        elif ranking["state"] not in {"disabled", "historical_override_disabled"}:
            rerank_trace["state"] = "disabled_for_active_ranking_policy"
        elif reranker is None:
            rerank_trace["state"] = "unavailable_no_model"
        else:
            # The cross-encoder reads the query against each of the top fused candidates
            # and reorders that window only; everything below keeps the fused order, and
            # a model failure keeps it too. Authority, policy and conflict expansion are
            # untouched: the model moves records, it never admits or removes one.
            started = self.s.clock.monotonic_ms()
            window = getattr(self.s, "rerank_window", None) or RERANK_WINDOW
            head = ranked[:window]
            texts = [
                (group[0].get("text") or reference)
                .encode()[:RERANK_TEXT_BYTES]
                .decode("utf-8", errors="ignore")
                or reference
                for _, reference, group in head
            ]
            scoring = ("rerank", reranker.fingerprint, args["query"], tuple(texts))
            if head and self.models is not None and scoring not in self.models:
                # Scored with no gate or lock held; the next attempt decides afresh and finds
                # the scores here only if it ranks the same window (a pure function of text).
                raise _Inference(scoring, lambda: reranker.score(args["query"], texts))
            try:
                if not head:
                    scores = []
                elif self.models is not None:
                    scores = self.models[scoring]
                    if isinstance(scores, LocalError):
                        raise scores
                else:
                    scores = reranker.score(args["query"], texts)
            except LocalError as exc:
                rerank_trace.update(state="failed_fused_order_kept", error=exc.code)
            else:
                order = sorted(range(len(head)), key=lambda i: (-scores[i], i))
                for index, (_, _, group) in enumerate(head):
                    for entry in group:
                        entry["rerank_score_ppm"] = scores[index]
                ranked = [head[i] for i in order] + ranked[len(head) :]
                rerank_trace.update(
                    state="applied",
                    model=reranker.fingerprint,
                    window=window,
                    candidates=len(head),
                    moved=sum(1 for new, old in enumerate(order) if new != old),
                    duration_ms=max(0, self.s.clock.monotonic_ms() - started),
                )
        if ranking["state"] == "experimental":
            from memoryking.domain.learning import adjust

            ranked = adjust(ranked, ranking["adjustments"])
        # A text briefing is packed to the caller's budget, so unless the caller names a count
        # it may hold as many distinct items as fit (at most the contract's 32); structured
        # output keeps its small default, because its size is not what the budget limits.
        limit = args.get("top_k", FILL_LIMIT if args.get("format") == "text" else 8)
        offset = args.get("offset", 0)
        presented, collapsed, behind, matched = self._present(
            who,
            ranked,
            limit,
            positions,
            families,
            args.get("min_score_ppm", 0),
            offset,
            args=args,
            upto=recorded,
            at=at,
        )
        selected: dict[str, Any] = {
            key: selection[key]
            for key in (
                "searches",
                "matched_records",
                "rows_read",
                "terms_windowed",
                "terms_skipped",
            )
            if key in selection
        }
        trace = [
            {"stage": "authorized_eligibility", "visible_claims": len(candidates)},
            {
                "stage": "lexical",
                "visible_candidates": len(ranked),
                "candidate_limit_reached": len(ids) > 256,
                "max_candidates": 256,
                "configuration": configuration,
                **(
                    {
                        "relevance_floor": "unmatched_with_general_words_v1",
                        "below_relevance_floor": below_floor,
                        "passed_relevance_floor": len(ranked),
                        "unrecorded_words": sorted({w for t in floor or [] for w in t.words}),
                        **(
                            {"floor_similarity_ppm": FLOOR_SIMILARITY_PPM}
                            if "dense" in args
                            else {}
                        ),
                    }
                    if floor_on
                    else {}
                ),
                **(
                    {
                        "selection": selection.get("rule", "weighted_terms_v1"),
                        **selected,
                        "statistics": "whole_project_current_corpus",
                    }
                    if lexical_current
                    else {
                        "selection": "per_term_recency_windows_v1",
                        "statistics": "unavailable_until_reindex",
                    }
                ),
            },
            {"stage": "paging", "matched": matched, "offset": offset, "limit": limit},
            {
                "stage": "rank",
                "metric": "bm25_word_forms_v1" if lexical_current else "literal_term_overlap_v1",
                "selected_groups": len(presented),
            },
        ]
        if "dense" not in args and getattr(self, "lexical_only", None):
            # No semantic channel this time, and the trace says why: briefings use it
            # automatically whenever a model is loaded and the project is enabled.
            trace.insert(
                2,
                {
                    "stage": "dense",
                    "availability": "unavailable",
                    "reason": self.lexical_only,
                },
            )
        if "dense" in args:
            trace[1]["visible_candidates"] = len(lexical_order)
            trace.insert(
                2,
                {
                    "stage": "dense",
                    "visible_candidates": len(dense_scores),
                    "candidate_limit_reached": dense["candidate_limit_reached"],
                    "availability": dense["availability"],
                    "max_candidates": 256,
                    **{
                        key: dense[key]
                        for key in ("scan", "eligible_vectors", "scan_truncated", "scan_limit")
                        if key in dense
                    },
                },
            )
            trace[-1]["metric"] = fusion["name"]
            trace[-1]["fusion"] = {k: v for k, v in fusion.items() if k != "name"}
            if prior is not None:
                trace[-1]["long_record_prior"] = prior
        # The rank stage stays last among the fixed stages; salience and the reranker
        # sit before it, in the order they ran.
        trace.insert(len(trace) - 1, time_trace)
        trace.insert(len(trace) - 1, salience_trace)
        trace.insert(len(trace) - 1, rerank_trace)
        trace.insert(len(trace) - 1, {"stage": "one_answer_per_fact", **collapsed})
        if ranking["state"] != "disabled":
            trace.append(
                {
                    "stage": "bounded_ranking_experiment",
                    **{key: value for key, value in ranking.items() if key != "adjustments"},
                }
            )
        return presented, trace, "hit" if hit else "miss", behind

    def _scored(
        self, terms: list[Term], corpus: Corpus, asked: list[Any]
    ) -> dict[str, tuple[int, int, list[Any], list[int]]]:
        """The scores already worked out for one question, by record: its revision, its score,
        its passages' places and their scores. The next page of a list scores the same records
        again (the prompt hook reads two pages), and the score is a function of the question,
        the statistics as this reader may read them and the record's text, which never changes
        under one id. Numbers only: no text is kept, and which records are looked at is decided
        afresh for every request. Each reader has its own, so that nobody's lookup is quicker for
        what somebody else asked. The last SCORED questions are kept."""
        key = canonical_hash(
            [
                [[t.key, list(t.words), t.stemmed, corpus.frequency(t.key)] for t in terms],
                [corpus.documents, corpus.tokens],
                asked,
            ]
        )
        kept: dict[str, Any] = self.s.retrieval_scores
        known = kept.pop(key, None)
        if known is None or len(known) > SCORED_RECORDS:
            known = {}
            while len(kept) >= SCORED:
                kept.pop(next(iter(kept)), None)
        kept[key] = known
        return cast("dict[str, tuple[int, int, list[Any], list[int]]]", known)

    REFERENCES_SHOWN = 16  # references named in an item's own list; the receipt depends on all

    def _present(
        self,
        who: dict[str, Any],
        ranked: list[tuple[int, str, list[dict[str, Any]]]],
        limit: int,
        positions: dict[str, int],
        families: dict[str, tuple[str, str, str]],
        floor: int = 0,
        offset: int = 0,
        *,
        args: dict[str, Any] | None = None,
        upto: int = 0,
        at: int = 0,
    ) -> tuple[list[list[dict[str, Any]]], dict[str, int], dict[str, list[str]], int]:
        """One answer per fact, after ranking and before packing; the fourth value is how many
        distinct answers matched in all (the page returned starts at `offset` of them).

        Only the item list changes, never what is authorized: every record that was
        collapsed stays a dependency of the receipt (the kept item names it), so purging
        or hiding any of them retires the briefing exactly as before.

        1. Several versions of one memory-tool file or vault note (`name`, `name__v2`, ...):
           the newest is kept and names the older ones in `supersedes`.
        2. Duplicates (see `domain.duplicates`): the newest record's text is kept, at the
           best rank any of them had, and `also_recorded_in` names the others. An excerpt
           that lies inside another (the user's turns captured on their own and again within
           the session capture) is shown once the same way, as the longer text.
        3. An accepted claim in the briefing is the answer for the observations it cites
           when they hold nothing it lacks: the excerpt lies inside the cited span, or
           nearly all its words are in the claim. They are listed in the claim's
           `evidence_not_repeated`; the claim still cites them as its evidence.

        A record that a shown item names in one of these three ways is not listed again among
        the turns beside what is shown (`_beside`)."""
        count = {
            "duplicates_collapsed": 0,
            "contained_collapsed": 0,
            "versions_collapsed": 0,
            "evidence_not_repeated": 0,
            "below_floor": 0,
            "diversified": 0,
            "may_be_replaced": 0,
        }
        if floor:
            # A caller that wants only what clearly matches (the prompt-time hook) names how
            # well; applied before anything is folded, so nothing below it can stand for a repeat.
            kept = [e for e in ranked if max(i.get("lexical_score_ppm", 0) for i in e[2]) >= floor]
            count["below_floor"] = len(ranked) - len(kept)
            ranked = kept
        Entry = tuple[int, str, list[dict[str, Any]]]

        def single(entry: Entry) -> bool:
            return len(entry[2]) == 1 and entry[2][0]["authority"] == "observed_episode"

        every: dict[int, list[str]] = {}  # all references behind an item, for the receipt
        named: dict[tuple[int, str], list[str]] = {}  # the same, by the field that names them

        def link(item: dict[str, Any], field: str, references: list[str]) -> None:
            if references:
                found = item.get(field, {"count": 0, "references": []})
                item[field] = {
                    "count": found["count"] + len(references),
                    "references": [*found["references"], *references][: self.REFERENCES_SHOWN],
                }
                every.setdefault(id(item), []).extend(references)
                named.setdefault((id(item), field), []).extend(references)

        def newest(entries: list[Entry], members: list[int]) -> int:
            return max(members, key=lambda i: (positions[entries[i][1]], entries[i][1]))

        def fold(
            entries: list[Entry], groups: list[list[int]], keeper: dict[int, int] | None = None
        ) -> list[Entry]:
            """Each group of indexes becomes its newest member (or `keeper[first index]`), at
            the group's first slot."""
            keep = {
                min(g): keeper[min(g)] if keeper else newest(entries, g)
                for g in groups
                if len(g) > 1
            }
            gone = {i for g in groups if len(g) > 1 for i in g}
            result: list[Entry] = []
            for index, entry in enumerate(entries):
                if index in keep:
                    result.append((entry[0], entries[keep[index]][1], entries[keep[index]][2]))
                elif index not in gone:
                    result.append(entry)
            return result

        # The best of the candidate window are compared for repeats (a comparison is quadratic)
        # and the whole window is then spread, so the page shown is chosen from all of it.
        need = offset + limit
        whole = args is not None and args.get("format") == "text" and args.get("top_k") is None
        entries: list[Entry] = list(ranked[:FOLD_WINDOW])
        rest: list[Entry] = list(ranked[FOLD_WINDOW:])
        # 1. versions of one file
        by_family: dict[tuple[str, str, str], list[int]] = {}
        for index, entry in enumerate(entries):
            if single(entry) and entry[1] in families:
                by_family.setdefault(families[entry[1]], []).append(index)
        for members in by_family.values():
            if len(members) > 1:
                keep = newest(entries, members)
                older = [i for i in members if i != keep]
                link(entries[keep][2][0], "supersedes", [entries[i][1] for i in older])
                count["versions_collapsed"] += len(older)
        entries = fold(entries, list(by_family.values()))
        # 2. duplicates (a question that names a date keeps a copy in that range apart)
        shapes: dict[str, Any] = {}
        ones = [index for index, entry in enumerate(entries) if single(entry)]
        for index in ones:
            shapes[entries[index][1]] = shape(entries[index][2][0]["text"])
        clusters = [
            [ones[i] for i in cluster]
            for cluster in duplicate_clusters(
                [shapes[entries[i][1]] for i in ones],
                [entries[i][2][0].get("in_time_range") for i in ones],
            )
        ]

        def repeat(entries: list[Entry], cluster: list[int], keep: int) -> int:
            """`keep` stands for the rest of the cluster, which it names newest first."""
            others = sorted(
                (i for i in cluster if i != keep),
                key=lambda i: (-positions[entries[i][1]], entries[i][1]),
            )
            item = entries[keep][2][0]
            link(item, "also_recorded_in", [entries[i][1] for i in others])
            for i in others:  # what an older copy stood for stays named
                for field in ("supersedes", "also_recorded_in"):
                    link(item, field, named.get((id(entries[i][2][0]), field), []))
            return len(others)

        for cluster in clusters:
            if len(cluster) > 1:
                count["duplicates_collapsed"] += repeat(entries, cluster, newest(entries, cluster))
        entries = fold(entries, clusters)
        # 2b. an excerpt inside another: the user's own turns, captured by themselves and
        # again within the session capture, are shown once, as the longer text
        ones = [index for index, entry in enumerate(entries) if single(entry)]
        for index in ones:
            if entries[index][1] not in shapes:
                shapes[entries[index][1]] = shape(entries[index][2][0]["text"])
        # In a structured result (records for the caller to show, as the prompt hook does: each
        # by what is particular to it) a part the save hooks stored of one session is never
        # folded into a part of another session (`domain.duplicates.holders`): what it adds to
        # the other is the tenth that differs. A text briefing quotes every record into one
        # budget, where a near-copy kept apart spends it on repeated text, so it folds as before.
        apart: dict[int, int] = {}
        structured = args is None or args.get("format") != "text"
        # On a page for a question that names a fact, a record is not folded into one without its
        # sentence that holds the most of the question. On another page the records kept apart
        # would only repeat each other; a structured result folds without this rule.
        named_fact = not structured and self._direct(entries)
        found = holders(
            [shapes[entries[i][1]] for i in ones],
            [entries[i][2][0].get("in_time_range") for i in ones],
            [self._session(families.get(entries[i][1])) for i in ones] if structured else None,
            apart,
            (lambda n: told.said() if (told := entries[ones[n]][2][0].get(TELL)) else [])
            if named_fact
            else None,
        )
        kept_apart = [i for i in apart if i not in found]
        if kept_apart:
            # Said only when the rule acted, so a receipt of a store without parts is as before.
            count["parts_kept_apart"] = len(kept_apart)
        holder_of: dict[int, int] = {ones[i]: ones[j] for i, j in found.items()}
        if holder_of:
            held: dict[int, list[int]] = {}
            for index in holder_of:
                top = index
                while top in holder_of:
                    top = holder_of[top]
                held.setdefault(top, []).append(index)
            groups = [sorted([top, *members]) for top, members in held.items()]
            keeper = {min(g): top for g, top in zip(groups, held, strict=True)}
            for g, top in zip(groups, held, strict=True):
                count["contained_collapsed"] += repeat(entries, g, top)
            entries = fold(entries, groups, keeper)
        # 2c. on a page of short quotes, records whose best sentence is the same one
        crowded = len(entries) + len(rest) > telling.CROWD
        direct = whole and not floor and crowded and named_fact
        if direct:
            alike: dict[tuple[Any, ...], list[int]] = {}
            for index, entry in enumerate(entries):
                told = entry[2][0].get(TELL) if single(entry) else None
                said = told.statement() if told is not None else None
                if said is not None:
                    item = entry[2][0]
                    # Never across the user's own memory and a project's, or a third party's
                    # words and the conversation's.
                    kind = (item.get("scope"), is_third_party(item.get("source")))
                    alike.setdefault((said, kind, item.get("in_time_range")), []).append(index)
            repeats = [members for members in alike.values() if len(members) > 1]
            for members in repeats:
                count["same_sentence"] = count.get("same_sentence", 0) + repeat(
                    entries, members, newest(entries, members)
                )
            entries = fold(entries, repeats)
        entries += rest
        # 3. observations an accepted claim already answers
        while True:
            covering: dict[str, list[tuple[dict[str, Any], list[tuple[int, int]]]]] = {}
            for _, _, group in entries[:need]:
                for item in group:
                    if item["authority"] == "observed_episode":
                        continue
                    for span in item.get("evidence") or []:
                        covering.setdefault(span["observation"], []).append(
                            (item, [(span["start_byte"], span["end_byte"])])
                        )
            redundant: dict[str, dict[str, Any]] = {}
            for entry in entries[:need]:
                if not single(entry) or entry[1] not in covering:
                    continue
                item = entry[2][0]
                words = shapes[entry[1]].words if entry[1] in shapes else shape(item["text"]).words
                for claim, spans in covering[entry[1]]:
                    inside = any(
                        a <= item["excerpt_start_byte"] and item["excerpt_end_byte"] <= b
                        for a, b in spans
                    )
                    known = shape(claim["text"]).words
                    if inside or (words and len(words & known) / len(words) >= 0.9):
                        redundant[entry[1]] = claim
                        break
            if not redundant:
                break
            for reference, claim in redundant.items():
                link(claim, "evidence_not_repeated", [reference])
            entries = [e for e in entries if e[1] not in redundant]
            count["evidence_not_repeated"] += len(redundant)
        # 4. spread: an item that says little the items placed before it do not (the same
        # wording about another value, from another near-identical session) moves behind
        # items that add something, so a list cut at the budget covers different statements;
        # none is dropped, and the order is the same for every page of one query; in a
        # structured result only the words particular to an item count as new
        matched = len(entries)
        # (in a text briefing that names no count, which holds many, the best matches keep their
        # rank: a note that changes a value says nearly what the note it changes says, and moved
        # behind the rest the current value was lost)
        lead = LEAD_KEPT if whole and not floor else 0
        entries = self._diversify(entries, count, lead)
        entries = self._spread(entries, need, count, structured, lead)
        entries = self._later_first(entries, positions, count, link, every)
        chosen = entries[offset:need]
        # Only a briefing that asked for no particular count, page, exact match, file or floor.
        # A page of short quotes holds no such turns.
        if args is not None and whole and not direct and not floor and not offset:
            if args.get("top_k") is None and args.get("match") != "all" and not args.get("file"):
                # What a shown item already stands for is not brought back as a turn beside one.
                stood_for = {
                    reference
                    for entry in chosen
                    for item in entry[2]
                    for field in ("supersedes", "also_recorded_in", "evidence_not_repeated")
                    for reference in named.get((id(item), field), ())
                }
                chosen = self._beside(
                    who,
                    chosen,
                    Episodes(self.s, who, upto, at),
                    positions,
                    args,
                    upto,
                    at,
                    count,
                    stood_for,
                )
        if direct:
            counting = args is not None and self._breadth(args)
            chosen = self._short(chosen, offset, counting, count)
        for _, _, group in ranked:
            for item in group:
                item.pop(TELL, None)
        shown = [positions[e[1]] for e in chosen if single(e) and e[1] in positions]
        recorded: dict[int, int] = {}
        if shown:
            for row in self.db.execute(
                "SELECT position,at_ms FROM events WHERE tenant=? AND position IN ("
                + ",".join("?" for _ in shown)
                + ")",
                (who["tenant"], *shown),
            ).fetchall():
                recorded[row[0]] = row[1]
        for entry in chosen:
            if single(entry) and positions.get(entry[1]) in recorded:
                entry[2][0]["recorded_ms"] = recorded[positions[entry[1]]]
        collapsed = {
            entry[2][0]["reference"]: every[id(entry[2][0])]
            for entry in chosen
            if id(entry[2][0]) in every
        }
        self._label(who["tenant"], chosen)
        shown_groups = [group for _, _, group in chosen]
        every_page = (
            args is not None
            and args.get("format") == "text"
            and not floor
            and not offset
            and args.get("top_k") is None
            and args.get("match") != "all"
            and not args.get("file")
        )
        return self._further(shown_groups, bool(every_page), count), count, collapsed, matched

    @staticmethod
    def _session(found: tuple[str, str, str] | None) -> str | None:
        """The session a record is a part of, from its family (principal, source, key): the save
        hooks' key names it (`hp-<session>-...`, `domain.provenance.HOOK_PART`); else None."""
        if found is None:
            return None
        part = HOOK_PART.match(found[2] or "")
        return f"{found[0]}\n{part.group(1)}" if part else None

    @staticmethod
    def _direct(entries: list[tuple[int, str, list[dict[str, Any]]]]) -> bool:
        """Whether the question names a fact (`domain.telling`): one sentence of some matches,
        and not of nearly all, holds nearly all of it. The page then quotes each record by its
        best sentence."""
        best = [
            told.best
            for _, _, group in entries
            for item in group
            if (told := item.get(TELL)) is not None
        ]
        holding = sum(share >= telling.DIRECT_PPM for share in best)
        return bool(0 < holding <= telling.COMMON * len(best))

    @staticmethod
    def _short(
        chosen: list[tuple[int, str, list[dict[str, Any]]]],
        offset: int,
        counting: bool,
        count: dict[str, int],
    ) -> list[tuple[int, str, list[dict[str, Any]]]]:
        """The page of a direct question: each observation quoted around its best sentence, the
        best matches at more length and, past `telling.LEAST` records, the weak matches at the end left to the next page
        (not when `counting`: a question that asks how many needs every match). Of a record
        that semantic search found and the words hardly did, no word says which sentence
        answers: it is quoted at more length, or as before when it shares no word at all."""
        told = [e[2][0].get(TELL) if len(e[2]) == 1 else None for e in chosen]
        top = max((t.best for t in told if t is not None), default=0)
        weak = [t is not None and t.best < telling.WEAK * top for t in told]
        size = len(chosen)
        while not counting and size > telling.LEAST and weak[size - 1]:
            size -= 1
        if size < len(chosen):
            count["left_to_next_page"] = len(chosen) - size
        # The items are changed in place: what each stands for is kept by its identity.
        for place, (entry, best) in enumerate(zip(chosen[:size], told, strict=False), offset):
            if best is None or not best.best:
                continue
            item = entry[2][0]
            meant = weak[place - offset] and "dense_score_ppm" in item
            item.pop(NARROW, None)
            item.pop(MORE, None)
            wide = place < telling.WIDE_KEPT or best.asks() or meant
            item.update(best.quote(telling.WIDE_BYTES if wide else telling.SHORT_BYTES))
            count["quoted_short"] = count.get("quoted_short", 0) + 1
        return chosen[:size]

    @staticmethod
    def _further(
        groups: list[list[dict[str, Any]]], wanted: bool, count: dict[str, int]
    ) -> list[list[dict[str, Any]]]:
        """Beside a long record shown by its best passage, the other passages that match nearly
        as well, each as one more item of the same record with a byte range of its own (so
        `fetch` returns each exactly). They come after the ranked records and before the
        neighbouring turns and are fillers like those: packed only after the record they belong
        to, never counted among the matches. The caller's items are not changed."""
        plain: list[list[dict[str, Any]]] = []
        extra: list[list[dict[str, Any]]] = []
        beside: list[list[dict[str, Any]]] = []
        for group in groups:
            item = group[0] if len(group) == 1 else None
            if item is None or MORE not in item:
                (beside if len(group) == 1 and NEIGHBOUR_OF in group[0] else plain).append(group)
                continue
            make = item[MORE]
            item = {k: v for k, v in item.items() if k != MORE}
            plain.append([item])
            if not wanted:
                continue
            for quoted in make():
                extra.append(
                    [
                        {
                            **{
                                k: v
                                for k, v in item.items()
                                if k
                                not in {
                                    NARROW,
                                    "about",
                                    "also_recorded_in",
                                    "supersedes",
                                    "evidence_not_repeated",
                                }
                            },
                            **quoted,
                            "selection_reason": FURTHER,
                            NEIGHBOUR_OF: item["reference"],
                        }
                    ]
                )
        count["further_passages"] = len(extra)
        return [*plain, *extra, *beside]

    @staticmethod
    def _later_first(
        entries: list[tuple[int, str, list[dict[str, Any]]]],
        positions: dict[str, int],
        count: dict[str, int],
        link: Callable[[dict[str, Any], str, list[str]], None],
        every: dict[int, list[str]],
    ) -> list[tuple[int, str, list[dict[str, Any]]]]:
        """5. a later note that states a short earlier note again with another value (see
        `domain.restatement`) is listed before it, and the earlier one says it may be outdated.
        Both records are ones this reader may see (every entry was authorized before ranking);
        nothing is hidden or dropped, and the label is a wording match, not a decision. The same
        entries are compared whatever the page, so every page of one query has the same order,
        and each record of a pair is a dependency of the other when either is shown."""
        notes = []
        for _, reference, group in entries[:RESTATEMENT_WINDOW]:
            item = group[0]
            if (
                len(group) == 1
                and item["authority"] == "observed_episode"
                and item.get("excerpt_start_byte") == 0
                and item.get("source_bytes") == len(item["text"].encode())
                and item.get("selection_reason") not in ("neighbouring_turn", FURTHER)
                and not is_third_party(item.get("source"))
                and reference in positions
            ):
                notes.append(
                    (
                        reference,
                        item["text"],
                        item["observed_at_ms"],
                        positions[reference],
                        item.get("scope", "project"),
                    )
                )
        if len(notes) < 2:
            return entries
        order, replaced = later_first(notes)
        if not replaced:
            return entries
        by_reference = {e[1]: e for e in entries}
        for reference, (later, basis) in replaced.items():
            item = by_reference[reference][2][0]
            link(item, "may_be_replaced_by", [later])
            item["may_be_replaced_by"].update(basis=basis, review="unreviewed")
            every.setdefault(id(by_reference[later][2][0]), []).append(reference)
            count["may_be_replaced"] += 1
        moved = iter(order)
        listed = set(order)
        return [by_reference[next(moved)] if e[1] in listed else e for e in entries]

    @staticmethod
    def _newest_revision_first(by_id: dict[str, dict[str, Any]], group_ids: set[str]) -> list[str]:
        """The members of a conflict group in a stable order, where revisions of one claim
        family stand newest first: a later revision of a claim is what the store recorded as
        replacing the earlier one, so it is listed before it. Members of different families
        keep their order, and nothing is added or left out."""
        order = sorted(group_ids)
        slots: dict[str, list[int]] = {}
        for place, revision in enumerate(order):
            slots.setdefault(by_id[revision]["family"], []).append(place)
        result = list(order)
        for places in slots.values():
            members = sorted(
                (order[i] for i in places),
                key=lambda r: (-by_id[r].get("created_position", 0), r),
            )
            for place, revision in zip(places, members, strict=True):
                result[place] = revision
        return result

    def _beside(
        self,
        who: dict[str, Any],
        chosen: list[tuple[int, str, list[dict[str, Any]]]],
        episodes: Episodes,
        positions: dict[str, int],
        args: dict[str, Any],
        recorded: int,
        at: int,
        count: dict[str, int],
        stood_for: set[str],
    ) -> list[tuple[int, str, list[dict[str, Any]]]]:
        """The turns beside what is shown (`adapters.episodes`), as fillers after it. A record
        in `stood_for` is one a shown item already names as a repeat of itself, an older version
        or evidence it does not repeat (`_present`): it is never listed again as a turn of its
        own, and stays a dependency of the receipt through the item that names it."""
        window = args.get("time_range")
        shown = {e[1] for e in chosen}
        repeats: set[str] = set()
        rows = self.s.observation_rows(
            who["tenant"],
            [e[1] for e in chosen if len(e[2]) == 1 and e[2][0]["authority"] == "observed_episode"],
        )
        wanted: dict[str, list[Any]] = {}
        for entry in chosen:
            row = rows.get(entry[1])
            if row is None:
                continue
            mine = []
            for near in episodes.beside(row, NEIGHBOURS):
                if near["id"] in stood_for:
                    repeats.add(near["id"])
                    continue
                if near["id"] in shown or near["id"] in wanted or near["id"] in mine:
                    continue
                if window and not (
                    window.get("from_ms", 0)
                    <= near["observed_at_ms"]
                    <= window.get("to_ms", MAX_MS)
                ):
                    continue
                mine.append(near["id"])
                wanted[near["id"]] = [near, entry[1]]
        if repeats:
            # Said only when the rule acted, so a receipt without such a neighbour is as before.
            count["neighbours_not_repeated"] = len(repeats)
        if not wanted:
            return chosen
        hidden, retiring = Corrections(self.s).screen(who, list(wanted), recorded, at)
        made: dict[str, tuple[int, str, list[dict[str, Any]]]] = {}
        for ident, (row, _) in wanted.items():
            if ident in hidden:
                continue
            raw = self._blob(row)
            full = raw.decode()
            parts = split(full) if len(raw) > EXCERPT_BYTES else []
            first, last = quote(full, parts, [0] * len(parts)) if parts else (0, len(full))
            text = full[first:last]
            offset = len(full[:first].encode())
            positions[ident] = row["position"]
            made[ident] = (
                0,
                ident,
                [
                    {
                        "reference": ident,
                        "authority": "observed_episode",
                        "text": text,
                        "actor": row["principal"],
                        "source": row["source"],
                        "observed_at_ms": row["observed_at_ms"],
                        "assurance": "actor_reported",
                        "selection_reason": "neighbouring_turn",
                        NEIGHBOUR_OF: wanted[ident][1],
                        "lexical_score_ppm": 0,
                        **({"retirement_requested": True} if ident in retiring else {}),
                        "excerpt_start_byte": offset,
                        "excerpt_end_byte": offset + len(text.encode()),
                        "source_bytes": len(raw),
                        "content_hash": row["blob"],
                        **({"scope": "user"} if is_user_project(row["project"]) else {}),
                    }
                ],
            )
        count["neighbours_added"] = len(made)
        return [*chosen, *made.values()]

    def _label(self, tenant: str, chosen: list[tuple[int, str, list[dict[str, Any]]]]) -> None:
        """Say what each record of a long page is about, from what the store already holds: the
        files, symbols and tickets it names (found when it was captured). A name that more than
        half of the page shares tells its records apart not at all and is left out, so the label
        is what is particular to the record; a page of fewer than `LABEL_PAGE` records has none."""
        singles = [
            e[2][0] for e in chosen if len(e[2]) == 1 and e[2][0]["authority"] == "observed_episode"
        ]
        if len(singles) < LABEL_PAGE:
            return
        found: dict[str, set[tuple[str, str]]] = {}
        refs = [item["reference"] for item in singles]
        for start in range(0, len(refs), 100):
            chunk = refs[start : start + 100]
            for row in self.db.execute(
                "SELECT id,anchor,kind FROM anchors WHERE tenant=? AND id IN ("
                + ",".join("?" for _ in chunk)
                + ")",
                (tenant, *chunk),
            ).fetchall():
                found.setdefault(row["id"], set()).add((row["kind"], row["anchor"]))
        shared = Counter(a for pairs in found.values() for a in {a for _, a in pairs})
        order = {kind: n for n, kind in enumerate(ANCHOR_KINDS)}
        for item in singles:
            pairs = sorted(found.get(item["reference"], ()), key=lambda p: (order[p[0]], p[1]))
            keep = [a[:LABEL_CHARS] for _, a in pairs if shared[a] * 2 <= len(singles)]
            if keep:
                item["about"] = keep[:LABEL_NAMES]

    @staticmethod
    def _diversify(
        entries: list[tuple[int, str, list[dict[str, Any]]]],
        count: dict[str, int],
        lead: int = 0,
    ) -> list[tuple[int, str, list[dict[str, Any]]]]:
        """Cap how many near-identical statements lead the list: of items whose words overlap
        by at least `SIMILAR_AT` (the same wording about another value, from another
        near-identical session) the best `SIMILAR_CAP` keep their place and the rest follow
        every other match, in their own order, so a list cut at the budget covers different
        statements. The best `lead` keep their place whatever they repeat. Nothing is dropped,
        and a list with no such crowd is untouched."""
        head, tail = entries[:HEAD_WINDOW], entries[HEAD_WINDOW:]
        words: list[frozenset[str] | None] = [
            frozenset(re.findall(r"[^\W_]{3,}", entry[2][0]["text"].casefold()))
            if len(entry[2]) == 1 and entry[2][0]["authority"] == "observed_episode"
            else None
            for entry in head
        ]
        first: list[int] = []
        later: list[int] = []
        for index, mine in enumerate(words):
            near = 0
            if mine:
                for placed in first:
                    other = words[placed]
                    if (
                        other
                        and SIMILAR_AT * len(other) <= len(mine) <= len(other) / SIMILAR_AT
                        and len(mine & other) >= SIMILAR_AT * len(mine | other)
                    ):
                        near += 1
            (later if near >= SIMILAR_CAP and index >= lead else first).append(index)
        count["diversified"] = len(later)
        return [head[i] for i in [*first, *later]] + tail

    @staticmethod
    def _spread(
        entries: list[tuple[int, str, list[dict[str, Any]]]],
        need: int,
        count: dict[str, int],
        structured: bool = False,
        lead: int = 0,
    ) -> list[tuple[int, str, list[dict[str, Any]]]]:
        """Order the first `need` places of the list so that they cover different statements.

        Greedy, from the best match down: each place goes to the item that adds most among
        those that match nearly as well as the best one left (a score within `SPREAD_BAND` of
        it), and what an item adds is the share of its own words that no item placed before it
        has. A clearly better match always comes first; among near-equal ones, which is what a
        hundred sentences about one component are, the ones that say something new come before
        the ones that repeat it. In a pool of `SPREAD_POOL` items or more, words that more than
        `SPREAD_COMMON` of the items hold (the component's name, a request that every session
        opens with) are not counted: they tell the items apart not at all. Of equals the better
        ranked wins, so a list with no crowd is unchanged, and the best `lead` keep their place. An accepted claim or any other group
        counts as adding everything. Nothing is dropped: places after `need` keep their order.

        In a `structured` result (records the caller shows, as the prompt hook does), only the
        words that no other item of the list holds count: what is particular to an item. Words
        shared with even one other item are the vocabulary of a session or of a component (another
        session's names of functions, tests and people, which make a part of an unrelated session
        look new). No item placed before can hold such a word, so an item that has one adds all
        it can and keeps its place among its equals; only an item none of whose words is its own
        (a near-copy) is judged by all its words and moves behind those that add something. A text
        briefing counts every word, as before."""
        if need <= 1 or len(entries) <= 1:
            return entries
        words: list[frozenset[str] | None] = []
        for entry in entries:
            if len(entry[2]) == 1 and entry[2][0]["authority"] == "observed_episode":
                words.append(
                    frozenset(
                        token
                        for token in words_in(entry[2][0]["text"])
                        if len(token) >= 3 and token not in STOP
                    )
                )
            else:
                words.append(None)
        counted_words = [w for w in words if w is not None]
        if len(counted_words) >= SPREAD_POOL:
            frequency = Counter(word for w in counted_words for word in w)
            crowded = {w for w, n in frequency.items() if n > SPREAD_COMMON * len(counted_words)}
            words = [None if w is None else w - crowded for w in words]
        if structured:
            held = Counter(word for w in words if w for word in w)
            words = [
                None if w is None else frozenset(t for t in w if held[t] <= 1) or w for w in words
            ]
        scores = [entry[0] for entry in entries]
        covered: set[str] = set()
        remaining = list(range(len(entries)))
        order: list[int] = []
        moved = 0
        while remaining and len(order) < need:
            reach = SPREAD_BAND * max(scores[i] for i in remaining)
            near = [index for index in remaining if scores[index] >= reach]
            pick, most = remaining[0], -1.0
            for index in near if len(near) > SPREAD_CROWD and len(order) >= lead else ():
                mine = words[index]
                adds = (
                    1.0
                    if mine is None
                    else min(1.0, len(mine - covered) / len(mine) / SPREAD_SHARE)
                    if mine
                    else 0.0
                )
                if adds > most + 1e-12:
                    pick, most = index, adds
            if pick != remaining[0]:
                moved += 1
            remaining.remove(pick)
            order.append(pick)
            placed = words[pick]
            if placed:
                covered |= placed
        count["diversified"] += moved
        return [entries[i] for i in order] + [entries[i] for i in remaining]

    def _salience(
        self, who: dict[str, Any], project: str, positions: dict[str, int], at: int
    ) -> dict[str, dict[str, Any]]:
        """Strength from the caller's own use: how often this principal was delivered a
        record lately, whether they said it helped, and how long ago; a record nobody at
        all has used past the archive age sinks.

        Receipts and feedback are private to the principal that holds them, and another
        principal's feedback must never reorder a reader's briefing, so strength counts
        only the caller's own deliveries and votes. The archival tier looks at whether
        any principal used the record, which is a fact of the store's operation, not an
        opinion. Nothing is written or deleted; an as-of view never sees any of it."""
        import math

        if not positions:
            return {}
        wanted = set(positions)
        deliveries: dict[str, int] = {}
        last_used: dict[str, int] = {}
        used_by_anyone: set[str] = set()
        for row in self.db.execute(
            "SELECT principal,created,diagnostics,dependencies FROM rendered_artifacts WHERE tenant=? AND project=? AND state='retained' AND created>=?",
            (who["tenant"], project, at - SALIENCE_WINDOW_MS),
        ).fetchall():
            diagnostics = json.loads(row["diagnostics"] or "{}")
            if diagnostics.get("kind") in NOT_CITATIONS:
                continue  # looking at the graph or matching a word never counts as use
            mine = row["principal"] == who["principal"]
            for dep in json.loads(row["dependencies"]):
                reference = dep.get("id")
                if reference not in wanted:
                    continue
                used_by_anyone.add(reference)
                if mine:
                    deliveries[reference] = deliveries.get(reference, 0) + 1
                    last_used[reference] = max(last_used.get(reference, 0), row["created"])
        helpful: dict[str, int] = {}
        for row in self.db.execute(
            "SELECT body FROM experience_records WHERE tenant=? AND project=? AND principal=? AND kind='feedback' AND body IS NOT NULL",
            (who["tenant"], project, who["principal"]),
        ).fetchall():
            body = json.loads(row["body"])
            reference = body.get("reference")
            if reference in wanted and body.get("usefulness") == "helpful":
                helpful[reference] = helpful.get(reference, 0) + 1
        recorded: dict[int, int] = {}
        chunk = list(positions.values())
        for start in range(0, len(chunk), 500):
            part = chunk[start : start + 500]
            for row in self.db.execute(
                "SELECT position,at_ms FROM events WHERE tenant=? AND position IN ("
                + ",".join("?" for _ in part)
                + ")",
                (who["tenant"], *part),
            ).fetchall():
                recorded[row["position"]] = row["at_ms"]
        result: dict[str, dict[str, Any]] = {}
        for reference, position in positions.items():
            count = deliveries.get(reference, 0)
            votes = helpful.get(reference, 0)
            if count:
                age = max(0, at - last_used[reference])
                recency = 0.5 ** (age / SALIENCE_HALF_LIFE_MS)
                use = min(1.0, math.log2(1 + count) / 4) * recency
            else:
                use = 0.0
            strength = min(1_000_000, int(500_000 * use) + 250_000 * min(2, votes))
            captured_ms = recorded.get(position, at)
            tier = (
                "archival"
                if reference not in used_by_anyone
                and not votes
                and at - captured_ms > ARCHIVE_AFTER_MS
                else "active"
            )
            if strength or tier == "archival":
                result[reference] = {
                    "strength_ppm": strength,
                    "tier": tier,
                    "deliveries": count,
                    "helpful": votes,
                }
        return result

    def _blob(self, row: sqlite3.Row) -> bytes:
        raw: bytes = self.s.blobs.get(row["tenant"], row["blob"])
        return raw

    def _dependencies(self, items: list[dict[str, Any]]) -> list[dict[str, str]]:
        deps: set[tuple[str, str]] = set()
        for item in items:
            kind = "observation" if item["authority"] == "observed_episode" else "revision"
            deps.add((kind, item["reference"]))
            if item["authority"] == "active_procedure":
                deps.add(
                    (
                        "procedure_activation",
                        f"{item['reference']}|{item['activation']['position']}|{item['procedure_family_version']}",
                    )
                )
            for proof in item.get("code_validation", []):
                deps.add(("code_validation", proof["dependency"]))
                deps.update(("observation", source) for source in proof["evidence"])
            for span in item.get("evidence", []):
                deps.add(("observation", span["observation"]))
        return [{"kind": k, "id": v} for k, v in sorted(deps)]

    def _fetch(
        self, who: dict[str, Any], args: dict[str, Any], decision: Decision, receipt: str
    ) -> tuple[bytes, dict[str, Any], list[dict[str, str]]]:
        start, end = args["start_byte"], args["end_byte"]
        if end <= start or end - start > 16384:
            raise LocalError("invalid_range")
        at = decision.evaluated_ms
        if args["kind"] == "observation":
            row = self.db.execute(
                "SELECT * FROM observations WHERE tenant=? AND project=? AND id=?",
                (who["tenant"], args["project"], args["reference"]),
            ).fetchone()
            if row is None or not self.s._visible(who, row, at):
                raise LocalError("unavailable")
            raw = self._blob(row)
            authority = "observed_episode"
            deps = [{"kind": "observation", "id": row["id"]}]
        else:
            row = self.k._revision(who["tenant"], args["reference"], args["project"])
            state, quarantine = self.k._state(who["tenant"], row["id"], 9007199254740991)
            if not self.k._available(who, row, at) or quarantine:
                raise LocalError("unavailable")
            if state != "accepted":
                self.s._subject_auth(
                    self.s._token("credential", tenant=who["tenant"], principal=who["principal"]),
                    "review",
                    args["project"],
                    at,
                )
            raw = json.loads(row["body"])["text"].encode()
            authority = "revision_evidence_only"
            deps = [{"kind": "revision", "id": row["id"]}]
        if end > len(raw):
            raise LocalError("invalid_range")
        try:
            raw[:start].decode()
            excerpt = raw[start:end].decode()
        except UnicodeDecodeError as exc:
            raise LocalError("invalid_range") from exc
        count, usage = counter(args["tokenizer"])
        result = self._base(args, decision, receipt, usage)
        result.update(
            status="partial",
            reason="evidence_excerpt_not_a_briefing",
            reference=args["reference"],
            authority=authority,
            excerpt=excerpt,
            start_byte=start,
            end_byte=end,
            source_bytes=len(raw),
            source_hash=hashlib.sha256(raw).hexdigest(),
        )
        body, used = counted(result, count)
        if used > args["max_output_tokens"]:
            used = least_budget(result, used, lambda packet: counted(packet, count)[1])
            result.update(status="budget_insufficient", excerpt="", minimum_required_tokens=used)
            result["usage"]["budget_compliant"] = False
            body, used = counted(result, count)
            deps = []
        return (
            body,
            {
                "status": result["status"],
                "usage": {**result["usage"], "output_tokens": used, "serialized_bytes": len(body)},
                "operation": "fetch",
            },
            deps,
        )
