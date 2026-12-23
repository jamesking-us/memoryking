"""Delegated read authorization and lifecycle, on both actual database backends."""

import base64
import concurrent.futures
import hashlib
import json
import os
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from time import monotonic as time_monotonic
from unittest.mock import patch

from jsonschema import Draft202012Validator
from test_local_store import FakeClock, delivered, observation

from memoryking.adapters.local_ipc import StoreOperations
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.platform_support import unix_stream_socket
from memoryking.adapters.postgres_pool import busy_sqlstate
from memoryking.application.retention import release_receipts
from memoryking.application.viewer import READ_KEYS, Viewer
from memoryking.contracts.canonical import canonical_bytes, canonical_hash
from memoryking.domain.local import LocalError

SESSION = "a" * 64
AUDIENCE = "example-viewer-read-v1"


class ViewerCases:
    def test_native_owner_capabilities_remain_unchanged(self):
        native = {
            "capture",
            "read",
            "export",
            "jobs",
            "admin",
            "review",
            "policy",
            "attest",
            "task_constraint",
            "checkpoint",
            "handoff",
            "inference",
            "repository",
        }
        with self.open() as store:
            context = delivered(store.context(self.owner, "demo"))
            self.assertEqual(native, set(context["capabilities"]))
            with store.transaction():
                grant = store.db.execute(
                    "SELECT capabilities FROM grants WHERE tenant=? AND principal='owner' AND project='*'",
                    (self.tenant,),
                ).fetchone()
                self.assertEqual(native, set(json.loads(grant[0])))

    def setup_viewer(self):
        self.clock = FakeClock()
        with self.open() as store:
            self.namespace = store.namespace(self.owner, "demo")
            self.backend = store.grant(self.owner, "backend", "demo", ["viewer_exchange"])
            self.subject = store.grant(self.owner, "subject", "demo", ["read"])
            self.registry = dict(
                installation_id="test",
                provider="github.com",
                delegator="backend",
                project="demo",
                audience=AUDIENCE,
                starts=None,
                expires=None,
                enabled=True,
            )
            self.mapping = dict(
                installation_id="test",
                provider="github.com",
                external_id="123",
                subject="subject",
                starts=None,
                expires=None,
                enabled=True,
            )
            Viewer(store).configure(self.owner, "registry", self.registry)
            Viewer(store).configure(self.owner, "mapping", self.mapping)
        self.exchange_args = dict(
            installation_id="test",
            audience=AUDIENCE,
            project="demo",
            provider="github.com",
            external_id="123",
            session_ref=SESSION,
        )

    def invoke(self, operation, args, credential=None):
        credential = credential or self.backend
        with self.open(credential, release=True) as store:
            result = delivered(
                StoreOperations(store).execute(
                    dict(version=1, operation=operation, args=args, credential=credential)
                )
            )
            schema = json.loads(
                (
                    Path(__file__).resolve().parents[1] / "contracts/viewer-v1.schema.json"
                ).read_text()
            )
            response = {
                "viewer_exchange": "ExchangeResponse",
                "viewer_read": "ReadResponse",
                "viewer_close": "CloseResponse",
            }[operation]
            Draft202012Validator(
                {"$defs": schema["$defs"], "$ref": "#/$defs/" + response}
            ).validate(result)
            return result

    def exchange(self, **changes):
        return self.invoke("viewer_exchange", {**self.exchange_args, **changes})

    def read(self, lease, **changes):
        return self.invoke(
            "viewer_read",
            {**dict(lease_id=lease, session_ref=SESSION, query="", cursor=""), **changes},
        )

    def close_lease(self, lease):
        return self.invoke("viewer_close", dict(lease_id=lease, session_ref=SESSION))

    def capture(self, n, **changes):
        with self.open() as store:
            return store.capture(self.owner, self.namespace, f"k{n}", observation(n, **changes))

    def refused(self, code, fn, *args, **kwargs):
        with self.assertRaises(LocalError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(code, caught.exception.code)
        self.assertEqual({}, caught.exception.detail)

    def test_subject_visibility_receipt_and_native_separation(self):
        self.capture(1, readers=["subject"])
        self.capture(2, readers=["owner"])
        packet = self.exchange()
        self.assertEqual(30000, packet["valid_for_ms"])
        self.assertEqual(43, len(packet["lease_id"]))
        view = self.read(packet["lease_id"])
        self.assertEqual(1, len(view["data"]["items"]))
        self.assertEqual(set(READ_KEYS), set(view["data"]["items"][0]))
        self.assertEqual(5000, view["release_for_ms"])
        self.assertEqual(15000, view["display_for_ms"])
        with self.open() as store:
            with store.transaction():
                digest = hashlib.sha256(packet["lease_id"].encode()).hexdigest()
                row = store.db.execute(
                    "SELECT body FROM viewer_leases WHERE tenant=? AND lease_hash=?",
                    (self.tenant, digest),
                ).fetchone()
                self.assertNotIn(packet["lease_id"], row[0])
                receipt = store.db.execute(
                    "SELECT principal,response_hash FROM receipts WHERE tenant=? AND id=?",
                    (self.tenant, view["access_receipt"]),
                ).fetchone()
                self.assertEqual(("subject", canonical_hash(view)), tuple(receipt))
                context = store.db.execute(
                    "SELECT context FROM viewer_receipt_context WHERE tenant=? AND receipt=?",
                    (self.tenant, view["access_receipt"]),
                ).fetchone()[0]
                self.assertEqual("backend", json.loads(context)["delegator"])
        with self.open(self.backend, release=True) as store:
            with self.assertRaises(LocalError):
                store.read(self.backend, "demo")
        with self.open(self.subject, release=True) as store:
            native = delivered(store.read(self.subject, "demo"))
            self.assertIn("handle", native["items"][0])

    def test_close_idempotent_session_and_expiry(self):
        lease = self.exchange()["lease_id"]
        self.refused("lease_invalid", self.read, lease, session_ref="b" * 64)
        self.assertEqual({"version": 1, "closed": True}, self.close_lease(lease))
        self.assertEqual({"version": 1, "closed": True}, self.close_lease(lease))
        self.refused("lease_invalid", self.read, lease)
        other = self.exchange()["lease_id"]
        self.clock.advance(30000)
        self.refused("lease_expired", self.read, other)
        self.refused("lease_invalid", self.read, other, cursor="malformed")

    def test_journaled_mapping_survives_interrupted_apply(self):
        with self.open() as store:
            old_fault = store.fault

            def fault(stage):
                if stage == "after_journal":
                    raise RuntimeError("injected journal failure")

            store.fault = fault
            try:
                with self.assertRaises(RuntimeError):
                    Viewer(store).configure(
                        self.owner, "mapping", {**self.mapping, "enabled": False}
                    )
            finally:
                store.fault = old_fault
        self.restart()
        with self.open() as store:
            with store.transaction():
                row = store.db.execute(
                    "SELECT revision,enabled FROM viewer_mappings WHERE tenant=?", (self.tenant,)
                ).fetchone()
                self.assertEqual((2, 0), tuple(row))
        self.refused("denied", self.exchange)

    def test_backend_and_subject_cannot_overlap_or_escalate(self):
        self.refused("denied", self.invoke, "viewer_exchange", self.exchange_args, self.owner)
        with self.open() as store:
            with self.assertRaises(LocalError):
                Viewer(store).configure(
                    self.owner, "mapping", {**self.mapping, "subject": "backend"}
                )
            store.grant(self.owner, "backend", "other", ["read"])
        self.refused("denied", self.exchange)

    def test_current_generations_mapping_revision_and_explicit_grant(self):
        lease = self.exchange()["lease_id"]
        with self.open() as store:
            store.grant(self.owner, "subject", "demo", ["read"], rotate=True)
        self.refused("lease_invalid", self.read, lease)
        lease = self.exchange()["lease_id"]
        with self.open() as store:
            Viewer(store).configure(self.owner, "mapping", self.mapping)
        self.refused("lease_invalid", self.read, lease)
        with self.open() as store:
            with store.transaction() as decision:
                store._apply(
                    store._journal(
                        dict(
                            kind="grant",
                            tenant=self.tenant,
                            actor="owner",
                            principal="subject",
                            project="*",
                            capabilities=["read"],
                            starts=None,
                            expires=None,
                        )
                    ),
                    decision.evaluated_ms,
                )
            store.revoke(self.owner, "subject", "demo")
        self.refused("denied", self.exchange)

    def test_candidate_cursor_privacy_query_and_native_cursor_refusal(self):
        # Thirty-three records the subject may read are a page and one more. The first two, which
        # it may not read, are neither counted nor hinted at by an empty page and a cursor.
        for i in range(1, 36):
            self.capture(i, readers=["owner"] if i < 3 else ["subject"])
        lease = self.exchange()["lease_id"]
        first = self.read(lease)
        self.assertEqual(32, len(first["data"]["items"]))
        self.assertTrue(first["cursor"])
        body = first["cursor"].split(".")[0]
        cursor = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        self.assertEqual(
            {
                "kind",
                "store",
                "incarnation",
                "lease_hash",
                "context_sha256",
                "query_sha256",
                "position",
            },
            set(cursor),
        )
        self.assertNotIn(SESSION, json.dumps(cursor))
        self.refused("lease_invalid", self.read, lease, cursor=first["cursor"], query="different")
        second = self.read(lease, cursor=first["cursor"])
        self.assertEqual(1, len(second["data"]["items"]))
        self.assertEqual("", second["cursor"])
        other = self.exchange()["lease_id"]
        self.refused("lease_invalid", self.read, other, cursor=first["cursor"])
        with self.open(self.subject, release=True) as store:
            native = delivered(store.read(self.subject, "demo"))["cursor"]
        self.refused("lease_invalid", self.read, lease, cursor=native)

    def test_ttl_shortening_and_pre_byte_deadline(self):
        with self.open() as store:
            store.grant(self.owner, "subject", "demo", ["read"], expires=self.clock.utc + 100)
        packet = self.exchange()
        self.assertEqual(100, packet["valid_for_ms"])
        with self.open(self.backend, release=True) as store:
            release = Viewer(store).execute(
                self.backend,
                "viewer_read",
                dict(lease_id=packet["lease_id"], session_ref=SESSION, query="", cursor=""),
            )
            self.clock.advance(100)
            emitted = []
            self.refused("release_expired", release.emit, emitted.append)
            self.assertEqual([], emitted)

    def test_oversize_continuation_and_receipt_purge(self):
        first = self.capture(1)
        self.capture(2)
        # Simulate oversized retained legacy metadata (capture has tighter current bounds).
        with self.open() as store:
            with store.transaction():
                store.db.execute(
                    "UPDATE observations SET source=? WHERE tenant=? AND id=?",
                    ("s" * 16385, self.tenant, first["observation"]),
                )
        lease = self.exchange()["lease_id"]
        page = self.read(lease)
        self.assertEqual([], page["data"]["items"])
        self.assertEqual("item_bounds_exceeded", page["oversize"][0]["code"])
        following = self.read(lease, cursor=page["cursor"])
        self.assertEqual(1, len(following["data"]["items"]))
        with self.open() as store:
            item = following["data"]["items"][0]
            store.purge(self.owner, item["id"])
            with store.transaction():
                self.assertIsNone(
                    store.db.execute(
                        "SELECT 1 FROM viewer_receipt_context WHERE tenant=? AND receipt=?",
                        (self.tenant, following["access_receipt"]),
                    ).fetchone()
                )

    def test_closed_shape_capacity_and_bounded_cleanup(self):
        self.refused("input_invalid", self.exchange, principal="owner")
        self.refused("input_invalid", self.exchange, external_id="a b")
        for _ in range(16):
            self.exchange()
        self.refused("service_busy", self.exchange)
        self.clock.advance(30000)
        self.assertTrue(self.exchange()["lease_id"])

    def test_audience_and_provider_must_match_the_registry_row(self):
        self.refused("denied", self.exchange, audience="other-viewer-read-v1")
        self.refused("denied", self.exchange, provider="gitlab.example")
        self.refused("denied", self.exchange, audience=AUDIENCE + "x")
        lease = self.exchange()["lease_id"]
        with self.open() as store:
            Viewer(store).configure(
                self.owner, "registry", {**self.registry, "audience": "renamed-viewer-v1"}
            )
        # The lease keeps the audience it was issued for; the registry row no longer holds it.
        self.refused("lease_invalid", self.read, lease)
        self.refused("denied", self.exchange)
        self.assertTrue(self.exchange(audience="renamed-viewer-v1")["lease_id"])

    def test_audiences_and_providers_are_per_registry_entry(self):
        with self.open() as store:
            store.namespace(self.owner, "other")
            store.grant(self.owner, "backend", "other", ["viewer_exchange"])
            store.grant(self.owner, "subject", "other", ["read"])
            Viewer(store).configure(
                self.owner,
                "registry",
                {
                    **self.registry,
                    "project": "other",
                    "audience": "second-viewer-v2",
                    "provider": "gitlab.example",
                },
            )
            Viewer(store).configure(
                self.owner,
                "mapping",
                {**self.mapping, "provider": "gitlab.example", "external_id": "456"},
            )
        first = self.exchange()
        second_args = {
            **self.exchange_args,
            "project": "other",
            "audience": "second-viewer-v2",
            "provider": "gitlab.example",
            "external_id": "456",
        }
        second = self.invoke("viewer_exchange", second_args)
        self.assertTrue(first["lease_id"] and second["lease_id"])
        self.read(first["lease_id"])
        self.read(second["lease_id"])
        # Each audience works only with its own project and provider.
        self.refused("denied", self.exchange, project="other")
        self.refused(
            "denied", self.invoke, "viewer_exchange", {**second_args, "audience": AUDIENCE}
        )
        self.refused(
            "denied", self.invoke, "viewer_exchange", {**second_args, "provider": "github.com"}
        )
        # An external id is found only under its own provider.
        self.refused("denied", self.exchange, external_id="456")
        self.refused(
            "denied", self.invoke, "viewer_exchange", {**second_args, "external_id": "123"}
        )

    def test_audience_provider_and_external_id_shapes(self):
        bad = {
            "audience": ["", "Upper", "-lead", "a b", "x" * 97, "é"],
            "provider": [
                "",
                "GitHub.com",
                ".a",
                "a.",
                "-a.com",
                "a-.com",
                "a..b",
                "a b",
                "a" * 254,
            ],
            "external_id": ["", "a b", "a/b", "x" * 129, "é", "a\n"],
        }
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.refused("input_invalid", self.exchange, **{field: value})
        with self.open() as store:
            for kind, base in (("registry", self.registry), ("mapping", self.mapping)):
                for field, values in bad.items():
                    if field not in base:
                        continue
                    for value in values:
                        with self.subTest(kind=kind, field=field, value=value):
                            self.refused(
                                "input_invalid",
                                Viewer(store).configure,
                                self.owner,
                                kind,
                                {**base, field: value},
                            )
            self.refused(
                "input_invalid",
                Viewer(store).configure,
                self.owner,
                "mapping",
                {**self.mapping, "github_id": "123", "external_id": "123"},
            )
        with self.open() as store:
            for audience in ("a", "a0._-", "x" * 96):
                Viewer(store).configure(
                    self.owner, "registry", {**self.registry, "audience": audience}
                )
            for provider in ("a", "a-b.c0", "a" * 253):
                Viewer(store).configure(
                    self.owner, "registry", {**self.registry, "provider": provider}
                )
            for external_id in ("a", "A.b_c:d-9", "x" * 128):
                Viewer(store).configure(
                    self.owner, "mapping", {**self.mapping, "external_id": external_id}
                )

    def test_a_nul_in_the_query_is_refused_by_shape_schema_and_native_read(self):
        lease = self.exchange()["lease_id"]
        self.refused("input_invalid", self.read, lease, query="a\x00b")
        schema = json.loads(
            (Path(__file__).resolve().parents[1] / "contracts/viewer-v1.schema.json").read_text()
        )
        request = dict(
            version=1,
            credential="c",
            operation="viewer_read",
            args=dict(lease_id=lease, session_ref=SESSION, query="a\x00b", cursor=""),
        )
        validator = Draft202012Validator(schema)
        self.assertFalse(validator.is_valid(request))
        request["args"]["query"] = "ab"
        self.assertTrue(validator.is_valid(request))
        with self.open(self.subject, release=True) as store:
            self.refused("invalid_query", store.read, self.subject, "demo", query="a\x00b")

    def statements(self, fn):
        """Run `fn`, returning the SQL statements the store executed meanwhile."""
        seen = []
        with self.open(self.backend, release=True) as store:
            inner = store.db

            class Counting:
                def __getattr__(self, name):
                    return getattr(inner, name)

                def execute(self, sql, *args, **kwargs):
                    seen.append(" ".join(sql.split()))
                    return inner.execute(sql, *args, **kwargs)

            store.db = Counting()
            try:
                fn(store)
            finally:
                store.db = inner
        return seen

    def test_a_read_scans_candidates_once_however_many_rows_match(self):
        for n in range(1, 41):
            self.capture(n, text="alpha beta", readers=["subject"])
        lease = self.exchange()["lease_id"]

        def read(store):
            delivered(
                Viewer(store).execute(
                    self.backend,
                    "viewer_read",
                    dict(lease_id=lease, session_ref=SESSION, query="alpha", cursor=""),
                )
            )

        seen = self.statements(read)
        scans = [s for s in seen if s.startswith("SELECT o.* FROM observations o")]
        # Before: about 66 scans of the whole match set per read (one for each envelope built).
        self.assertEqual(1, len(scans), scans)

    def test_pagination_returns_exactly_the_visible_set_without_loss_or_duplicates(self):
        import random

        expected = []
        for seed in (1, 2, 3):
            rng = random.Random(seed)
            for n in range(1, 61):
                kind = rng.choice(["hidden", "hidden", "small", "small", "small", "large"])
                number = seed * 1000 + n
                if kind == "hidden":
                    self.capture(number, readers=["owner"])
                elif kind == "small":
                    expected.append(self.capture(number, readers=["subject"])["observation"])
                else:
                    expected.append(
                        self.capture(number, readers=["subject"], text="L" * 60000)["observation"]
                    )
            lease = self.exchange()["lease_id"]
            found, cursor, pages = [], "", 0
            while True:
                page = self.read(lease, cursor=cursor)
                found += [item["id"] for item in page["data"]["items"]]
                self.assertEqual([], page["oversize"])
                pages += 1
                cursor = page["cursor"]
                if not cursor:
                    break
                self.assertLess(pages, 400)
            self.assertEqual(sorted(expected), sorted(found), seed)
            self.assertEqual(len(found), len(set(found)), seed)
            self.close_lease(lease)

    def test_policy_revocation_ineligible_subject_and_owned_close(self):
        lease = self.exchange()["lease_id"]
        with self.open() as store:
            Viewer(store).configure(self.owner, "mapping", {**self.mapping, "enabled": False})
        self.refused("lease_invalid", self.read, lease)
        self.assertTrue(self.close_lease(lease)["closed"])
        with self.open() as store:
            with self.assertRaises(LocalError):
                Viewer(store).configure(
                    self.owner, "registry", {**self.registry, "delegator": "subject"}
                )
            Viewer(store).configure(self.owner, "mapping", self.mapping)
            store.grant(self.owner, "subject", "other", ["viewer_exchange"])
        self.refused("denied", self.exchange)

    def test_backend_rotation_and_foreign_lease(self):
        lease = self.exchange()["lease_id"]
        with self.open() as store:
            alternate = store.grant(self.owner, "alternate", "demo", ["viewer_exchange"])
            Viewer(store).configure(
                self.owner, "registry", {**self.registry, "delegator": "alternate"}
            )
        self.refused(
            "lease_invalid",
            self.invoke,
            "viewer_close",
            dict(lease_id=lease, session_ref=SESSION),
            alternate,
        )
        with self.open() as store:
            self.backend = store.grant(
                self.owner, "backend", "demo", ["viewer_exchange"], rotate=True
            )
        self.refused("lease_invalid", self.read, lease)

    def test_cleanup_is_bounded_and_does_not_remove_receipt_context(self):
        self.capture(1)
        lease = self.exchange()["lease_id"]
        receipt = self.read(lease)["access_receipt"]
        self.clock.advance(30000)
        with self.open() as store:
            with store.transaction():
                for n in range(130):
                    store.db.execute(
                        "INSERT INTO viewer_leases(tenant,lease_hash,delegator,subject,session_ref,expires,closed,body) VALUES(?,?,?,?,?,?,0,?)",
                        (
                            self.tenant,
                            f"{n:064x}",
                            "backend",
                            "subject",
                            SESSION,
                            self.clock.utc - 1,
                            "{}",
                        ),
                    )
        self.exchange()
        with self.open() as store:
            with store.transaction():
                count = store.db.execute(
                    "SELECT count(*) FROM viewer_leases WHERE tenant=?", (self.tenant,)
                ).fetchone()[0]
                self.assertEqual(68, count)  # 131 old rows - 64 + one current row
                self.assertIsNotNone(
                    store.db.execute(
                        "SELECT 1 FROM viewer_receipt_context WHERE tenant=? AND receipt=?",
                        (self.tenant, receipt),
                    ).fetchone()
                )
                release_receipts(store.db, self.tenant, self.clock.utc)
                self.assertIsNone(
                    store.db.execute(
                        "SELECT 1 FROM viewer_receipt_context WHERE tenant=? AND receipt=?",
                        (self.tenant, receipt),
                    ).fetchone()
                )

    def test_escape_heavy_text_pages_do_not_consume_unemitted_item(self):
        for n in range(1, 5):
            self.capture(n, text='"' * 65536)
        lease = self.exchange()["lease_id"]
        page = self.read(lease)
        self.assertEqual(1, len(page["data"]["items"]))
        self.assertLessEqual(len(json.dumps(page).encode()), 262144)
        second = self.read(lease, cursor=page["cursor"])
        self.assertEqual(1, len(second["data"]["items"]))
        self.assertNotEqual(page["data"]["items"][0]["id"], second["data"]["items"][0]["id"])

    def test_backend_and_tenant_live_capacity_cannot_be_bypassed(self):
        for total, delegator in [(256, "backend"), (1024, "other")]:
            with self.open() as store:
                with store.transaction():
                    store.db.execute("DELETE FROM viewer_leases WHERE tenant=?", (self.tenant,))
                    for n in range(total):
                        store.db.execute(
                            "INSERT INTO viewer_leases(tenant,lease_hash,delegator,subject,session_ref,expires,closed,body) VALUES(?,?,?,?,?,?,0,?)",
                            (
                                self.tenant,
                                f"{n:064x}",
                                delegator,
                                "other",
                                "b" * 64,
                                self.clock.utc + 30000,
                                "{}",
                            ),
                        )
            self.refused("service_busy", self.exchange)

    def test_shape_precedence_and_untrusted_clock(self):
        self.refused(
            "denied",
            self.invoke,
            "viewer_exchange",
            {**self.exchange_args, "principal": "owner"},
            self.owner,
        )
        lease = self.exchange()["lease_id"]
        with self.open(self.backend, release=True) as store:
            release = Viewer(store).execute(
                self.backend,
                "viewer_read",
                dict(lease_id=lease, session_ref=SESSION, query="", cursor=""),
            )
        self.clock.mono -= 1
        self.refused("clock_untrusted", release.emit, lambda _: None)


class SQLiteViewerTests(ViewerCases, unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mk-viewer-", dir="/tmp")
        root = Path(self.temp.name)
        self.root, self.control = root / "db", root / "ctl"
        self.owner = LocalStore.initialize(self.root, self.control).read_text()
        self.tenant = "main"
        self.store = None
        self.setup_viewer()

    @contextmanager
    def open(self, credential=None, release=False):
        if self.store is None:
            self.store = LocalStore(self.root, self.control, clock=self.clock)
        yield self.store

    def test_unix_socket_private_operations(self):
        from memoryking.adapters.local_ipc import Server, request

        with Server(self.store) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                lease = request(server.path, self.backend, "viewer_exchange", self.exchange_args)
                read = request(
                    server.path,
                    self.backend,
                    "viewer_read",
                    dict(lease_id=lease["lease_id"], session_ref=SESSION, query="", cursor=""),
                )
                self.assertEqual([], read["data"]["items"])
                self.assertTrue(
                    request(
                        server.path,
                        self.backend,
                        "viewer_close",
                        dict(lease_id=lease["lease_id"], session_ref=SESSION),
                    )["closed"]
                )
                with unix_stream_socket() as stream:
                    stream.connect(str(server.path))
                    stream.sendall(
                        b" " * 16384
                        + canonical_bytes(
                            dict(
                                version=1,
                                operation="viewer_read",
                                credential=self.backend,
                                args=dict(
                                    lease_id=lease["lease_id"],
                                    session_ref=SESSION,
                                    query="",
                                    cursor="",
                                ),
                            )
                        )
                        + b"\n"
                    )
                    with stream.makefile("rb") as reply:
                        refusal = json.loads(reply.readline(1024))
                    self.assertEqual("bounds_exceeded", refusal["error"])
                # An operation that is a JSON list or object is a malformed request, as it was
                # before these operations existed, never an internal error.
                for operation in ([], {}, ["viewer_read"]):
                    with unix_stream_socket() as stream:
                        stream.connect(str(server.path))
                        stream.sendall(
                            canonical_bytes(
                                dict(
                                    version=1,
                                    operation=operation,
                                    credential=self.backend,
                                    args={},
                                )
                            )
                            + b"\n"
                        )
                        with stream.makefile("rb") as reply:
                            refusal = json.loads(reply.readline(4096))
                    self.assertEqual("invalid_request", refusal["error"], operation)
            finally:
                server.shutdown()
                thread.join(5)

    def restart(self):
        self.store.close()
        self.store = None

    def test_restore_retires_leases_and_retains_journaled_configuration(self):
        lease = self.exchange()["lease_id"]
        archive = Path(self.temp.name) / "backup"
        self.store.backup(archive)
        self.restart()
        LocalStore.restore(self.root, self.control, archive, clock=self.clock)
        self.owner = (self.control / "owner.credential").read_text()
        self.refused("history_changed", self.read, lease)
        with self.open() as store:
            with store.transaction():
                self.assertEqual(
                    0, store.db.execute("SELECT count(*) FROM viewer_leases").fetchone()[0]
                )
                self.assertEqual(
                    1, store.db.execute("SELECT count(*) FROM viewer_mappings").fetchone()[0]
                )

    def tearDown(self):
        if self.store:
            self.store.close()
        self.temp.cleanup()


BIN = Path(os.environ.get("MEMORYKING_PG_BIN", "tmp/postgres-dev/runtime/bin")).resolve()


@unittest.skipUnless((BIN / "pg_ctl").is_file(), "native PostgreSQL runtime not configured")
class PostgreSQLViewerTests(ViewerCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_postgres_store import PostgresStoreTests

        PostgresStoreTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from test_postgres_store import PostgresStoreTests

        PostgresStoreTests.tearDownClass.__func__(cls)

    def setUp(self):
        import uuid

        import psycopg

        from memoryking.adapters.postgres_admin import initialize_tenant

        self.tenant = "t_" + uuid.uuid4().hex
        self.root, self.control = self.base / "content", self.base / "control"
        with psycopg.connect(self.cluster.dsn("mk_migration"), autocommit=True) as connection:
            self.owner = initialize_tenant(
                connection, self.root, self.control, self.tenant
            ).read_text()
        self.setup_viewer()

    def restart(self):
        pass  # Every PostgreSQL operation already opens a new request-bound adapter.

    def test_migration_is_idempotent_and_restore_retires_leases(self):
        import psycopg

        from memoryking.adapters.postgres_admin import migrate
        from memoryking.adapters.postgres_recovery import backup, restore

        lease = self.exchange()["lease_id"]
        archive = self.base / (self.tenant + "-backup")
        with (
            self.open() as store,
            psycopg.connect(self.cluster.dsn("mk_backup"), autocommit=True) as connection,
        ):
            backup(store, connection, archive)
        with psycopg.connect(self.cluster.dsn("mk_migration"), autocommit=True) as connection:
            migrate(connection)
            self.owner = restore(
                connection, self.root, self.control, self.tenant, archive, clock=self.clock
            ).read_text()
        self.refused("history_changed", self.read, lease)
        with self.open() as store:
            with store.transaction():
                self.assertEqual(
                    0,
                    store.db.execute(
                        "SELECT count(*) FROM viewer_leases WHERE tenant=?", (self.tenant,)
                    ).fetchone()[0],
                )
                self.assertEqual(
                    1,
                    store.db.execute(
                        "SELECT count(*) FROM viewer_mappings WHERE tenant=?", (self.tenant,)
                    ).fetchone()[0],
                )

    def open(self, credential=None, release=False, append=False):
        from memoryking.adapters.postgres_store import PostgresStore

        return PostgresStore(
            self.pool,
            self.root,
            self.control,
            self.tenant,
            credential or self.owner,
            clock=self.clock,
            release_only=release,
            append=append,
        )

    def test_concurrent_capture_does_not_abort_viewer_receipt(self):
        self.capture(1, readers=["subject"])
        lease = self.exchange()["lease_id"]
        entered, resume = threading.Event(), threading.Event()

        def reading():
            with self.open(self.backend, release=True) as store:

                def fault(stage):
                    if stage == "after_validation":
                        entered.set()
                        if not resume.wait(3):
                            raise AssertionError("capture barrier timed out")

                store.fault = fault
                return delivered(
                    Viewer(store).execute(
                        self.backend,
                        "viewer_read",
                        dict(lease_id=lease, session_ref=SESSION, query="", cursor=""),
                    )
                )

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(reading)
            self.assertTrue(entered.wait(3))
            try:
                with self.open(append=True) as store:
                    store.capture(self.owner, self.namespace, "concurrent", observation(2))
            finally:
                resume.set()
            self.assertEqual(1, len(future.result(timeout=5)["data"]["items"]))

    def test_read_queued_behind_revocation_evaluates_current_authority(self):
        from memoryking.adapters.postgres_store import take_gate

        lease = self.exchange()["lease_id"]
        revoking, resume, queued = threading.Event(), threading.Event(), threading.Event()

        def revoke():
            with self.open() as store:

                def fault(stage):
                    if stage == "after_journal":
                        revoking.set()
                        if not resume.wait(3):
                            raise AssertionError("revocation barrier timed out")

                store.fault = fault
                store.revoke(self.owner, "subject", "demo")

        def gate(connection, tenant, *, shared):
            if shared and tenant == self.tenant:
                queued.set()
            return take_gate(connection, tenant, shared=shared)

        # Construct the reader before the revoker takes the control/journal lock.
        with self.open(self.backend, release=True) as reader:

            def read():
                return delivered(
                    Viewer(reader).execute(
                        self.backend,
                        "viewer_read",
                        dict(lease_id=lease, session_ref=SESSION, query="", cursor=""),
                    )
                )

            with patch("memoryking.adapters.postgres_store.take_gate", gate):
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                    writer = executor.submit(revoke)
                    self.assertTrue(revoking.wait(3))
                    result = executor.submit(read)
                    try:
                        self.assertTrue(queued.wait(3))
                        self.assertFalse(result.done())
                    finally:
                        resume.set()
                    writer.result(timeout=5)
                    with self.assertRaises(LocalError) as caught:
                        result.result(timeout=5)
                    self.assertIn(caught.exception.code, {"lease_invalid", "denied"})

    def hold(self, sql, *params):
        """Hold a row lock from another connection until `release()`; returns the release."""
        import psycopg

        connection = psycopg.connect(self.cluster.dsn("mk_migration"), autocommit=False)
        connection.execute("SELECT set_config('memoryking.tenant',%s,false)", (self.tenant,))
        held = connection.execute(sql, params).fetchall()
        assert held, "nothing to hold"

        def release():
            connection.rollback()
            connection.close()

        return release

    def test_a_commit_that_waits_for_the_counter_row_does_not_fail_the_read(self):
        # Before: the 1 ms lock wait set for the lock statements governed the commit-counter
        # update as well, so any writer holding the tenant's counter row failed the read.
        self.capture(1, readers=["subject"])
        lease = self.exchange()["lease_id"]
        release = self.hold(
            "SELECT 1 FROM memoryking.tenant_meta WHERE tenant=%s AND key='commit_serial' FOR UPDATE",
            self.tenant,
        )
        timer = threading.Timer(0.4, release)
        started = time_monotonic()
        timer.start()
        try:
            page = self.read(lease)
            waited = time_monotonic() - started
        finally:
            timer.join()
        self.assertEqual(1, len(page["data"]["items"]))
        self.assertGreater(waited, 0.3)  # it really queued behind the held row

    def test_concurrent_reads_each_on_its_own_lease_never_fail_busy(self):
        sessions = [f"{n:064x}" for n in range(1, 7)]
        leases = [self.exchange(session_ref=s)["lease_id"] for s in sessions]
        failures, lock = [], threading.Lock()

        def reading(index):
            for _ in range(12):
                try:
                    self.invoke(
                        "viewer_read",
                        dict(
                            lease_id=leases[index], session_ref=sessions[index], query="", cursor=""
                        ),
                    )
                except Exception as exc:
                    with lock:
                        failures.append(repr(exc))

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            list(executor.map(reading, range(6)))
        self.assertEqual([], failures, f"{len(failures)} failed")

    def test_reads_beside_captures_never_fail_busy(self):
        sessions = [f"{n:064x}" for n in range(1, 4)]
        leases = [self.exchange(session_ref=s)["lease_id"] for s in sessions]
        failures, lock, stop = [], threading.Lock(), threading.Event()

        def capturing(index):
            n = 100 + index * 1000
            while not stop.is_set():
                n += 1
                with self.open(append=True) as store:
                    store.capture(self.owner, self.namespace, f"c{n}", observation(n))

        def reading(index):
            for _ in range(12):
                try:
                    self.invoke(
                        "viewer_read",
                        dict(
                            lease_id=leases[index], session_ref=sessions[index], query="", cursor=""
                        ),
                    )
                except Exception as exc:
                    with lock:
                        failures.append(repr(exc))

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            writers = [executor.submit(capturing, i) for i in range(2)]
            readers = [executor.submit(reading, i) for i in range(3)]
            for future in readers:
                future.result(timeout=60)
            stop.set()
            for future in writers:
                future.result(timeout=60)
        self.assertEqual([], failures, f"{len(failures)} failed")

    def test_simultaneous_legitimate_exchanges_all_succeed(self):
        barrier = threading.Barrier(8)
        sessions = [f"{n:064x}" for n in range(1, 9)]

        def attempting(session):
            barrier.wait(5)
            return self.exchange(session_ref=session)["lease_id"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            leases = list(executor.map(attempting, sessions))
        self.assertEqual(8, len(set(leases)))

    def test_an_unregistered_exchange_credential_cannot_starve_a_legitimate_backend(self):
        with self.open() as store:
            intruder = store.grant(self.owner, "intruder", "demo", ["viewer_exchange"])
        stop, attempts, lock = threading.Event(), [], threading.Lock()

        def hammering():
            while not stop.is_set():
                try:
                    self.invoke("viewer_exchange", self.exchange_args, intruder)
                except LocalError as exc:
                    with lock:
                        attempts.append(exc.code)

        failures = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            attackers = [executor.submit(hammering) for _ in range(3)]
            try:
                for n in range(1, 31):
                    try:
                        self.exchange(session_ref=f"{n:064x}")
                    except Exception as exc:
                        failures.append(repr(exc))
            finally:
                stop.set()
                for future in attackers:
                    future.result(timeout=30)
        self.assertEqual([], failures, f"{len(failures)} failed")
        self.assertTrue(attempts)
        self.assertEqual({"denied"}, set(attempts))

    def test_native_delegate_refuses_exchange_only_capability(self):
        with self.open() as store:
            with self.assertRaises(LocalError) as caught:
                store.delegate("subject", "demo", ["viewer_exchange"], 1000)
            self.assertEqual("invalid_delegation", caught.exception.code)

    def test_read_holds_lease_against_close_and_parallel_admission_is_bounded(self):
        lease = self.exchange()["lease_id"]
        entered, resume = threading.Event(), threading.Event()

        def reading():
            with self.open(self.backend, release=True) as store:

                def fault(stage):
                    if stage == "after_validation":
                        entered.set()
                        if not resume.wait(2):
                            raise AssertionError("test release barrier timed out")

                store.fault = fault
                return delivered(
                    Viewer(store).execute(
                        self.backend,
                        "viewer_read",
                        dict(lease_id=lease, session_ref=SESSION, query="", cursor=""),
                    )
                )

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(reading)
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(Exception) as busy:
                    self.close_lease(lease)
                # The lease is in use: a lock timeout, which HTTP answers as a retryable 429.
                self.assertEqual("55P03", busy_sqlstate(busy.exception))
            finally:
                resume.set()
            self.assertEqual([], future.result()["data"]["items"])
        self.close_lease(lease)
        for _ in range(15):
            self.exchange()

        def attempting(_):
            try:
                self.exchange()
                return True
            except LocalError as exc:
                self.assertEqual("service_busy", exc.code)
                return False
            except Exception as exc:
                # Waited for the admission lock longer than its bound: still a retryable busy.
                self.assertEqual("55P03", busy_sqlstate(exc))
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(attempting, range(8)))
        self.assertEqual(1, sum(results))
