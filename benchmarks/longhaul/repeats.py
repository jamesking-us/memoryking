"""What saving a note says it repeats or gives another value for, on a synthetic store (P14-6).

No agent and no model provider. The store is the short-notes store of `shortnotes.py` (the shape
of a field report's store: about 2,300 notes an agent wrote through the memory tools), with the
facts below planted in it as earlier notes. Then notes are saved with the lean `remember` tool,
and the reply is judged by the records it names:

    exact           an earlier note's text again, from another source
    near            the same sentence with small edits (case, a label, a word)
    other_words     the same fact in other words
    changed         the same sentence with another value
    changed_free    another value, worded as an update usually is
    neighbour       a note about something close (another environment, another property, another
                    thing of the same name): nothing should be named
    unrelated       a fresh filler note of the store's own kind: nothing should be named

A repeat counts as named when the reply names the planted note as a repeat, a changed value when
it names it as another value. Every other record named is counted: for `neighbour` a false alarm;
for `unrelated` it is listed by kind, because the filler comes from a few templates and two notes
can truly say the same sentence or give the same setting two values.

`FACTS` (seeds 1 to 5) were used while the rule was written. `HELD_FACTS` were written before the
rule was final and are used by seed 41 only, which was run once at the end.

`--time` measures instead how long a save takes: the whole `remember` call (all its requests to a
running service) with the check and without it, in turn, on a store of `--notes` records.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import statistics
import sys
import time
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "benchmarks", ROOT / "benchmarks" / "longhaul"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import shortnotes as sn  # noqa: E402

from memoryking.domain.provenance import is_third_party  # noqa: E402

KINDS = ("exact", "near", "other_words", "changed", "changed_free", "neighbour", "unrelated")
WANTED = {
    "exact": "repeat",
    "near": "repeat",
    "other_words": "repeat",
    "changed": "changed_value",
    "changed_free": "changed_value",
}
UNRELATED = 200
HELD_SEED = 41


class Planted(NamedTuple):
    stated: str
    near: str
    other_words: str
    changed: str
    changed_free: str
    neighbour: str


FACTS = (
    Planted(
        "The importer retries a failed batch 4 times before it gives up.",
        "Note: the importer retries a failed batch 4 times before giving up.",
        "After four unsuccessful tries the importer abandons the batch.",
        "The importer retries a failed batch 7 times before it gives up.",
        "Raised the importer's retries for a failed batch to 7 because of the flaky partner API.",
        "The importer writes a failed batch to the quarantine folder with 1 log file per batch.",
    ),
    Planted(
        "Session cookies expire after 45 minutes of inactivity.",
        "session cookies expire after 45 minutes of inactivity",
        "A user who does nothing for three quarters of an hour is signed out.",
        "Session cookies expire after 90 minutes of inactivity.",
        "Extended the session cookies' inactivity expiry to 90 minutes, as the user asked.",
        "Refresh cookies expire after 30 days of inactivity.",
    ),
    Planted(
        "The thumbnail service runs on port 7410 in staging.",
        "The thumbnail service runs on port 7410 in staging!",
        "In staging, reach the service that makes thumbnails at 7410.",
        "The thumbnail service runs on port 7422 in staging.",
        "Moved the staging thumbnail service to port 7422 because 7410 clashed with the proxy.",
        "The thumbnail service runs on port 8080 in production.",
    ),
    Planted(
        "Nightly backups of the ledger database start at 01:15 UTC.",
        "Decision: nightly backups of the ledger database start at 01:15 UTC.",
        "The ledger is copied every night a quarter past one.",
        "Nightly backups of the ledger database start at 03:30 UTC.",
        "The ledger database nightly backups now start at 03:30 UTC so they miss the export.",
        "Nightly backups of the ledger database are kept in the cold bucket for 35 days.",
    ),
    Planted(
        "Pull requests that touch the payments module need two approvals.",
        "Pull requests touching the payments module need two approvals.",
        "Payment code is only merged once a pair of reviewers agree.",
        "Pull requests that touch the payments module need three approvals.",
        "From the user: pull requests that touch the payments module now need three approvals.",
        "Pull requests that touch the docs need one approval.",
    ),
    Planted(
        "The feature flag for the new checkout is `checkout_next`.",
        "The feature flag for the new checkout is `checkout_next`, for the record.",
        "Turn the redesigned checkout on with checkout_next.",
        "The feature flag for the new checkout is `checkout_v3`.",
        "Renamed the new checkout's feature flag to `checkout_v3`.",
        "The feature flag for the new invoice page is `invoice_next`.",
    ),
    Planted(
        "We release the desktop client on Thursdays.",
        "Reminder: we release the desktop client on Thursdays.",
        "Thursday is the day the desktop build goes out to users.",
        "We release the desktop client on Mondays.",
        "Desktop client releases moved to Mondays because support is thin before the weekend.",
        "We review the desktop client backlog on Fridays.",
    ),
    Planted(
        "The geocoder cache holds 50,000 addresses.",
        "The geocoder cache holds 50000 addresses.",
        "Fifty thousand places fit in the geocoding cache.",
        "The geocoder cache holds 120,000 addresses.",
        "Bumped the geocoder cache to 120,000 addresses after the memory upgrade.",
        "The geocoder cache is cleared every 6 hours.",
    ),
    Planted(
        "Uploads larger than 25 MB are rejected by the gateway.",
        "Uploads larger than 25 MB are rejected by the gateway (user confirmed).",
        "The gateway refuses files above twenty-five megabytes.",
        "Uploads larger than 60 MB are rejected by the gateway.",
        "The gateway now rejects uploads larger than 60 MB; it was 25 before.",
        "Uploads larger than 5 MB are scanned in the background.",
    ),
    Planted(
        "The mobile app supports Android 9 and later.",
        "The mobile app supports Android 9 and later versions.",
        "Phones older than Android nine cannot install our app.",
        "The mobile app supports Android 11 and later.",
        "Dropped old phones: the mobile app now supports Android 11 and later.",
        "The mobile app supports iOS 15 and later.",
    ),
    Planted(
        "Search results are paged 25 at a time.",
        "Search results are paged 25 at a time in the app.",
        "Each page of the search shows twenty-five hits.",
        "Search results are paged 40 at a time.",
        "Search results are now paged 40 at a time after the usability test.",
        "Search results are cached for 25 seconds.",
    ),
    Planted(
        "Python 3.11 is the version the worker image is built with.",
        "Python 3.11 is the version that the worker image is built with.",
        "The workers' container ships Python 3.11.",
        "Python 3.13 is the version the worker image is built with.",
        "The worker image is now built with Python 3.13.",
        "Python 3.9 is the version the customer's on-site server runs.",
    ),
    Planted(
        "The queue alert fires when more than 800 messages wait.",
        "The queue alert fires if more than 800 messages wait.",
        "We get paged once the backlog passes eight hundred.",
        "The queue alert fires when more than 2000 messages wait.",
        "Queue alert threshold raised: it fires when more than 2000 messages wait.",
        "The disk alert fires when more than 80 percent is used.",
    ),
    Planted(
        "Customer exports are stored in the `exports-eu` bucket.",
        "Customer exports are stored in the `exports-eu` bucket",
        "Look in exports-eu for the files customers download.",
        "Customer exports are stored in the `exports-shared` bucket.",
        "Customer exports moved to the `exports-shared` bucket after the region change.",
        "Customer avatars are stored in the `avatars-eu` bucket.",
    ),
    Planted(
        "The API gateway times out requests after 20 seconds.",
        "the API gateway times out requests after 20 seconds.",
        "A call that takes longer than twenty seconds is cut off at the gateway.",
        "The API gateway times out requests after 1 minute.",
        "Correction: the API gateway times out requests after 1 minute, not 20 seconds.",
        "The API gateway logs requests slower than 5 seconds.",
    ),
    Planted(
        "Strict mode is enabled for the billing package.",
        "Strict mode is enabled for the billing package now.",
        "The compiler checks billing with its strictest settings.",
        "Strict mode is disabled for the billing package.",
        "Strict mode is now disabled for the billing package until the types are fixed.",
        "Strict mode is enabled for the scheduler package.",
    ),
    Planted(
        "The free trial lasts 14 days.",
        "Fact: the free trial lasts 14 days.",
        "New customers can try the product for two weeks at no cost.",
        "The free trial lasts 30 days.",
        "Marketing extended the free trial to 30 days.",
        "The trial reminder email goes out 3 days before the end.",
    ),
    Planted(
        "Logs from the edge servers are kept for 21 days.",
        "Logs from the edge servers are kept for 21 days, then deleted.",
        "Edge log files disappear three weeks after they were written.",
        "Logs from the edge servers are kept for 60 days.",
        "Edge server logs are now kept for 60 days because of the audit.",
        "Metrics from the edge servers are kept for 13 months.",
    ),
    Planted(
        "The reporting database is a replica in Frankfurt with a lag under 5 seconds.",
        "The reporting database is a replica in Frankfurt, with lag under 5 seconds.",
        "Reports read from a German copy that trails by a few seconds at most.",
        "The reporting database is a replica in Frankfurt with a lag under 90 seconds.",
        "The reporting database replica in Frankfurt now has a lag under 90 seconds.",
        "The search database is a replica in Dublin with a lag under 2 seconds.",
    ),
    Planted(
        "Load tests use 300 virtual users.",
        "Load tests use 300 virtual users in every run.",
        "We simulate three hundred people when we test under load.",
        "Load tests use 750 virtual users.",
        "Raised the load tests to 750 virtual users before the launch.",
        "Load tests found 3 slow endpoints in the calendar.",
    ),
)

HELD_FACTS = (
    Planted(
        "The invoice PDF renderer uses at most 6 worker processes.",
        "Note: the invoice PDF renderer uses at most 6 worker processes.",
        "No more than half a dozen processes render invoices to PDF.",
        "The invoice PDF renderer uses at most 10 worker processes.",
        "Allowed the invoice PDF renderer 10 worker processes after the month-end backlog.",
        "The invoice PDF renderer uses about 400 MB of memory per process.",
    ),
    Planted(
        "Access tokens for partners are valid for 12 hours.",
        "access tokens for partners are valid for 12 hours",
        "A partner has to fetch a new token twice a day.",
        "Access tokens for partners are valid for 2 hours.",
        "Shortened the partners' access tokens to 2 hours, as security asked.",
        "Access tokens for the mobile app are valid for 12 weeks.",
    ),
    Planted(
        "The metrics collector listens on port 9190.",
        "The metrics collector listens on port 9190, plain HTTP.",
        "Send metrics to 9190.",
        "The metrics collector listens on port 9299.",
        "The metrics collector moved to port 9299 because the old port was taken.",
        "The log collector listens on port 9191.",
    ),
    Planted(
        "The stock sync job runs every 15 minutes.",
        "The stock sync job runs every 15 minutes during the day.",
        "Inventory levels are refreshed four times an hour.",
        "The stock sync job runs every 5 minutes.",
        "Changed the stock sync job from every 15 minutes to every 5 minutes.",
        "The stock sync job took 15 seconds on the largest shop.",
    ),
    Planted(
        "Database migrations are applied on Wednesdays.",
        "Decision: database migrations are applied on Wednesdays.",
        "Midweek is when we change the schema in production.",
        "Database migrations are applied on Sundays.",
        "Database migrations are now applied on Sundays, when traffic is lowest.",
        "Database backups are checked on Wednesdays.",
    ),
    Planted(
        "The colour theme setting is stored under `ui_theme`.",
        "The colour theme setting is stored under `ui_theme` for each user.",
        "Look up ui_theme to know which colours a person chose.",
        "The colour theme setting is stored under `appearance_mode`.",
        "Renamed the colour theme setting: it is stored under `appearance_mode` now.",
        "The language setting is stored under `ui_language`.",
    ),
    Planted(
        "Webhook payloads are limited to 256 KB.",
        "Webhook payloads are limited to 256 kb.",
        "A hook body may not be bigger than a quarter of a megabyte.",
        "Webhook payloads are limited to 1 MB.",
        "Raised the limit for webhook payloads to 1 MB for the order events.",
        "Webhook secrets are limited to 64 characters.",
    ),
    Planted(
        "The coverage gate for the core package is 85 percent.",
        "The coverage gate for the core package is 85%.",
        "A merge into core fails below eighty-five percent covered.",
        "The coverage gate for the core package is 92 percent.",
        "The user wants a stricter coverage gate for the core package: 92 percent.",
        "The coverage gate for the plugins package is 60 percent.",
    ),
    Planted(
        "Support answers priority tickets within 4 hours.",
        "Support answers priority tickets within 4 hours (contract).",
        "An urgent request gets a reply the same half day.",
        "Support answers priority tickets within 1 hour.",
        "The new contract says support answers priority tickets within 1 hour.",
        "Support answers normal tickets within 2 days.",
    ),
    Planted(
        "The map tiles come from tiles.north.internal.",
        "The map tiles come from tiles.north.internal, not the vendor.",
        "Our own north server delivers the maps.",
        "The map tiles come from tiles.south.internal.",
        "Map tiles now come from tiles.south.internal after the server move.",
        "The fonts come from assets.north.internal.",
    ),
    Planted(
        "Each tenant may create 20 custom fields.",
        "Each tenant may create 20 custom fields per form.",
        "Twenty is the most extra fields a customer can add.",
        "Each tenant may create 50 custom fields.",
        "Product decided that each tenant may create 50 custom fields.",
        "Each tenant may invite 20 guests.",
    ),
    Planted(
        "The recommendation model is retrained every 2 weeks.",
        "The recommendation model gets retrained every 2 weeks.",
        "Fresh training for the recommender happens twice a month.",
        "The recommendation model is retrained every 6 weeks.",
        "Retraining the recommendation model now happens every 6 weeks to save cost.",
        "The recommendation model needs 2 GPUs for training.",
    ),
    Planted(
        "Redis 7.2 is what production uses for the session store.",
        "Redis 7.2 is what production uses for its session store.",
        "Sessions in production live in a 7.2 Redis.",
        "Redis 8.0 is what production uses for the session store.",
        "Upgraded the production session store to Redis 8.0.",
        "Redis 6.2 is what staging uses for the session store.",
    ),
    Planted(
        "Email verification is required for new accounts.",
        "Email verification is required for all new accounts.",
        "Nobody gets in before confirming their address.",
        "Email verification is optional for new accounts.",
        "Email verification is now optional for new accounts, product decided.",
        "Phone verification is required for payouts.",
    ),
    Planted(
        "The CDN keeps product images for 48 hours.",
        "The CDN keeps product images for 48 hours before it asks again.",
        "Pictures of products are cached for two days at the edge.",
        "The CDN keeps product images for 6 hours.",
        "Cut the time the CDN keeps product images to 6 hours after the wrong-photo complaint.",
        "The CDN keeps style sheets for 1 year.",
    ),
    Planted(
        "The parser gives up after 3 nested includes.",
        "The parser gives up after 3 nested includes in one file.",
        "Includes may go no deeper than three levels.",
        "The parser gives up after 8 nested includes.",
        "The parser now gives up after 8 nested includes; the docs needed more depth.",
        "The parser reads 3 formats: JSON, YAML and TOML.",
    ),
)


def store(seed: int, notes: int) -> tuple[sn.Store, list[Planted], list[int]]:
    """The short-notes store with the facts planted: (store, facts, the note of each fact)."""
    made = sn.generate(seed, notes)
    rng = random.Random(f"repeats-{seed}")
    facts = list(HELD_FACTS if seed == HELD_SEED else FACTS)
    taken = {n for n, note in enumerate(made.notes) if note.planted}
    spots: list[int] = []
    for fact in facts:
        while True:
            spot = rng.randrange(len(made.notes) // 10, len(made.notes) * 9 // 10)
            if spot not in taken:
                break
        taken.add(spot)
        note = made.notes[spot]
        # Most facts are a note of their own; some stand in a note that says more.
        shape = rng.random()
        if shape < 0.6:
            note.text = fact.stated
        elif shape < 0.8:
            note.text = f"{fact.stated} {sn._sentence(rng)}"
        else:
            parts = note.text[:1500].split("\n\n")
            parts.insert(rng.randrange(len(parts) + 1), fact.stated)
            note.text = "\n\n".join(parts)
        spots.append(spot)
    return made, facts, spots


def saves(
    seed: int, made: sn.Store, facts: list[Planted], spots: list[int]
) -> list[tuple[str, str, int | None]]:
    """(kind, text, the note it should name) for every note saved against the store."""
    rng = random.Random(f"repeats-saves-{seed}")
    out: list[tuple[str, str, int | None]] = []
    for fact, spot in zip(facts, spots, strict=True):
        out += [
            ("near", fact.near, spot),
            ("other_words", fact.other_words, spot),
            ("changed", fact.changed, spot),
            ("changed_free", fact.changed_free, spot),
            ("neighbour", fact.neighbour, None),
        ]
        if rng.random() < 0.3:  # an update is often saved with something else beside it
            kind, text, spot_ = out[-2]
            out[-2] = (kind, f"{text} {sn._sentence(rng)}", spot_)
    # A record whose source says a third party wrote it (`web-...`) is not named by design.
    ours = [n for n, note in enumerate(made.notes) if not is_third_party(note.source)]
    for spot in rng.sample(ours, len(facts)):
        out.append(("exact", made.notes[spot].text, spot))
    for _ in range(UNRELATED):
        chars = rng.choice((120, 200, 350, 600, 900, 1300))
        out.append(("unrelated", sn._body(rng, chars), None))
    return out


def seeded(made: sn.Store, root: Path, reuse: bool) -> list[str]:
    ids = root / "ids.json"
    if not (reuse and ids.is_file()):
        shutil.rmtree(root, ignore_errors=True)
        root.parent.mkdir(parents=True, exist_ok=True)
        from memoryking import lean

        checked = lean.related
        lean.related = lambda *_: None  # writing the store is not what is measured
        try:
            ids.write_text(json.dumps(sn.write_store(made, root)["ids"]))
        finally:
            lean.related = checked
    return list(json.loads(ids.read_text()))


def _open(root: Path) -> tuple[Any, Any]:
    from longhaul.systems import memoryking as mk
    from longhaul.systems.base import Scope
    from memoryking.sdk import LocalClient

    system = mk.create()
    system.prepare(root)
    system._start_daemon()
    scope = Scope(sn.USER, sn.PROJECT, sn.AGENT)
    return system, LocalClient(system.socket, system._credential(scope), sn.PROJECT)


def judge(root: Path, seed: int, notes: int, reuse: bool) -> list[dict[str, Any]]:
    """Save every note and compare the records its reply names with the planted one. Each saved
    note is then retired with the lean `forget` tool, which hides it from this agent, so that
    every note meets the planted store and not the notes saved before it."""
    from memoryking import lean

    made, facts, spots = store(seed, notes)
    ids = seeded(made, root, reuse)
    place = {ident: n for n, ident in enumerate(ids)}
    rows = []
    system, client = _open(root)
    answers: list[tuple[str, float]] = []
    asked = lean.related

    def watched(*args: Any) -> Any:
        begun = time.perf_counter()
        reply = asked(*args)
        answers.append(
            (reply["checked"] if reply else "no answer", (time.perf_counter() - begun) * 1000)
        )
        return reply

    lean.related = watched
    try:
        for n, (kind, text, spot) in enumerate(saves(seed, made, facts, spots)):
            result = lean.call(client, "remember", {"text": text, "source": f"check-{n}"})
            lean.call(client, "forget", {"memory": result["observation"], "why": "measured"})
            named = result.get("related") or []
            mine = [r for r in named if r["id"] in place]
            rows.append(
                {
                    "seed": seed,
                    "kind": kind,
                    "text": text,
                    "checked": answers[-1][0],
                    "ms": round(answers[-1][1], 1),
                    "named": [[r["kind"], place[r["id"]] == spot, r["excerpt"]] for r in mine],
                    "found": any(
                        r["kind"] == WANTED.get(kind) and place[r["id"]] == spot for r in mine
                    ),
                    "as_other_kind": any(
                        r["kind"] != WANTED.get(kind) and place[r["id"]] == spot for r in mine
                    ),
                    "chars": len(lean.present("remember", result)),
                }
            )
    finally:
        lean.related = asked
        system.close()
    return rows


def _setting(text: str) -> set[tuple[str, str]]:
    """The settings the filler's own template gives a value: (thing, environment)."""
    return set(re.findall(r"the ([\w -]+) config for ([\w ]+); the value is now", text))


