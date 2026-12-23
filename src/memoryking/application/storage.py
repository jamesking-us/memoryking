"""The storage port's dialect: the few expressions SQLite and PostgreSQL spell differently.

Everything else the store and its adapters write is portable SQL: `?` placeholders
(the PostgreSQL facade binds them), `ON CONFLICT` upserts, and the JSON table function
`json_each`, which the PostgreSQL schema defines. A backend hands its dialect to the
store, and no adapter may emit engine-specific syntax: the PostgreSQL facade refuses it
rather than translating it, so a new divergence is a test failure, not a regex.
"""

from __future__ import annotations

from typing import Protocol

# Upsert targets: the full column list and the conflict key for each table that is
# written with "insert or replace" semantics. Both engines accept the generated SQL.
UPSERTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "grants": (
        ("tenant", "principal", "project", "capabilities", "starts", "expires"),
        ("tenant", "principal", "project"),
    ),
    "credential_generations": (
        ("tenant", "principal", "generation"),
        ("tenant", "principal"),
    ),
    "projection_items": (
        (
            "tenant",
            "observation",
            "incarnation",
            "generation",
            "source_revision",
            "blob_hash",
            "byte_count",
        ),
        ("tenant", "observation"),
    ),
    "code_policies": (
        (
            "tenant",
            "revision",
            "repository",
            "origin",
            "version",
            "impact",
            "dependencies",
            "evidence",
            "actor",
        ),
        ("tenant", "revision"),
    ),
    "source_trust": (
        ("tenant", "project", "source", "level", "decided_by", "decided"),
        ("tenant", "project", "source"),
    ),
    "pins": (
        ("tenant", "project", "kind", "target", "pinned_by", "pinned"),
        ("tenant", "project", "kind", "target"),
    ),
    "unreviewed_tier": (
        ("tenant", "project", "enabled", "decided_by", "decided"),
        ("tenant", "project"),
    ),
    "code_validations": (
        (
            "tenant",
            "incarnation",
            "revision",
            "snapshot",
            "policy",
            "state",
            "evidence",
            "expires",
            "reason",
            "generation",
        ),
        ("tenant", "incarnation", "revision", "snapshot", "policy"),
    ),
}


def upsert(table: str) -> str:
    """INSERT ... ON CONFLICT (keys) DO UPDATE for a registered table; portable SQL."""
    columns, keys = UPSERTS[table]
    assignments = ",".join(f"{c}=EXCLUDED.{c}" for c in columns if c not in keys)
    placeholders = ",".join("?" for _ in columns)
    return (
        f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT ({','.join(keys)}) DO UPDATE SET {assignments}"
    )


def insert_ignore(table: str, columns: str) -> str:
    """INSERT ... ON CONFLICT DO NOTHING over the named comma-separated columns; portable SQL."""
    placeholders = ",".join("?" for _ in columns.split(","))
    return f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"


class Dialect(Protocol):
    name: str

    def lexical_match(self) -> str:
        """A predicate over the `lexical` table with one `?` bound to the query string."""
        ...

    def lexical_boolean(self) -> str:
        """A predicate over `lexical` with one `?` bound to a `lexical_expression` string."""
        ...

    def lexical_expression(self, groups: list[list[str]]) -> str:
        """Every group must match; a group matches when any of its words does.

        Words are lowercase letter-and-digit tokens from the lexicon, so quoting is the
        only escaping an engine needs."""
        ...

    def lexical_any(self, groups: list[list[str]]) -> str:
        """As `lexical_expression`, the other way round: one group is enough, and a group
        matches when all of its words do."""
        ...

    def lexical_prefixes(self, groups: list[list[tuple[str, bool]]]) -> str:
        """As `lexical_expression`, for a `lexical_boolean` predicate, where a word marked True
        matches every indexed token that starts with it (a prefix) and one marked False only
        itself."""
        ...

    def byte_length(self, expression: str) -> str:
        """The byte length of a text column."""
        ...


class SQLiteDialect:
    name = "sqlite"

    def lexical_match(self) -> str:
        return "lexical MATCH ?"

    def lexical_boolean(self) -> str:
        return "lexical MATCH ?"

    def lexical_expression(self, groups: list[list[str]]) -> str:
        return " AND ".join(
            "(" + " OR ".join('"' + word.replace('"', '""') + '"' for word in group) + ")"
            for group in groups
        )

    def lexical_any(self, groups: list[list[str]]) -> str:
        return " OR ".join(
            "(" + " AND ".join('"' + word.replace('"', '""') + '"' for word in group) + ")"
            for group in groups
        )

    def lexical_prefixes(self, groups: list[list[tuple[str, bool]]]) -> str:
        return " AND ".join(
            "("
            + " OR ".join(
                '"' + word.replace('"', '""') + '"' + ("*" if prefix else "")
                for word, prefix in group
            )
            + ")"
            for group in groups
        )

    def byte_length(self, expression: str) -> str:
        return f"length(CAST({expression} AS BLOB))"


class PostgresDialect:
    name = "postgresql"

    def lexical_match(self) -> str:
        # Retrieval sends quoted terms joined by OR; websearch_to_tsquery keeps that
        # meaning (any term matches) where phraseto_tsquery would demand the phrase.
        return "to_tsvector('simple',text) @@ websearch_to_tsquery('simple',?)"

    def lexical_boolean(self) -> str:
        return "to_tsvector('simple',text) @@ to_tsquery('simple',?)"

    def lexical_expression(self, groups: list[list[str]]) -> str:
        return " & ".join(
            "(" + " | ".join("'" + word.replace("'", "''") + "'" for word in group) + ")"
            for group in groups
        )

    def lexical_any(self, groups: list[list[str]]) -> str:
        return " | ".join(
            "(" + " & ".join("'" + word.replace("'", "''") + "'" for word in group) + ")"
            for group in groups
        )

    def lexical_prefixes(self, groups: list[list[tuple[str, bool]]]) -> str:
        return " & ".join(
            "("
            + " | ".join(
                "'" + word.replace("'", "''") + "'" + (":*" if prefix else "")
                for word, prefix in group
            )
            + ")"
            for group in groups
        )

    def byte_length(self, expression: str) -> str:
        return f"octet_length({expression})"
