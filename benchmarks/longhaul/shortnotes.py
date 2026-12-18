"""A synthetic store of an agent's short notes, and a probe of `recall` on it (roadmap P13-3).

No agent and no model. A field report described a store unlike the benchmark's histories: no
hooks and no conversation records, only what an agent wrote through the memory tools
(`remember` with a `source`), about 2,300 notes over three months, most of them short. This
module makes a store of that shape from a seed, and a probe of 24 questions of five kinds with
the records each needs:

    single      one fact, stated once in one note
    changed     a fact stated and later changed (once or twice); the newest value should come first
    reworded    one fact, asked in words the note does not use
    adding_up   a question answered by several notes together, each holding one part
    never       a question about something no note mentions; the right answer is nothing

The shape follows the field report (scaled when `--notes` is not 2,295): of 2,295 notes,
1,567 under 2,000 characters, 718 of 2,000 to 16,000 and 10 of 16,000 to 64,000; by month
150, 852 and 1,293; 1,204 distinct sources, most with one note, the largest with 224. The
text is generated from a fixed vocabulary of one software project, so the words of a question
are common in the store, as an agent's own notes make them. The planted facts are written by
hand (`FACTS`); which of them a seed uses, where they sit in time, which notes repeat a
question's words without answering it, and every filler note come from the seed.

Each note is written as an agent writes it: the lean `remember` tool through the client, with
its source and its day as observed time, on a store whose clock is moved to that day.

The probe asks each question once with the lean `recall` tool at its defaults (the question as
the query, budget 6,000 tokens) and once with the lean `grep` tool at its defaults, with the
words written beside each question before any result was read (the subject an agent would
search for). A needed record is *found* when its planted sentence is in the text (compared on
letters and digits). Per kind:

    single, reworded   found: the needed sentence is in the text
    changed            current first: the newest value's sentence is in the text, before any
                       earlier value's; also counted: the newest shown at all
    adding_up          found: every part is in the text; also counted: parts shown of all parts
    never              right: the reply says no relevant memory was found and quotes no record
                       (`recall`), or lists no line (`grep`)

What this is not: a synthetic store, not the field store; a scripted reader, not an agent. It
says what reached the reader, not whether an agent would use it, and nothing about real-task
quality.

    python benchmarks/longhaul/shortnotes.py --seeds 1 2 3 --work /tmp/p13-3/notes [--json FILE]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "benchmarks") not in sys.path:
    sys.path.insert(0, str(ROOT / "benchmarks"))

KINDS = ("single", "changed", "reworded", "adding_up", "never")
#: Questions of each kind in one probe: the field report's 24 (about 8, 6, 4, 3 and 3).
PER_KIND = {"single": 8, "changed": 6, "reworded": 4, "adding_up": 3, "never": 3}
FIELD_NOTES = 2295
#: Notes by size band (characters) and by month, in the field store.
FIELD_SIZES = ((1567, 300, 1999), (718, 2000, 16000), (10, 16001, 64000))
FIELD_MONTHS = (150, 852, 1293)
FIELD_SOURCES = 1204
#: The sources that hold many notes, as an agent names them; the rest hold one to a few.
BIG_SOURCES = (
    ("agent", 224),
    ("user", 96),
    ("pytest", 71),
    ("git", 58),
    ("ci", 44),
    ("review", 31),
    ("deploy", 25),
    ("docs", 18),
)
START = datetime(2026, 6, 1, tzinfo=timezone.utc)
MONTH_DAYS = (30, 31, 31)
DAY_MS = 86_400_000
PROJECT = "larkspur"
AGENT = "agent-notes"
USER = "owner"
RECALL_BUDGET = 6000  # the lean `recall` default
DEFAULT_SEEDS = (1, 2, 3)
#: Seeds kept back for a score after the change is fixed (refused unless named with --fresh).
RESERVED_SEEDS = (41, 42, 43)


# --------------------------------------------------------------------------- the planted facts


@dataclass(frozen=True)
class Fact:
    """A question and the sentences that answer it.

    `statements` are the sentences in time order: one for most kinds, the successive values
    of a changed fact, or the parts of an adding-up question. `near` are sentences that share
    the question's words and do not answer it; they are written into newer notes."""

    key: str
    kind: str
    question: str
    grep: str
    statements: tuple[str, ...] = ()
    near: tuple[str, ...] = ()
    #: For a never-discussed question: words no note may hold (checked by `generate`).
    absent: tuple[str, ...] = ()