def true_by_text(note: str, kind: str, excerpt: str) -> bool:
    """Whether a record that was not planted is named rightly all the same: the sentence shown
    is in the saved note word for word, or both give the same setting a value."""
    if kind == "repeat":
        return sn.at(note, excerpt.rstrip("\u2026")) >= 0
    return bool(_setting(note) & _setting(excerpt))


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kind in KINDS:
        mine = [r for r in rows if r["kind"] == kind]
        others = [
            (kind_, true_by_text(r["text"], kind_, shown))
            for r in mine
            for kind_, planted, shown in r["named"]
            if not planted
        ]
        out[kind] = {
            "saved": len(mine),
            "named_right": sum(r["found"] for r in mine),
            "named_as_another_kind": sum(r["as_other_kind"] and not r["found"] for r in mine),
            "saves_naming_something_else": sum(
                any(not planted for _, planted, _ in r["named"]) for r in mine
            ),
            "other_records_named": len(others),
            "of_these_true_by_their_text": sum(true for _, true in others),
            "saves_with_a_false_alarm": sum(
                any(
                    not planted and not true_by_text(r["text"], kind_, shown)
                    for kind_, planted, shown in r["named"]
                )
                for r in mine
            ),
        }
    times = sorted(r["ms"] for r in rows)
    out["check"] = {
        "answers": {k: sum(r["checked"] == k for r in rows) for k in {r["checked"] for r in rows}},
        "median_ms": statistics.median(times),
        "p95_ms": times[int(len(times) * 0.95)],
    }
    long = [r["chars"] for r in rows if r["named"]]
    out["reply_characters"] = {
        "median_when_something_is_named": statistics.median(long) if long else None,
        "max": max(long, default=None),
    }
    return out