FACTS: tuple[Fact, ...] = (
    # single: one note states it
    Fact(
        "warehouse-export",
        "single",
        "What time does the nightly warehouse export run?",
        "warehouse export",
        ("Moved the nightly warehouse export to 02:40 UTC so it no longer overlaps the backup window.",),
        (
            "The warehouse export failed again overnight because a column was renamed; reran it by hand.",
            "Nightly export jobs now log their row counts so a short export is easy to spot.",
            "Checked the warehouse export output for the finance team; totals match the dashboard.",
        ),
    ),
    Fact(
        "search-port",
        "single",
        "Which port does the staging search cluster listen on?",
        "search cluster",
        ("The staging search cluster listens on port 9412 because the default port is blocked by the shared firewall rule.",),
        (
            "Restarted the staging search cluster after the disk filled up; reindex took twenty minutes.",
            "The search cluster in staging needs more memory before the next load test.",
        ),
    ),
    Fact(
        "reset-links",
        "single",
        "How long are password reset links valid?",
        "reset links",
        ("Password reset links now expire after 35 minutes, as the security review asked.",),
        (
            "Users reported password reset emails landing in spam; switched the sender domain.",
            "The password reset page now shows a clearer error when the link was already used.",
        ),
    ),
    Fact(
        "attachment-size",
        "single",
        "What is the maximum attachment size users can upload?",
        "attachment",
        ("Raised the upload limit for attachments to 48 MB; larger files are rejected with a clear message.",),
        (
            "Attachment uploads from the mobile app retry three times before showing an error.",
            "Users can now upload attachments by dragging them onto the job page.",
        ),
    ),
    Fact(
        "fallback-locale",
        "single",
        "Which locale is used when a translation is missing?",
        "translation",
        ("When a string has no translation the app falls back to en-GB, not en-US, as the user asked.",),
        (
            "Translation files are now loaded lazily so the first page renders faster.",
            "A missing translation key is logged once per release instead of on every request.",
        ),
    ),
    Fact(
        "webhook-retries",
        "single",
        "How many retries does the webhook delivery worker make?",
        "webhook delivery",
        ("Webhook delivery now gives up after 7 retries with exponential backoff capped at ten minutes.",),
        (
            "Webhook delivery failures are now listed on the integrations page for each customer.",
            "The webhook delivery worker was stuck on one slow endpoint; added a per-request timeout.",
        ),
    ),
    Fact(
        "provider-timeout",
        "single",
        "What timeout did we set for the payment provider calls?",
        "payment provider",
        ("Calls to the payment provider use a 12 second timeout because the old 30 seconds held worker threads too long.",),
        (
            "The payment provider sandbox was down this morning, so the billing tests were skipped.",
            "Payment provider webhooks are verified with the signing secret before anything is stored.",
        ),
    ),
    Fact(
        "crash-reports",
        "single",
        "Where are the mobile crash reports sent?",
        "crash reports",
        ("Mobile crash reports go to the self-hosted collector at crash.internal, not to the vendor service.",),
        (
            "Grouped the mobile crash reports by release; the top crash is in the offline sync code.",
            "Crash reports from old app versions are ignored after ninety days.",
        ),
    ),
    Fact(
        "release-branch",
        "single",
        "Which branch are release builds made from?",
        "release builds",
        ("Release builds are cut from the release-stable branch only, and main is never shipped directly.",),
        (
            "Release builds now attach the changelog to the tag automatically.",
            "A release build failed because the signing step ran before the version bump.",
        ),
    ),
    Fact(
        "admin-idle",
        "single",
        "What is the idle timeout for admin dashboard sessions?",
        "idle",
        ("Admin dashboard sessions end after 20 minutes idle, while regular users keep 8 hours.",),
        (
            "The admin dashboard now shows who else is viewing the same customer.",
            "Session tokens for the admin dashboard are rotated on every privilege change.",
        ),
    ),
    Fact(
        "calendar-poll",
        "single",
        "How often does the calendar sync poll for changes?",
        "calendar sync",
        ("Calendar sync polls every 4 minutes per account and backs off to 30 minutes for accounts idle a week.",),
        (
            "Calendar sync created duplicate events for one customer; fixed the event id mapping.",
            "Calendar sync errors are now shown to the user with a button to reconnect.",
        ),
    ),
    Fact(
        "tracing-rate",
        "single",
        "What sample rate do we use for tracing in production?",
        "tracing",
        ("Production tracing samples 3 percent of requests, and every request that fails is kept.",),
        (
            "Tracing headers are now passed through the queue so a job links to its request.",
            "Added tracing to the export workers to find where the time goes.",
        ),
    ),
    Fact(
        "invoice-index",
        "single",
        "Which database index fixed the slow invoice list?",
        "invoice list",
        ("The slow invoice list was fixed by a composite index on account_id and issued_at in migration 0187.",),
        (
            "The invoice list now pages by cursor instead of offset.",
            "Invoice list filters by status were wrong for credit notes; fixed and tested.",
        ),
    ),
    Fact(
        "api-signoff",
        "single",
        "Who has to approve changes to the public API?",
        "public API",
        ("Changes to the public API need sign-off from the platform lead before merge, the user said.",),
        (
            "The public API docs are generated from the route definitions on every release.",
            "Added two fields to the public API job response; old clients ignore them.",
        ),
    ),
    # changed: stated, then changed later; the last statement is current
    Fact(
        "db-pool",
        "changed",
        "What is the connection pool size for the production database?",
        "pool",
        (
            "Set the production database connection pool size to 20.",
            "Raised the production database connection pool to 35 after the timeouts on Monday.",
        ),
        (
            "Production database connections spiked during the import; the pool held.",
            "The staging database pool is smaller than production on purpose.",
        ),
    ),
    Fact(
        "ci-node",
        "changed",
        "Which Node version does CI use?",
        "node",
        (
            "CI runs the web build on Node 18.",
            "Moved CI to Node 20 after the lockfile change.",
            "CI now pins Node 22.4 to match the production image.",
        ),
        (
            "The Node build in CI caches the package store between runs.",
            "A CI job failed because the Node image was pulled during an outage.",
        ),
    ),
    Fact(
        "free-plan",
        "changed",
        "How many projects does the free plan allow?",
        "free plan",
        (
            "The free plan allows 3 projects per workspace.",
            "Product changed the free plan to allow 5 projects per workspace.",
        ),
        (
            "Free plan users now see an upgrade banner when they invite a fourth member.",
            "The free plan page copy was updated by marketing.",
        ),
    ),
    Fact(
        "deploy-day",
        "changed",
        "Which day do we deploy to production?",
        "deploys",
        (
            "Production deploys happen on Tuesdays after the standup.",
            "Production deploys moved to Wednesdays because of the Tuesday support load.",
        ),
        (
            "Production deploys are paused during the holiday freeze.",
            "Two production deploys were rolled back this month, both for migrations.",
        ),
    ),
    Fact(
        "digest-batch",
        "changed",
        "What batch size does the email digest sender use?",
        "digest",
        (
            "The email digest sender works in batches of 500 recipients.",
            "Cut the email digest batch size to 200 after the provider throttled us.",
        ),
        (
            "The weekly email digest now skips users who opened the app that day.",
            "Email digest templates were moved into the notifications package.",
        ),
    ),
    Fact(
        "avatars",
        "changed",
        "Where do we store user avatars?",
        "avatars",
        (
            "User avatars are stored in the main uploads bucket.",
            "Moved user avatars to the separate avatars-public bucket so they can be cached.",
        ),
        (
            "User avatars are resized to three sizes on upload.",
            "Broken avatars on the team page came from an expired signed link.",
        ),
    ),
    Fact(
        "rate-limit",
        "changed",
        "What is the API rate limit per key?",
        "rate limit",
        (
            "API keys are limited to 600 requests a minute.",
            "Lowered the API rate limit to 300 requests a minute per key after the scraping incident.",
            "Set the API rate limit back up to 450 requests a minute per key for paying accounts.",
        ),
        (
            "The API rate limit headers were missing on error responses; added them.",
            "Rate limit counters are kept in the cache, not the database.",
        ),
    ),
    Fact(
        "audit-retention",
        "changed",
        "How long do we keep audit logs?",
        "audit log",
        (
            "Audit logs are kept for 90 days.",
            "Audit log retention was extended to 400 days for the enterprise contract.",
        ),
        (
            "The audit log now records who exported customer data.",
            "Audit log pages load slowly for large accounts; added an index.",
        ),
    ),
    Fact(
        "scheduler-flag",
        "changed",
        "Which feature flag turns on the new scheduler?",
        "scheduler flag",
        (
            "The new scheduler is behind the sched_v2 feature flag.",
            "Renamed the new scheduler feature flag to scheduler_next, and sched_v2 is gone.",
        ),
        (
            "The new scheduler assigns technicians by distance first, then by skill.",
            "Feature flags are now cleaned up at the end of each quarter.",
        ),
    ),
    # reworded: the note does not use the question's words
    Fact(
        "grandfathered",
        "reworded",
        "Do old subscribers pay the new rates?",
        "subscribers",
        ("Customers still on the legacy tier keep their grandfathered price until renewal.",),
    ),
    Fact(
        "sms-reminders",
        "reworded",
        "Do we still notify customers by SMS before a visit?",
        "SMS",
        ("We stopped sending texts for appointment reminders; only email and push remain.",),
    ),
    Fact(
        "background-reports",
        "reworded",
        "Why are large exports done asynchronously?",
        "asynchronously",
        ("Heavy report generation is pushed to the background queue so the web tier stays responsive.",),
    ),
    Fact(
        "money-reviewers",
        "reworded",
        "How many approvals does a billing change need?",
        "approvals",
        ("Anything that touches money needs two reviewers before it lands.",),
    ),
    Fact(
        "restore-drill",
        "reworded",
        "Do we test our backups?",
        "backups",
        ("The overnight copy of the main database is restored once a month to check that it actually works.",),
    ),
    Fact(
        "schema-tenants",
        "reworded",
        "How is each customer's data kept apart?",
        "customer data",
        ("Tenants are separated by a schema per account, not by a column.",),
    ),
    # adding up: several notes, one part each
    Fact(
        "mobile-locales",
        "adding_up",
        "Which locales has the mobile app added so far?",
        "locale",
        (
            "Added the Danish locale to the mobile app.",
            "The Brazilian Portuguese locale shipped in the mobile app today.",
            "The Finnish locale is now in the mobile app, with translations from the agency.",
            "Added the Polish locale to the mobile app after the pilot customer asked.",
        ),
        ("The mobile app reads the locale from the device unless the user picked one.",),
    ),
    Fact(
        "security-review",
        "adding_up",
        "Which third-party services did the security review flag?",
        "security review",
        (
            "The security review flagged the PDF rendering service for outdated TLS.",
            "The security review also flagged the analytics snippet for collecting IP addresses.",
            "Another item from the security review: the SMS gateway keeps message bodies for 30 days.",
        ),
        ("The security review is scheduled for the second week of the month.",),
    ),
    Fact(
        "incidents",
        "adding_up",
        "What production incidents have we had?",
        "incident",
        (
            "Incident: production checkout returned 502 errors for 14 minutes after a bad config push.",
            "Incident: production search was down for 40 minutes while the cluster rebalanced.",
            "Incident: notifications in production were delayed for two hours because the queue consumer was stuck.",
        ),
        ("Incident reviews now go in the shared runbook folder.",),
    ),
    Fact(
        "deprecated-endpoints",
        "adding_up",
        "Which endpoints were deprecated in the v2 API?",
        "deprecated",
        (
            "Deprecated GET /v2/jobs/search in favour of the filter endpoint.",
            "Deprecated POST /v2/invoices/bulk; clients must batch through the import endpoint.",
            "Deprecated the /v2/users/me/settings endpoint, which the mobile app no longer calls.",
        ),
        ("The v2 API changelog lists every endpoint change with its date.",),
    ),
    Fact(
        "suite-speed",
        "adding_up",
        "What did we change to speed up the test suite?",
        "test suite",
        (
            "Sped up the test suite by running the database tests on a tmpfs.",
            "Test suite speedup: split the integration tests across 4 CI shards.",
            "Cached the compiled assets between test runs, and the suite is 3 minutes faster.",
        ),
        ("The test suite flaked twice on the calendar tests this week.",),
    ),
    # never discussed: no note mentions it
    Fact(
        "never-k8s",
        "never",
        "Did we decide on a Kubernetes autoscaling policy for the workers?",
        "Kubernetes",
        absent=("kubernetes", "autoscaling"),
    ),
    Fact(
        "never-gdpr",
        "never",
        "What is our GDPR erasure process for customers?",
        "GDPR",
        absent=("gdpr", "erasure"),
    ),
    Fact(
        "never-terraform",
        "never",
        "Which Terraform module manages the disaster recovery setup?",
        "Terraform",
        absent=("terraform", "disaster"),
    ),
    Fact(
        "never-graphql",
        "never",
        "Have we load tested the GraphQL endpoint?",
        "GraphQL",
        absent=("graphql",),
    ),
    Fact(
        "never-darkmode",
        "never",
        "What did the user say about dark mode in the mobile app?",
        "dark mode",
        absent=("dark",),
    ),
    Fact(
        "never-accessibility",
        "never",
        "Which accessibility audit findings are still open?",
        "accessibility",
        absent=("accessibility",),
    ),
)


# ------------------------------------------------------------------------------ the filler

COMPONENTS: dict[str, dict[str, tuple[str, ...]]] = {
    "billing": {
        "things": ("invoice", "subscription", "proration", "credit note", "payment", "refund", "tax line", "billing run"),
        "paths": ("billing-invoices", "billing-subscriptions", "billing-proration", "billing-tax", "billing-refunds"),
    },
    "auth": {
        "things": ("login", "session token", "single sign-on", "password reset", "two-factor code", "invite link"),
        "paths": ("auth-login", "auth-sessions", "auth-sso", "auth-passwords", "auth-invites"),
    },
    "scheduler": {
        "things": ("job assignment", "technician route", "time slot", "recurring visit", "dispatch board"),
        "paths": ("scheduler-assign", "scheduler-routes", "scheduler-slots", "scheduler-recurring"),
    },
    "export": {
        "things": ("CSV export", "warehouse export", "report", "export job", "data feed", "spreadsheet download"),
        "paths": ("export-csv", "export-warehouse", "export-reports", "export-feeds"),
    },
    "notifications": {
        "things": ("email digest", "push notification", "reminder", "email template", "notification queue"),
        "paths": ("notify-email", "notify-push", "notify-digest", "notify-templates"),
    },
    "search": {
        "things": ("search index", "search cluster", "reindex", "search query", "ranking"),
        "paths": ("search-index", "search-query", "search-cluster", "search-ranking"),
    },
    "mobile": {
        "things": ("mobile app", "offline sync", "app release", "crash", "photo upload", "mobile build"),
        "paths": ("mobile-sync", "mobile-release", "mobile-photos", "mobile-build", "mobile-crashes"),
    },
    "dashboard": {
        "things": ("admin dashboard", "chart", "customer page", "job page", "settings page"),
        "paths": ("web-dashboard", "web-charts", "web-settings", "web-customers"),
    },
    "api": {
        "things": ("public API", "API key", "rate limit", "endpoint", "API version", "webhook"),
        "paths": ("api-routes", "api-keys", "api-limits", "api-webhooks", "api-versions"),
    },
    "database": {
        "things": ("migration", "database index", "connection pool", "read replica", "query plan", "database backup"),
        "paths": ("db-migrations", "db-indexes", "db-pool", "db-replicas", "db-backups"),
    },
    "ci": {
        "things": ("CI pipeline", "test suite", "flaky test", "build cache", "lint step", "CI job"),
        "paths": ("ci-pipeline", "ci-cache", "ci-lint", "ci-shards"),
    },
    "deploy": {
        "things": ("production deploy", "staging deploy", "canary", "rollback", "release build", "config push"),
        "paths": ("deploy-prod", "deploy-staging", "deploy-canary", "deploy-rollback"),
    },
    "observability": {
        "things": ("alert", "metric", "error log", "tracing", "uptime check", "dashboard panel"),
        "paths": ("obs-alerts", "obs-metrics", "obs-logs", "obs-tracing"),
    },
    "sync": {
        "things": ("calendar sync", "webhook delivery", "integration", "contact import", "sync worker"),
        "paths": ("sync-calendar", "sync-webhooks", "sync-integrations", "sync-imports"),
    },
    "storage": {
        "things": ("attachment", "upload", "thumbnail", "storage bucket", "signed link", "file preview"),
        "paths": ("storage-uploads", "storage-thumbs", "storage-buckets", "storage-links"),
    },
    "localization": {
        "things": ("translation", "locale", "date format", "currency format", "string catalog"),
        "paths": ("l10n-strings", "l10n-locales", "l10n-formats"),
    },
}