def timed(root: Path, seed: int, notes: int, count: int, reuse: bool) -> Any:
    """`count` saves with the check and `count` without it, in turn, against a running service."""
    from memoryking import lean

    made, facts, spots = store(seed, notes)
    seeded(made, root, reuse)
    rng = random.Random(f"repeats-time-{seed}-{time.time_ns()}")
    kinds: dict[str, list[float]] = {"with": [], "without": []}
    own = [text for kind, text, _ in saves(seed, made, facts, spots) if kind != "exact"]
    system, client = _open(root)
    checked = lean.related
    try:
        for n in range(-10, count):
            for which in ("with", "without"):
                text = rng.choice(own) if rng.random() < 0.5 else sn._body(rng, rng.choice((200, 600, 1500, 4000)))
                lean.related = checked if which == "with" else (lambda *_: None)
                begun = time.perf_counter()
                lean.invoke(client, "remember", {"text": text, "source": f"t{time.time_ns()}"})
                if n >= 0:
                    kinds[which].append((time.perf_counter() - begun) * 1000)
    finally:
        lean.related = checked
        system.close()
    return {
        "notes": notes,
        "saves_each": count,
        **{
            which: {
                "median_ms": round(statistics.median(values), 1),
                "p95_ms": round(sorted(values)[int(len(values) * 0.95)], 1),
                "max_ms": round(max(values), 1),
            }
            for which, values in kinds.items()
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3, 4, 5])
    parser.add_argument("--notes", type=int, default=sn.FIELD_NOTES)
    parser.add_argument("--work", default="/tmp/repeats", help="where the stores are made")
    parser.add_argument("--json", help="write every row to this file")
    parser.add_argument("--reuse", action="store_true", help="use a copy of a store already made")
    parser.add_argument("--time", type=int, metavar="N", help="time N saves with and without")
    parser.add_argument("--fresh", action="store_true", help="allow the held-back seed")
    args = parser.parse_args(argv)
    if not args.fresh and set(args.seeds) & set(sn.RESERVED_SEEDS):
        parser.error(f"seeds {sn.RESERVED_SEEDS} are kept back; name --fresh to use them")
    rows: list[dict[str, Any]] = []
    for seed in args.seeds:
        kept = Path(args.work) / f"s{seed}-n{args.notes}"
        made, _, _ = store(seed, args.notes)
        seeded(made, kept, args.reuse)
        root = Path(args.work) / "run"  # saves change a store, so each run has its own copy
        shutil.rmtree(root, ignore_errors=True)
        shutil.copytree(kept, root, ignore=shutil.ignore_patterns("*.sock"))
        if args.time:
            print(json.dumps(timed(root, seed, args.notes, args.time, True)))
        else:
            rows += judge(root, seed, args.notes, True)
        shutil.rmtree(root, ignore_errors=True)
    if rows:
        print(json.dumps(summarize(rows), indent=1))
        if args.json:
            Path(args.json).write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