VERBS = (
    "Fixed", "Changed", "Refactored", "Checked", "Updated", "Reviewed", "Tested", "Cleaned up",
    "Investigated", "Simplified", "Documented", "Measured", "Rewrote", "Moved", "Split",
)
TODO = ("fix", "change", "refactor", "check", "update", "review", "test", "clean up", "simplify", "rewrite", "split")
PROBLEMS = (
    "a race between two workers", "an off-by-one in the paging", "a missing null check",
    "a stale cache entry", "a timezone conversion", "a slow query", "a wrong default",
    "an unhandled timeout", "a retry loop that never stopped", "a permissions check that was skipped",
    "a memory leak in the worker", "a typo in the config", "duplicate rows after a retry",
    "a missing database index", "an encoding problem with accented names",
)
OUTCOMES = (
    "Tests pass.", "All tests pass locally and in CI.", "Will watch it in staging tomorrow.",
    "The user confirmed the fix.", "Left a note in the pull request.", "Needs a follow-up next week.",
    "No change in behaviour for existing customers.", "Rolled out to staging first.",
    "Measured again afterwards and it is about twice as fast.", "Asked the user before merging.",
)
ENVS = ("staging", "production", "the preview environment", "local development")
WHEN = ("before the release", "this week", "after the migration", "next sprint", "before Friday", "when the user is back")
NUMBERS = (2, 3, 4, 5, 6, 8, 10, 12, 15, 16, 20, 24, 25, 30, 40, 45, 50, 60, 64, 75, 90, 100, 120, 128, 200, 250, 500)
TOOLS = ("pytest", "the linter", "the type checker", "the migration check", "the build", "the e2e suite")
ERRORS = (
    "a connection reset", "an import error", "a timeout after 60 seconds", "a missing environment variable",
    "a lock wait timeout", "an assertion about the row count", "a 502 from the gateway", "a flaky selector",
)

TEMPLATES = (
    "{verb} the {thing} in {path}: the cause was {problem}. {outcome}",
    "{verb} {problem} in the {component} {thing}. {outcome}",
    "The {thing} in {env} was slow again; {problem} looks like the reason. {outcome}",
    "Decided with the user to keep the {thing} as it is {when} and revisit the {component} later.",
    "Next: {lower_verb} the {thing} {when}, then check the {other} in {env}.",
    "{tool} failed with {error} while testing the {thing}; it passed on the second run.",
    "The user asked for the {thing} to show clearer errors, so the {component} code now explains what went wrong.",
    "Measured the {thing}: {n} ms on average in {env}, down from {m} ms.",
    "Added {n} tests for the {thing} covering {problem}.",
    "Opened a ticket to {lower_verb} the {thing} because of {problem}.",
    "The {component} {thing} now handles {problem} without failing the whole job.",
    "Paired with the user on the {thing}; we agreed the {other} change can wait {when}.",
    "Note for later: the {thing} and the {other} share a helper, so a change to one affects the other.",
    "{verb} the {thing} config for {env}; the value is now {n}.",
    "Reverted yesterday's change to the {thing} because it broke the {other}.",
)


@dataclass
class Note:
    """One note as the agent wrote it, with the planted sentences it carries."""

    text: str
    source: str
    observed_ms: int
    planted: list[tuple[str, int]] = field(default_factory=list)  # (fact key, statement index)


@dataclass
class Store:
    seed: int
    notes: list[Note]
    facts: list[Fact]

    def needed(self) -> dict[str, list[int]]:
        """For each fact key, the note indexes that hold its statements, in statement order."""
        out: dict[str, list[int]] = {}
        for n, note in enumerate(self.notes):
            for key, index in note.planted:
                spots = out.setdefault(key, [])
                while len(spots) <= index:
                    spots.append(-1)
                spots[index] = n
        return out


# The words of an agent's ordinary prose, beside the project's own: a real store holds nearly
# every common word of a question somewhere (the field store's 2,295 notes did), so a question's
# general words must be common here too. Sentences of this kind are a share of the filler.
NOUNS = (
    "time", "day", "week", "month", "size", "limit", "user", "customer", "account", "team", "change",
    "version", "value", "setting", "default", "number", "rate", "key", "file", "list", "page", "service",
    "process", "policy", "decision", "approval", "review", "plan", "step", "setup", "module", "worker",
    "request", "response", "error", "warning", "message", "branch", "commit", "release", "build", "test",
    "run", "job", "queue", "batch", "store", "copy", "record", "field", "column", "row", "table", "endpoint",
    "service", "system", "tool", "script", "command", "note", "question", "answer", "reason", "risk",
    "issue", "incident", "finding", "audit", "load", "speed", "cost", "price", "plan", "tier", "mode",
    "option", "flag", "feature", "screen", "button", "link", "label", "section", "group", "owner", "lead",
)
GENERAL_VERBS = (
    "keeps", "makes", "sets", "uses", "needs", "allows", "sends", "stores", "checks", "changes",
    "moves", "adds", "removes", "shows", "hides", "opens", "closes", "starts", "stops", "runs",
    "manages", "handles", "approves", "rejects", "decides", "tests", "loads", "calls", "polls",
    "notifies", "pays", "says", "asks", "expects", "covers", "follows", "replaces", "breaks",
)
ADJECTIVES = (
    "new", "old", "current", "previous", "large", "small", "slow", "fast", "valid", "invalid",
    "maximum", "minimum", "missing", "extra", "open", "closed", "main", "separate", "shared",
    "public", "private", "manual", "automatic", "nightly", "weekly", "daily", "long", "short",
    "still", "last", "first", "next", "same", "different", "simple", "clear", "safe", "risky",
)
GENERAL = (
    "The {adj} {noun} {verb} the {noun2} for each {noun3}, which is what the user expects.",
    "We still need a {adj} {noun} before the {noun2} {verb} anything.",
    "Asked whether the {noun} {verb} the {adj} {noun2}; the answer was not clear yet.",
    "Kept the {adj} {noun} as it is because the {noun2} {verb} it {when}.",
    "The {noun} {verb} a {adj} {noun2} every {noun3}, so watch the {noun4}.",
    "Not sure how often the {noun} {verb} the {noun2}; checking with the {noun3} owner.",
    "How long the {adj} {noun} stays valid depends on the {noun2} {noun3}.",
    "Made the {noun} {adj} so the {noun2} no longer {verb} the {noun3}.",
)


def _general(rng: random.Random) -> str:
    text = rng.choice(GENERAL).format(
        adj=rng.choice(ADJECTIVES),
        noun=rng.choice(NOUNS),
        noun2=rng.choice(NOUNS),
        noun3=rng.choice(NOUNS),
        noun4=rng.choice(NOUNS),
        verb=rng.choice(GENERAL_VERBS),
        when=rng.choice(WHEN),
    )
    return text[0].upper() + text[1:]


def _sentence(rng: random.Random, topics: list[str] | None = None) -> str:
    """One sentence of a note about `topics` (components; any when None)."""
    if rng.random() < 0.35:
        return _general(rng)
    component = rng.choice(topics or list(COMPONENTS))
    vocab = COMPONENTS[component]
    other_component = COMPONENTS[rng.choice(list(COMPONENTS))]
    verb = rng.choice(VERBS)
    n = rng.choice(NUMBERS)
    text = rng.choice(TEMPLATES).format(
        verb=verb,
        lower_verb=rng.choice(TODO),
        thing=rng.choice(vocab["things"]),
        other=rng.choice(other_component["things"]),
        path=rng.choice(vocab["paths"]).replace("-", "/") + rng.choice((".py", ".ts", ".sql", "")),
        problem=rng.choice(PROBLEMS),
        outcome=rng.choice(OUTCOMES),
        component=component,
        env=rng.choice(ENVS),
        when=rng.choice(WHEN),
        tool=rng.choice(TOOLS),
        error=rng.choice(ERRORS),
        n=n,
        m=n * rng.choice((2, 3, 4)),
    )
    return text[0].upper() + text[1:]


def _body(rng: random.Random, chars: int) -> str:
    """Filler text of about `chars` characters: sentences in paragraphs, with headings when long.
    A note is about one component, a long one about up to four, as a session's notes are."""
    topics = rng.sample(list(COMPONENTS), 1 if chars < 2000 else rng.randint(2, 4))
    parts: list[str] = []
    size = 0
    paragraph: list[str] = []
    headings = ("Done:", "Open:", "Findings:", "Notes:", "Next steps:", "Context:")
    while size < chars:
        sentence = _sentence(rng, topics)
        paragraph.append(sentence)
        size += len(sentence) + 1
        if len(paragraph) >= rng.randint(3, 6):
            if chars > 2000 and rng.random() < 0.3:
                parts.append(rng.choice(headings))
            parts.append(" ".join(paragraph))
            paragraph = []
    if paragraph:
        parts.append(" ".join(paragraph))
    return "\n\n".join(parts)


def _log(rng: random.Random, chars: int) -> str:
    """A pasted log or test run: the very long notes of the field store."""
    lines: list[str] = [f"Pasted the output of {rng.choice(TOOLS)} for the record."]
    size = len(lines[0])
    while size < chars:
        component = rng.choice(list(COMPONENTS))
        path = rng.choice(COMPONENTS[component]["paths"]).replace("-", "/")
        kind = rng.random()
        if kind < 0.7:
            line = f"PASSED tests/{path}/test_{rng.choice(COMPONENTS[component]['things']).replace(' ', '_')}.py::test_case_{rng.randint(1, 400)}"
        elif kind < 0.85:
            line = f"WARNING {path}: {rng.choice(PROBLEMS)} ({rng.randint(1, 900)} ms)"
        else:
            line = f"FAILED tests/{path}/test_flow.py::test_{rng.randint(1, 99)} - {rng.choice(ERRORS)}"
        lines.append(line)
        size += len(line) + 1
    return "\n".join(lines)


def _sources(rng: random.Random, total: int, distinct: int) -> list[str]:
    """`total` source names with `distinct` different ones: the big sources hold their share
    (scaled), most of the rest hold one note and a few hold two to six."""
    scale = total / FIELD_NOTES
    out: list[str] = []
    for name, count in BIG_SOURCES:
        out += [name] * max(1, round(count * scale))
    others = max(1, distinct - len(BIG_SOURCES))
    names: list[str] = []
    seen = {name for name, _ in BIG_SOURCES}
    while len(names) < others:
        component = rng.choice(list(COMPONENTS))
        kind = rng.random()
        if kind < 0.45:
            name = f"{rng.choice(COMPONENTS[component]['paths'])}-{rng.choice(('py', 'ts', 'sql', 'md'))}-{rng.randint(1, 99)}"
        elif kind < 0.8:
            name = f"LARK-{rng.randint(100, 4999)}"
        else:
            name = f"pr-{rng.randint(10, 2999)}"
        if name not in seen:
            seen.add(name)
            names.append(name)
    rest = total - len(out)
    out += names[: min(rest, len(names))]
    rest = total - len(out)
    # The remaining notes go to about a quarter of the other sources, a few each.
    repeaters = names[: max(1, len(names) // 4)]
    for _ in range(rest):
        out.append(rng.choice(repeaters))
    rng.shuffle(out)
    return out[:total]


def _times(rng: random.Random, total: int) -> list[int]:
    """Observed days (Unix ms, at midnight as the lean tool records them), by month as in the
    field store, scaled to `total`, in order."""
    shares = [m / FIELD_NOTES for m in FIELD_MONTHS]
    counts = [round(total * s) for s in shares]
    counts[-1] = total - sum(counts[:-1])
    out: list[int] = []
    first = int(START.timestamp() * 1000)
    day0 = 0
    for count, days in zip(counts, MONTH_DAYS, strict=True):
        out += [first + (day0 + rng.randrange(days)) * DAY_MS for _ in range(count)]
        day0 += days
    return sorted(out)


def generate(seed: int, notes: int = FIELD_NOTES) -> Store:
    """The store of one seed: filler notes of the field store's shape, with the facts of a probe
    planted in them (older than most notes) and the sentences near each question in newer ones."""
    rng = random.Random(f"shortnotes-{seed}")
    chosen: list[Fact] = []
    for kind in KINDS:
        pool = [f for f in FACTS if f.kind == kind]
        chosen += rng.sample(pool, PER_KIND[kind])
    times = _times(rng, notes)
    sources = _sources(rng, notes, round(FIELD_SOURCES * notes / FIELD_NOTES))
    sizes: list[tuple[int, int]] = []
    for count, low, high in FIELD_SIZES:
        sizes += [(low, high)] * max(0, round(count * notes / FIELD_NOTES))
    sizes = (sizes + [FIELD_SIZES[0][1:]] * notes)[:notes]
    rng.shuffle(sizes)
    out: list[Note] = []
    for n in range(notes):
        low, high = sizes[n]
        chars = rng.randint(low, high)
        # Within the short band most notes are a few sentences, as an agent writes them.
        if high < 2000:
            chars = min(chars, rng.choice((350, 600, 900, 1300, 1999)))
        text = _log(rng, chars) if low > 16000 else _body(rng, chars)
        out.append(Note(text[: max(high, 200)], sources[n], times[n]))
    # Plant the facts. A planted sentence goes into a short note of its own (written by the
    # agent or the user) or, one time in four, into a long note among other text.
    taken: set[int] = set()
    span = len(out)

    def place(text: str, low: float, high: float, key: str, index: int) -> None:
        for _ in range(1000):
            n = rng.randrange(int(span * low), max(int(span * low) + 1, int(span * high)))
            if n not in taken and len(out[n].text) < 16000:
                break
        taken.add(n)
        note = out[n]
        if rng.random() < 0.25 and len(note.text) >= 2000:
            paragraphs = note.text.split("\n\n")
            at = rng.randrange(len(paragraphs) + 1)
            note.text = "\n\n".join(paragraphs[:at] + [text] + paragraphs[at:])
        else:
            lead = rng.choice(("", "", "Decision: ", "Note: ", "From the user: "))
            note.text = lead + text
            if rng.random() < 0.5:
                note.text += " " + _sentence(rng)
            note.source = rng.choice(("agent", "user", note.source))
        note.planted.append((key, index))

    for fact in chosen:
        if fact.kind == "changed":
            steps = len(fact.statements)
            # Each value is newer than the one before; the current one is not the newest note.
            for i, sentence in enumerate(fact.statements):
                low = 0.02 + 0.6 * i / steps
                place(sentence, low, low + 0.6 / steps, fact.key, i)
        elif fact.kind == "adding_up":
            for i, sentence in enumerate(fact.statements):
                place(sentence, 0.02, 0.8, fact.key, i)
        elif fact.statements:
            place(fact.statements[0], 0.02, 0.6, fact.key, 0)
        # Sentences that share the question's words without answering it, in newer notes.
        for sentence in fact.near:
            for _ in range(rng.randint(2, 4)):
                n = rng.randrange(int(span * 0.5), span)
                note = out[n]
                note.text = note.text + ("\n\n" if len(note.text) > 2000 else " ") + sentence
    store = Store(seed, out, chosen)
    for fact in chosen:
        for word in fact.absent:
            pattern = re.compile(r"\b" + re.escape(word) + r"\b", re.IGNORECASE)
            hits = [n for n, note in enumerate(out) if pattern.search(note.text)]
            if hits:
                raise RuntimeError(f"{fact.key}: {word!r} is in notes {hits[:5]}")
    return store


# ------------------------------------------------------------------------------- saved progress

# The field store also held one long-running task the agent saved progress on (`save_progress`)
# for three months; `resume` on it needed about 13,100 tokens against its default of 12,000.
# A seed's task is saved SAVES times over the three months; each save sends the sections that
# changed, so the others carry over, and its lists grow to the tool's limit of 32 items.
TASK = "larkspur-upkeep"
SAVES = 48
RESUME_BUDGET = 12000  # the lean `resume` default
OBJECTIVE = (
    "Keep the field-service app healthy while the team ships: triage what breaks, fix what is"
    " small, write down what is not, and leave each session's state so the next one can go on."
)


def _item(rng: random.Random, topics: list[str], sentences: int) -> str:
    return " ".join(_sentence(rng, topics) for _ in range(sentences))


def progress(seed: int) -> list[tuple[int, dict[str, Any]]]:
    """The task's saves of one seed: (observed time, lean `save_progress` arguments)."""
    rng = random.Random(f"shortnotes-progress-{seed}")
    first = int(START.timestamp() * 1000)
    days = sum(MONTH_DAYS)
    findings: list[str] = []
    failed: list[dict[str, str]] = []
    constraints: list[str] = []
    blockers: list[str] = []
    saves: list[tuple[int, dict[str, Any]]] = []
    for n in range(SAVES):
        at = first + (n * days // SAVES) * DAY_MS + rng.randint(9, 20) * 3_600_000
        topics = rng.sample(list(COMPONENTS), 2)
        args: dict[str, Any] = {
            "task": TASK,
            "objective": OBJECTIVE,
            "current_state": _item(rng, topics, rng.randint(14, 20)),
            "next_actions": [_item(rng, topics, 2) for _ in range(rng.randint(6, 10))],
        }
        if n == 0 or rng.random() < 0.15:
            constraints = (constraints + [_item(rng, topics, 1) for _ in range(2)])[-10:]
            args["hard_constraints"] = constraints
        if rng.random() < 0.7:
            findings = (findings + [_item(rng, topics, rng.randint(12, 17)) for _ in range(rng.randint(1, 2))])[-32:]
            args["findings"] = findings
        if rng.random() < 0.6:
            failed = (failed + [
                {
                    "action": f"{rng.choice(TODO).capitalize()} the {rng.choice(COMPONENTS[topics[0]]['things'])} {rng.choice(WHEN)}",
                    "outcome": _item(rng, topics, rng.randint(5, 7)),
                    "do_not_repeat_when": f"the {rng.choice(COMPONENTS[topics[1]]['things'])} still has {rng.choice(PROBLEMS)}",
                }
            ])[-32:]
            args["failed_attempts"] = failed
        if rng.random() < 0.25:
            blockers = [_item(rng, topics, 1) for _ in range(rng.randint(0, 3))]
            args["blockers"] = blockers
        saves.append((at, args))
    return saves


def shape(store: Store) -> dict[str, Any]:
    """The store's shape, to compare with the field store's."""
    lengths = [len(n.text) for n in store.notes]
    by_source: dict[str, int] = {}
    for note in store.notes:
        by_source[note.source] = by_source.get(note.source, 0) + 1
    months = [0, 0, 0]
    first = int(START.timestamp() * 1000)
    for note in store.notes:
        day = (note.observed_ms - first) // DAY_MS
        months[0 if day < MONTH_DAYS[0] else 1 if day < sum(MONTH_DAYS[:2]) else 2] += 1
    return {
        "notes": len(lengths),
        "under_2k": sum(1 for x in lengths if x < 2000),
        "2k_16k": sum(1 for x in lengths if 2000 <= x <= 16000),
        "over_16k": sum(1 for x in lengths if x > 16000),
        "months": months,
        "sources": len(by_source),
        "sources_with_one": sum(1 for c in by_source.values() if c == 1),
        "largest_source": max(by_source.values()),
        "characters": sum(lengths),
    }


# ------------------------------------------------------------------------------- the store


def write_store(store: Store, root: Path) -> dict[str, Any]:
    """Seed a MemoryKing store under `root` with the notes, through the lean `remember` tool,
    on a clock moved to each note's day; returns the note ids in order and the time taken."""
    from longhaul.systems import memoryking as mk
    from longhaul.systems.base import Scope
    from memoryking import lean
    from memoryking.sdk import LocalClient

    system = mk.create()
    system.prepare(root)
    started = time.perf_counter()
    saves = progress(store.seed)
    clock = system._start_inprocess(min([n.observed_ms for n in store.notes[:1]] + [saves[0][0]]))
    scope = Scope(USER, PROJECT, AGENT)
    credential = system._credential(scope)
    client = LocalClient(system.socket, credential, PROJECT)
    ids: list[str] = []
    try:
        for n, note in enumerate(store.notes):
            while saves and saves[0][0] <= note.observed_ms:
                when, arguments = saves.pop(0)
                clock.advance_to(when)
                lean.call(client, "save_progress", arguments)
            clock.advance_to(note.observed_ms)
            result = lean.call(
                client,
                "remember",
                {"text": note.text, "source": note.source, "observed_ms": note.observed_ms},
            )
            ids.append(result["observation"])
            if n % 200 == 199:
                assert system.store is not None
                while system.store.drain():
                    pass
        for when, arguments in saves:
            clock.advance_to(when)
            lean.call(client, "save_progress", arguments)
        assert system.store is not None
        while system.store.drain():
            pass
    finally:
        system.close()
    return {"ids": ids, "seconds": round(time.perf_counter() - started, 1)}


# ------------------------------------------------------------------------------- the probe


def flat(text: str) -> str:
    """Letters and digits of `text`, lower case, single spaces: what a sentence is matched on."""
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def at(text: str, sentence: str) -> int:
    return flat(text).find(flat(sentence))


def judge(fact: Fact, text: str, quoted: int, status: str, tool: str) -> dict[str, Any]:
    """The verdict on one reply. `quoted` is how many records (`recall`) or lines (`grep`) it
    holds; `status` is its status line."""
    where = [at(text, s) for s in fact.statements]
    row: dict[str, Any] = {"quoted": quoted, "chars": len(text), "status": status}
    if fact.kind in ("single", "reworded"):
        row["found"] = where[0] >= 0
    elif fact.kind == "changed":
        current, earlier = where[-1], [w for w in where[:-1] if w >= 0]
        row["current_shown"] = current >= 0
        row["earlier_shown"] = bool(earlier)
        row["found"] = current >= 0 and all(current < w for w in earlier)
    elif fact.kind == "adding_up":
        row["parts"] = sum(1 for w in where if w >= 0)
        row["of"] = len(where)
        row["found"] = row["parts"] == len(where)
    else:
        if tool == "recall":
            row["found"] = status == "no_relevant_memory" and quoted == 0
        else:
            row["found"] = quoted == 0
    return row


def _ask(client: Any, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """One lean tool call, asked again once if it ran out of its five seconds (as the error's
    hint tells an agent to do)."""
    from memoryking import lean
    from memoryking.domain.local import LocalError

    try:
        return lean.call(client, tool, arguments)
    except LocalError as exc:
        if exc.code != "release_expired":
            raise
        return lean.call(client, tool, arguments)


def resumed(client: Any) -> dict[str, Any]:
    """The lean `resume` of the seed's task at its default budget: its status, its size, and
    what it left out for the budget, if anything."""
    from memoryking import lean
    from memoryking.domain.local import LocalError

    try:
        result = _ask(client, "resume", {"task": TASK})
    except LocalError as exc:  # a store seeded before the task was added has none
        return {"status": exc.code, "budget": RESUME_BUDGET, "left_out": {}, "text": ""}
    text = lean.present("resume", result)
    left = result.get("omitted_for_budget") or {}
    return {
        "status": result.get("status"),
        "reason": result.get("reason"),
        "tokens": (result.get("usage") or {}).get("output_tokens"),
        "budget": RESUME_BUDGET,
        "minimum_required_tokens": result.get("minimum_required_tokens"),
        "budget_to_include": left.get("budget_to_include"),
        "left_out": {k: v["of"] - v["shown"] for k, v in (left.get("sections") or {}).items()},
        "chars": len(text),
        "text": text,
    }


def probe(store: Store, root: Path, *, semantic: bool = False) -> list[dict[str, Any]]:
    """Each question through the lean `recall` and `grep` tools at their defaults, against the
    store under `root` served by the daemon (as installed: the real clock, the store's own
    drain and indexing). The last row is the task's `resume` (kind `resume`)."""
    from longhaul.systems import memoryking as mk
    from longhaul.systems.base import Scope
    from memoryking import lean
    from memoryking.sdk import LocalClient

    system = mk.create_semantic() if semantic else mk.create()
    system.prepare(root)
    scope = Scope(USER, PROJECT, AGENT)
    rows: list[dict[str, Any]] = []
    try:
        system._start_daemon()
        if semantic:
            system._wait_indexed(PROJECT)
        client = LocalClient(system.socket, system._credential(scope), PROJECT)
        for fact in store.facts if store.notes else ():
            row: dict[str, Any] = {"seed": store.seed, "key": fact.key, "kind": fact.kind}
            started = time.monotonic()
            result = _ask(client, "recall", {"query": fact.question})
            row["recall_ms"] = round((time.monotonic() - started) * 1000)
            text = lean.present("recall", result)
            quoted = len(result.get("sources") or [])
            row["recall"] = judge(fact, text, quoted, str(result.get("status")), "recall")
            row["recall"]["text"] = text
            found = _ask(client, "grep", {"words": fact.grep})
            gtext = lean.present("grep", found)
            lines = int(((found.get("matched") or {}).get("lines")) or 0)
            listed = len(re.findall(r"^- ", str(found.get("text", "")), re.MULTILINE))
            row["grep"] = judge(fact, gtext, listed if lines else 0, str(found.get("status")), "grep")
            row["grep"]["matched_lines"] = lines
            row["grep"]["text"] = gtext
            rows.append(row)
        rows.append({"seed": store.seed, "key": TASK, "kind": "resume", "resume": resumed(client)})
    finally:
        system.close()
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    resumes = [r["resume"] for r in rows if r["kind"] == "resume"]
    rows = [r for r in rows if r["kind"] != "resume"]
    if resumes:
        out["resume"] = [{k: v for k, v in r.items() if k != "text"} for r in resumes]
    if not rows:
        return out
    for tool in ("recall", "grep"):
        cells: dict[str, Any] = {}
        for kind in KINDS:
            mine = [r[tool] for r in rows if r["kind"] == kind]
            cell: dict[str, Any] = {"found": sum(1 for r in mine if r["found"]), "of": len(mine)}
            if kind == "changed":
                cell["current_shown"] = sum(1 for r in mine if r["current_shown"])
                cell["earlier_shown"] = sum(1 for r in mine if r["earlier_shown"])
            if kind == "adding_up":
                cell["parts"] = sum(r["parts"] for r in mine)
                cell["parts_of"] = sum(r["of"] for r in mine)
            if kind == "never":
                cell["quoted"] = sum(r["quoted"] for r in mine)
            cells[kind] = cell
        answered = [r[tool] for r in rows if r["kind"] != "never"]
        cells["all"] = {
            "found": sum(1 for r in (x[tool] for x in rows) if r["found"]),
            "of": len(rows),
            "mean_chars": round(sum(r["chars"] for r in answered) / max(1, len(answered))),
            "mean_chars_never": round(
                sum(r[tool]["chars"] for r in rows if r["kind"] == "never")
                / max(1, sum(1 for r in rows if r["kind"] == "never"))
            ),
        }
        out[tool] = cells
    times = sorted(r["recall_ms"] for r in rows)
    out["recall_ms"] = {"median": times[len(times) // 2], "max": times[-1]} if times else {}
    return out


def render(summary: dict[str, Any]) -> str:
    out = []
    for tool in ("recall", "grep"):
        if tool not in summary:
            continue
        cells = summary[tool]
        parts = []
        for kind in KINDS:
            c = cells[kind]
            extra = ""
            if kind == "changed":
                extra = f" (current shown {c['current_shown']}, an earlier value shown {c['earlier_shown']})"
            if kind == "adding_up":
                extra = f" (parts {c['parts']} of {c['parts_of']})"
            if kind == "never":
                extra = f" (records or lines quoted {c['quoted']})"
            parts.append(f"  {kind:10} {c['found']} of {c['of']}{extra}")
        a = cells["all"]
        out.append(
            f"{tool}: {a['found']} of {a['of']}; mean characters {a['mean_chars']} "
            f"(never-discussed {a['mean_chars_never']})\n" + "\n".join(parts)
        )
    for r in summary.get("resume", []):
        if "tokens" not in r:
            out.append(f"resume: {r['status']}")
            continue
        left = ", ".join(f"{k} {v}" for k, v in r["left_out"].items()) or "nothing"
        out.append(
            f"resume: {r['status']}, {r['tokens']} tokens of {r['budget']}"
            + (f"; needs at least {r['minimum_required_tokens']}" if r["status"] == "budget_insufficient" else "")
            + (f"; the whole task needs {r['budget_to_include']}; left out: {left}" if r["budget_to_include"] else "")
        )
    if summary.get("recall_ms"):
        out.append(f"recall time: median {summary['recall_ms']['median']} ms, max {summary['recall_ms']['max']} ms")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", nargs="+", type=int, default=list(DEFAULT_SEEDS))
    parser.add_argument("--notes", type=int, default=FIELD_NOTES)
    parser.add_argument("--work", default="/tmp/shortnotes", help="where the stores are made (kept)")
    parser.add_argument("--json", help="write every row (with the texts shown) to this file")
    parser.add_argument("--reuse", action="store_true", help="probe stores already seeded under --work")
    parser.add_argument("--semantic", action="store_true", help="with the semantic channel (an installed model)")
    parser.add_argument("--shape", action="store_true", help="print the stores' shape and stop")
    parser.add_argument("--fresh", action="store_true", help="allow the seeds kept back for a score")
    parser.add_argument(
        "--progress-only",
        action="store_true",
        help="write only the task's saved progress (no notes) and measure `resume` alone",
    )
    args = parser.parse_args(argv)
    if not args.fresh and set(args.seeds) & set(RESERVED_SEEDS):
        parser.error(f"seeds {RESERVED_SEEDS} are kept back for a score; name --fresh to use them")
    rows: list[dict[str, Any]] = []
    for seed in args.seeds:
        store = generate(seed, args.notes)
        if args.progress_only:
            store = Store(seed, [], [])
        if args.shape:
            print(f"seed {seed}: {json.dumps(shape(store))}")
            continue
        root = Path(args.work) / (f"p{seed}" if args.progress_only else f"s{seed}-n{args.notes}")
        if not args.reuse:
            shutil.rmtree(root, ignore_errors=True)
            root.parent.mkdir(parents=True, exist_ok=True)
            seeded = write_store(store, root)
            print(f"seed {seed}: {len(seeded['ids'])} notes written in {seeded['seconds']} s", file=sys.stderr)
        got = probe(store, root, semantic=args.semantic)
        rows += got
        print(f"seed {seed}\n" + render(summarize(got)), file=sys.stderr)
    if args.shape:
        return 0
    summary = summarize(rows)
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    print(render(summary))
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    raise SystemExit(main())
