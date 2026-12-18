"""P05 checkpoint and operation recovery tests against actual SQLite and durable files."""

import copy
import json
import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import test_knowledge as knowledge_helpers
import test_retrieval as retrieval_helpers
from migration_helpers import historical_inventory

from memoryking.adapters import blobs as blobfiles
from memoryking.adapters.knowledge_store import Knowledge
from memoryking.adapters.local_ipc import Server, request
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.retrieval import Retrieval
from memoryking.adapters.token_count import encoding, estimate
from memoryking.adapters.working import MUTATIONS, Working
from memoryking.contracts.canonical import ContractError
from memoryking.contracts.validation import validate_working
from memoryking.domain.briefing_text import RESUME_ID_ROOM
from memoryking.domain.local import LocalError

ROOT = Path(__file__).resolve().parents[1]


def checkpoint():
    return json.loads((ROOT / "fixtures/contracts/checkpoint.json").read_text())


class WorkingTests(unittest.TestCase):
    setUp = knowledge_helpers.KnowledgeTests.setUp
    tearDown = knowledge_helpers.KnowledgeTests.tearDown
    run_k = knowledge_helpers.KnowledgeTests.run_k
    body = knowledge_helpers.KnowledgeTests.body
    propose = knowledge_helpers.KnowledgeTests.propose
    review = knowledge_helpers.KnowledgeTests.review
    fails = retrieval_helpers.RetrievalTests.fails
    clock = retrieval_helpers.RetrievalTests.clock
    run_r = retrieval_helpers.RetrievalTests.run_r
    constraint = retrieval_helpers.RetrievalTests.constraint

    def scope(self, **kw):
        return {"project": "p", "task": "task", "run": None, **kw}

    def command(self, action, args, key=None):
        self.n += 1
        result = {
            "version": 1,
            "incarnation": self.store.incarnation,
            "action": action,
            "args": args,
        }
        if action in MUTATIONS:
            result["key"] = key or f"w{self.n}"
        return result

    def execute(self, command, credential=None, raw=False):
        output = []
        Working(self.store).execute(credential or self.owner, command).emit(output.append)
        return output[0] if raw else json.loads(output[0])

    def save(self, body=None, revision=0, credential=None, key=None, **kw):
        return self.execute(
            self.command(
                "save",
                {
                    **self.scope(),
                    "expected_revision": revision,
                    "readers": ["owner"],
                    "checkpoint": body or checkpoint(),
                    **kw,
                },
                key,
            ),
            credential,
        )

    def resume(self, credential=None, raw=False, **kw):
        return self.execute(
            self.command(
                "resume",
                {
                    **self.scope(),
                    "checkpoint": None,
                    "bindings": [{}],
                    "max_output_tokens": 6000,
                    "tokenizer": "cl100k_base",
                    **kw,
                },
            ),
            credential,
            raw,
        )

    def assign(self, writer="worker", revision=1):
        return self.execute(
            self.command(
                "assign_writer",
                {
                    **self.scope(),
                    "expected_revision": revision,
                    "writer": writer,
                    "reason": "test_reassignment",
                },
            )
        )

    def intent(self, operation="op", **kw):
        return self.execute(
            self.command(
                "operation_intent",
                {
                    **self.scope(),
                    "operation": operation,
                    "target_hash": "a" * 64,
                    "parameters_hash": "b" * 64,
                    "method": "readback",
                    "provider_key": None,
                    **kw,
                },
            )
        )

    def transition(self, state, revision, credential=None, key=None, **kw):
        args = {
            "project": "p",
            "operation": "op",
            "expected_revision": revision,
            "state": state,
            "reconciled": False,
            "evidence": [],
            "result_hash": None,
            **kw,
        }
        if state in {"succeeded", "failed"}:
            args.update(
                evidence=kw.get(
                    "evidence", [{"kind": "observation", "id": self.obs["observation"]}]
                ),
                result_hash=kw.get("result_hash", "c" * 64),
            )
        return self.execute(self.command("operation_transition", args, key), credential)

    def operations(self):
        return self.execute(self.command("operations", self.scope()))["operations"]

    def long_history(self, resolved=40):
        """One open intent recorded first, then `resolved` succeeded operations after it."""
        self.intent(operation="open-first")
        for number in range(resolved):
            name = f"done{number:02d}"
            self.intent(operation=name)
            self.transition("dispatching", 1, operation=name)
            self.transition("succeeded", 2, operation=name)

    def tenant_id(self):
        return self.store.db.execute("SELECT tenant FROM tenants").fetchone()[0]

    def fabricate_checkpoints(self, streams, revisions, prefix="bulk"):
        """Insert `streams` ordinary streams of `revisions` available checkpoints each.

        Direct rows stand in for thousands of real saves: the capacity and release rules
        read these tables, and the real-save path is exercised by the tests around them.
        """
        tenant, body = self.tenant_id(), json.dumps(checkpoint(), sort_keys=True)
        with self.store.transaction():
            for number in range(streams):
                task = f"{prefix}{number}"
                for revision in range(1, revisions + 1):
                    ident = f"ckpt_{task}_{revision}"
                    self.store.db.execute(
                        "INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            tenant,
                            ident,
                            "p",
                            task,
                            "task",
                            revision,
                            "owner",
                            self.store.incarnation,
                            1,
                            body if revision == revisions else "{}",
                            "0" * 64,
                            '["owner"]',
                            "[]",
                            "available",
                            1,
                        ),
                    )
                self.store.db.execute(
                    "INSERT INTO checkpoint_streams VALUES (?,?,?,?,?,?,?,?)",
                    (tenant, "p", task, "task", "owner", revisions, self.store.incarnation, ident),
                )

    def checkpoint_capacity(self):
        return self.store.status(self.owner, "p")["capacity"]["checkpoints"]

    def restart(self):
        self.store.close()
        self.store = LocalStore(self.data, self.control)
        self.k = Knowledge(self.store)

    def summarize(self, credential=None, key=None, **kw):
        return self.execute(
            self.command(
                "summarize",
                {
                    **self.scope(),
                    "checkpoint": None,
                    "source": "extractive",
                    "text": None,
                    "permit": None,
                    "readers": None,
                    **kw,
                },
                key,
            ),
            credential,
        )

    def test_summaries_are_derived_artifacts_shown_first_on_resume(self):
        saved = self.save(readers=["owner", "reader"])
        self.store.grant(self.owner, "reader", "p", ["read"])
        before = self.resume()
        self.assertIsNone(before["summary"])
        self.store.capture(
            self.owner,
            self.ns,
            "later",
            {
                "version": 1,
                "project": "p",
                "source": "pytest",
                "source_event": "later",
                "text": "SECRET later observation text",
                "readers": None,
                "classification": "internal",
                "observed_at_ms": 2,
            },
        )
        result = self.summarize(key="s1")
        self.assertEqual(result["status"], "derived")
        self.assertEqual(result["method"], "extractive-v1")
        self.assertEqual(result["checkpoint"], saved["checkpoint"])
        self.assertIn(
            "1 observation recorded since the checkpoint (from pytest)", result["summary"]
        )
        self.assertNotIn("SECRET", result["summary"])
        kinds = sorted(d["kind"] for d in result["sources"])
        self.assertEqual(kinds, ["checkpoint", "observation"])
        again = self.summarize(key="s1")  # idempotent replay, new receipt and instant
        self.assertTrue(again["replayed"])
        for field in ("summary", "method", "checkpoint", "sources", "readers"):
            self.assertEqual(again[field], result[field])
        replay = self.run_r("replay", {"project": "p", "receipt": result["receipt"]})
        self.assertEqual(replay["schema"], "session-summary-v1")
        self.assertEqual(replay["summary"], result["summary"])
        self.assertEqual(replay["receipt"], result["receipt"])
        after = self.resume()
        self.assertEqual(after["summary"]["text"], result["summary"])
        self.assertEqual(after["summary"]["receipt"], result["receipt"])
        self.assertEqual(after["summary"]["author"], "owner")
        text = self.resume(format="text")["text"]
        self.assertIn("## Where this left off", text)
        self.assertLess(text.index("Where this left off"), text.index("Where it stands"))
        # A reader of the checkpoint sees the summary; a restricted summary is reader-bound.
        reader = self.store.grant(self.owner, "reader", "p", ["read"])
        self.assertEqual(self.resume(credential=reader)["summary"]["text"], result["summary"])
        narrow = self.summarize(key="s2", readers=["owner"])
        self.assertEqual(self.resume()["summary"]["receipt"], narrow["receipt"])
        self.assertEqual(self.resume(credential=reader)["summary"]["receipt"], result["receipt"])
        # A provider summary without an audited reply is refused.
        self.fails(
            "summary_source_invalid",
            lambda: self.summarize(
                key="s3", source="provider", text="made up", permit="permit_" + "0" * 32
            ),
        )
        self.fails("summary_source_invalid", lambda: self.summarize(key="s4", source="provider"))
        # A new revision starts without a summary; the old one stays with its checkpoint.
        self.save(revision=1, readers=["owner", "reader"])
        self.assertIsNone(self.resume()["summary"])
        kinds = [
            e["kind"]
            for e in self.store.db.execute(
                "SELECT kind FROM events WHERE subject=?", (saved["checkpoint"],)
            ).fetchall()
        ]
        self.assertIn("summary_derived", kinds)

    def test_purge_erases_summaries_derived_from_a_purged_checkpoint(self):
        body = checkpoint()
        body["objective"] = "SECRET-OBJECTIVE quoted"
        body["references"] = [{"kind": "observation", "id": self.obs["observation"]}]
        saved = self.save(body, key="save")
        result = self.summarize(key="s1")
        self.assertIn("SECRET-OBJECTIVE", result["summary"])
        self.store.purge(self.owner, self.obs["observation"])
        db = self.store.db
        self.assertEqual(
            db.execute(
                "SELECT state FROM checkpoints WHERE id=?", (saved["checkpoint"],)
            ).fetchone()[0],
            "purged",
        )
        artifact = db.execute(
            "SELECT state,body FROM rendered_artifacts WHERE id=?", (result["receipt"],)
        ).fetchone()
        self.assertEqual((artifact["state"], artifact["body"]), ("purged", None))
        self.assertIsNone(
            db.execute(
                "SELECT text FROM session_summaries WHERE id=?", (result["receipt"],)
            ).fetchone()
        )

    def test_idle_summary_scan_holds_the_store_lock_it_shares_with_requests(self):
        # The daemon runs the scan on its service thread while request threads use the
        # same connection; an unlocked scan made the first request fail with `denied`.
        self.store.summary_idle_ms = 1000
        held = []
        original = Working.idle_summaries

        def watch(working, *args):
            held.append(self.store.lock._is_owned())
            return original(working, *args)

        Working.idle_summaries = watch
        try:
            self.store.idle_summaries(self.clock().utc)
        finally:
            Working.idle_summaries = original
        self.assertEqual(held, [True])

    def test_idle_summaries_are_derived_once_by_the_owner_between_requests(self):
        clock = self.clock()
        saved = self.save()
        self.store.summary_idle_ms = 1000
        self.assertEqual(self.store.idle_summaries(clock.utc), 0)  # not idle yet
        clock.utc += 2000
        self.assertEqual(self.store.idle_summaries(clock.utc), 1)
        self.assertEqual(self.store.idle_summaries(clock.utc), 0)  # already summarized
        summary = self.resume()["summary"]
        self.assertEqual(summary["author"], "owner")
        self.assertEqual(summary["revision"], saved["revision"])
        self.store.summary_idle_ms = 0
        self.save(revision=1)
        clock.utc += 2000
        self.assertEqual(self.store.idle_summaries(clock.utc), 0)  # disabled
        self.store.summary_idle_ms = 1000
        self.store._last_summary_scan = 0
        self.store.housekeeping()
        self.assertIsNotNone(self.resume()["summary"])
        # A checkpoint the owner may not read is left alone.
        agent = self.store.grant(self.owner, "agent", "p", ["checkpoint", "read"])
        self.save(readers=["agent"], credential=agent, task="private")
        clock.utc += 2000
        self.assertEqual(self.store.idle_summaries(clock.utc), 0)

    def test_full_checkpoint_current_policy_and_exact_budget(self):
        body = checkpoint()
        saved = self.save(body)
        self.constraint("Always preserve rollback instructions")
        raw = self.resume(raw=True)
        packet = json.loads(raw)
        self.assertEqual(packet["status"], "ready")
        self.assertEqual(packet["checkpoint"]["state"], body)
        self.assertEqual(packet["checkpoint"]["id"], saved["checkpoint"])
        self.assertEqual(packet["constraints"][0]["text"], "Always preserve rollback instructions")
        self.assertEqual(
            packet["usage"]["output_tokens"], len(encoding().encode_ordinary(raw.decode()))
        )
        self.assertLessEqual(packet["usage"]["output_tokens"], 6000)
        self.restart()
        self.assertEqual(self.resume()["checkpoint"]["state"], body)

    def test_a_text_resume_budget_counts_the_rendered_text_and_names_the_minimum(self):
        self.save(checkpoint())
        full = self.resume(format="text", tokenizer="chars-estimate-v1")
        self.assertEqual(full["format"], "text")
        self.assertEqual(full["usage"]["counted"], "rendered_text")
        needed = full["usage"]["output_tokens"]
        self.assertEqual(
            needed, estimate(full["text"]), "the usage is the count of the text the model reads"
        )
        fits = self.resume(format="text", tokenizer="chars-estimate-v1", max_output_tokens=needed)
        self.assertNotEqual(fits["status"], "budget_insufficient")
        # One token short, the text leaves out what it must and says so, with the budget
        # that shows it all; the essentials are whole.
        short = self.resume(
            format="text", tokenizer="chars-estimate-v1", max_output_tokens=needed - 1
        )
        self.assertNotEqual(short["status"], "budget_insufficient")
        self.assertLessEqual(short["usage"]["output_tokens"], needed - 1)
        whole = needed + RESUME_ID_ROOM  # room for another call's receipt and ids
        self.assertEqual(short["omitted_for_budget"]["budget_to_include"], whole)
        self.assertIn("## Left out for budget", short["text"])
        self.assertIn(f"about {whole} tokens", short["text"])
        self.assertIn("## Where it stands", short["text"])
        self.assertIn("## Next actions", short["text"])
        # Below what the essentials need, nothing is cut: the reply names the minimum.
        tiny = self.resume(format="text", tokenizer="chars-estimate-v1", max_output_tokens=256)
        self.assertEqual(tiny["status"], "budget_insufficient")
        minimum = tiny["minimum_required_tokens"]
        self.assertLess(minimum, needed)
        self.assertIn(f"at least {minimum} tokens", tiny["text"])
        least = self.resume(format="text", tokenizer="chars-estimate-v1", max_output_tokens=minimum)
        self.assertNotEqual(least["status"], "budget_insufficient")
        self.assertEqual(
            "budget_insufficient",
            self.resume(
                format="text", tokenizer="chars-estimate-v1", max_output_tokens=minimum - 1
            )["status"],
        )

    def test_essential_set_never_truncated_and_capture_gaps_explicit(self):
        body = checkpoint()
        body["hard_constraints"] = ["Unabridged safety instruction " * 200]
        body["capture"]["gaps"] = ["Tool result was not observed"]
        self.save(body)
        small = self.resume(max_output_tokens=400)
        self.assertEqual(small["status"], "budget_insufficient")
        self.assertGreater(small["minimum_required_tokens"], 400)
        self.assertIsNone(small["checkpoint"])
        self.assertFalse(small["usage"]["budget_compliant"])
        full = self.resume()
        self.assertEqual(full["status"], "incomplete")
        self.assertEqual(full["checkpoint"]["state"], body)

    def test_compare_and_swap_run_boundaries_and_writer_reassignment(self):
        self.save()
        self.fails("checkpoint_revision_conflict", lambda: self.save())
        worker = self.store.grant(self.owner, "worker", "p", ["read", "checkpoint"])
        self.fails(
            "checkpoint_writer_denied",
            lambda: self.save(revision=1, credential=worker, readers=["worker"]),
        )
        self.assertEqual(
            self.save(credential=worker, readers=["worker"], run="separate")["revision"], 1
        )
        self.assertEqual(self.assign()["revision"], 2)
        self.fails("checkpoint_writer_denied", lambda: self.save(revision=2))
        self.fails("checkpoint_unavailable", lambda: self.resume(credential=worker))
        self.save(revision=2, credential=worker, readers=["worker"])
        self.assertEqual(self.resume(credential=worker)["checkpoint"]["writer"], "worker")

    def test_competing_cas_writers_have_one_winner(self):
        self.save()
        commands = [
            self.command(
                "save",
                {
                    **self.scope(),
                    "expected_revision": 1,
                    "readers": ["owner"],
                    "checkpoint": checkpoint(),
                },
            )
            for _ in range(2)
        ]

        def run(command):
            try:
                return self.execute(command)["revision"]
            except LocalError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(run, commands))
        self.assertCountEqual(results, [2, "checkpoint_revision_conflict"])

    def test_current_retry_hash_and_grants_before_retry(self):
        worker = self.store.grant(self.owner, "worker", "p", ["read", "checkpoint"])
        args = {
            **self.scope(),
            "expected_revision": 0,
            "readers": ["worker"],
            "checkpoint": checkpoint(),
        }
        command = self.command("save", args, "stable")
        first = self.execute(command, worker)
        retry = self.execute(command, worker)
        self.assertEqual(first["checkpoint"], retry["checkpoint"])
        self.assertFalse(first["replayed"])
        self.assertTrue(retry["replayed"])
        different = copy.deepcopy(command)
        different["args"]["checkpoint"]["objective"] = "Different objective"
        self.fails("idempotency_conflict", lambda: self.execute(different, worker))
        self.store.revoke(self.owner, "worker", "p")
        self.fails("denied", lambda: self.execute(command, worker))

    def replay_result(self, credential, command):
        return Retrieval(self.store).execute(credential, command)

    def test_complete_evidence_closure_and_replay_reauthorization(self):
        reader = self.store.grant(self.owner, "reader", "p", ["read"])
        body = checkpoint()
        body["findings"][0]["evidence"] = [{"kind": "observation", "id": self.obs["observation"]}]
        self.save(body, readers=["owner", "reader"])
        packet = self.resume(credential=reader)
        replay = {
            "version": 1,
            "incarnation": self.store.incarnation,
            "action": "replay",
            "args": {"project": "p", "receipt": packet["receipt"]},
        }
        self.store.db.execute("UPDATE observations SET readers=?", (json.dumps(["owner"]),))
        self.fails("checkpoint_evidence_unavailable", lambda: self.resume(credential=reader))
        self.fails("replay_denied", lambda: self.replay_result(reader, replay))
        self.store.db.execute("UPDATE observations SET readers='null'")
        self.store.db.execute("UPDATE checkpoints SET readers=?", (json.dumps(["owner"]),))
        self.fails("replay_denied", lambda: self.replay_result(reader, replay))

    def test_purge_erases_checkpoint_copies_and_retires_retries(self):
        body = checkpoint()
        body["references"] = [{"kind": "observation", "id": self.obs["observation"]}]
        saved = self.save(body, key="save")
        packet = self.resume()
        self.store.purge(self.owner, self.obs["observation"])
        self.assertIsNone(
            self.store.db.execute(
                "SELECT body FROM checkpoints WHERE id=?", (saved["checkpoint"],)
            ).fetchone()[0]
        )
        self.assertIsNone(
            self.store.db.execute(
                "SELECT body FROM rendered_artifacts WHERE id=?", (packet["receipt"],)
            ).fetchone()[0]
        )
        self.fails("checkpoint_unavailable", self.resume)

    def test_dirty_artifact_manifest_does_not_claim_durable_bytes(self):
        body = checkpoint()
        body["repository"].update(
            dirty=True,
            artifacts=[
                {
                    "path": "change.patch",
                    "availability": "external",
                    "observation": None,
                    "content_hash": None,
                    "required": True,
                }
            ],
        )
        self.save(body)
        result = self.resume()
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("required_artifact_not_durable", result["recovery_gaps"])
        artifact = body["repository"]["artifacts"][0]
        artifact.update(
            availability="stored",
            observation=self.obs["observation"],
            content_hash=self.span["content_hash"],
        )
        self.save(body, revision=1)
        self.assertEqual(self.resume()["status"], "ready")
        blob = self.store.db.execute("SELECT blob FROM observations").fetchone()[0]
        path = blobfiles.blob_path(self.data, self.tenant, blob)
        self.assertTrue(path.is_file())
        path.unlink()
        self.assertEqual(self.resume()["status"], "incomplete")
        self.fails("artifact_unavailable", lambda: self.save(body, revision=2))

    def test_unsafe_artifact_paths_evidence_free_success_and_duplicates_reject(self):
        for path in ["/tmp/a", "../a", "a//b", "a\\b", "a/./b"]:
            body = checkpoint()
            body["repository"]["artifacts"] = [
                {
                    "path": path,
                    "availability": "missing",
                    "observation": None,
                    "content_hash": None,
                    "required": True,
                }
            ]
            self.fails("artifact_path_invalid", lambda body=body: self.save(body))
        body = checkpoint()
        body["acceptance"][0]["state"] = "passed"
        self.fails("verification_evidence_required", lambda: self.save(body))
        body["acceptance"][0]["state"] = "waived"
        self.fails("waiver_decision_required", lambda: self.save(body))
        body = checkpoint()
        body["acceptance"] *= 2
        self.fails("duplicate_criterion", lambda: self.save(body))

    def test_unknown_constraint_applicability_still_returns_the_callers_own_checkpoint(self):
        self.save()
        self.intent(operation="uncertain")
        self.transition("dispatching", 1, operation="uncertain")
        derived = self.summarize(key="before-block")
        self.constraint(
            "Never touch production data",
            selector={
                "selector_version": "1",
                "any_of": [{"all_of": [{"field": "environment", "op": "eq", "value": "prod"}]}],
            },
        )
        packet = self.resume()
        self.assertEqual(packet["status"], "blocked")
        self.assertEqual(packet["reason"], "applicability_unknown")
        self.assertEqual(packet["unbound_fields"], ["environment"])
        self.assertEqual(packet["checkpoint"]["revision"], 1)
        self.assertEqual(packet["constraints"], [])
        self.assertNotIn("Never touch production", json.dumps(packet))
        # An effect that may or may not have happened is shown beside the blocked checkpoint,
        # with the latest summary the reader may see.
        self.assertEqual(
            [(o["id"], o["state"], o["reconciliation_required"]) for o in packet["operations"]],
            [("uncertain", "dispatching", True)],
        )
        self.assertFalse(packet["operations_truncated"])
        self.assertEqual(packet["summary"]["receipt"], derived["receipt"])
        text = self.resume(format="text")
        self.assertIn("## Open operations", text["text"])
        self.assertIn("uncertain: dispatching **reconcile before repeating**", text["text"])
        self.assertIn("## Where this left off", text["text"])
        self.assertEqual(text["status"], "blocked")
        self.assertIn("Missing binding fields: `environment`", text["text"])
        self.assertIn("Mandatory constraints: unresolved", text["text"])
        self.assertIn(checkpoint()["objective"], text["text"])
        # Bound, the same stream resumes ready with the constraint resolved.
        ready = self.resume(bindings=[{"environment": "prod"}])
        # (incomplete, not ready, only because the operation above is still uncertain).
        self.assertEqual(ready["status"], "incomplete")
        self.assertEqual(ready["reason"], "recovery_reconciliation_required")
        self.assertEqual(ready["operations"], packet["operations"])
        self.assertEqual(ready["constraints"][0]["text"], "Never touch production data")
        self.assertNotIn("unbound_fields", ready)
        # Other consumers of the same state still get no checkpoint from a blocked read.
        summary = self.summarize(key="blocked-summary")
        self.assertNotIn("Never touch production", json.dumps(summary))
        # And a save over the unresolved stream is an ordinary revision.
        self.assertEqual(self.save(revision=1, key="second")["revision"], 2)

    def test_hidden_policy_blocks_and_expiry_uses_persisted_instant(self):
        reader = self.store.grant(self.owner, "reader", "p", ["read"])
        self.save(readers=["owner", "reader"])
        self.constraint("Private compulsory rule", readers=["owner"])
        packet = self.resume(credential=reader)
        self.assertEqual(packet["status"], "blocked")
        self.assertIsNone(packet["checkpoint"])
        self.assertNotIn("Private compulsory", json.dumps(packet))
        clock = self.clock()
        expiring = self.store.grant(self.owner, "expiring", "p", ["read"], expires=clock.utc + 50)
        self.save(revision=1, readers=["owner", "expiring"])
        self.store.fault = lambda point: clock.advance(100) if point == "after_validation" else None
        output = self.resume(credential=expiring)
        self.assertLess(output["evaluated_ms"], clock.utc)
        self.store.fault = lambda point: None
        self.fails("denied", lambda: self.resume(credential=expiring))

    def test_release_deadline_rolls_back_before_commit(self):
        clock = self.clock()
        self.save()
        count = self.store.db.execute("SELECT count(*) FROM receipts").fetchone()[0]
        self.store.fault = lambda point: (
            clock.advance(5001) if point == "after_validation" else None
        )
        self.fails("release_expired", self.resume)
        self.assertEqual(
            self.store.db.execute("SELECT count(*) FROM receipts").fetchone()[0], count
        )

    def test_operation_state_machine_retry_and_no_automatic_redispatch(self):
        self.save()
        epoch = self.store.db.execute("SELECT policy_epoch FROM tenants").fetchone()[0]
        self.intent()
        self.assertEqual(
            self.store.db.execute("SELECT policy_epoch FROM tenants").fetchone()[0], epoch
        )
        first = self.transition("dispatching", 1, key="dispatch")
        retry = self.transition("dispatching", 1, key="dispatch")
        self.assertFalse(first["replayed"])
        self.assertTrue(retry["replayed"])
        self.restart()
        self.assertTrue(self.operations()[0]["reconciliation_required"])
        self.assertEqual(self.resume()["status"], "incomplete")
        self.transition("unknown", 2)
        self.fails("operation_transition_invalid", lambda: self.transition("dispatching", 3))
        self.fails("operation_reconciliation_required", lambda: self.transition("succeeded", 3))
        self.fails(
            "operation_result_evidence_required",
            lambda: self.transition("succeeded", 3, reconciled=True, evidence=[]),
        )
        self.transition("succeeded", 3, reconciled=True)
        self.assertEqual(self.resume()["status"], "ready")
        self.fails("operation_identity_consumed", self.intent)

    def test_stale_writer_cannot_dispatch_and_new_writer_sees_old_ambiguity(self):
        self.save()
        self.intent()
        self.transition("dispatching", 1)
        worker = self.store.grant(self.owner, "worker", "p", ["read", "checkpoint"])
        self.assign()
        self.fails("checkpoint_writer_denied", lambda: self.transition("dispatching", 1))
        body = checkpoint()
        body["operation_ids"] = ["op"]
        self.save(body, revision=2, credential=worker, readers=["worker"])
        result = self.resume(credential=worker)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["operations"][0]["principal"], "owner")

    def test_backup_restore_retains_independent_operation_identity(self):
        self.save()
        backup = self.root / "backup"
        self.store.backup(backup)
        old = self.store.incarnation
        self.intent()
        self.transition("dispatching", 1)
        self.store.close()
        self.owner = LocalStore.restore(self.data, self.control, backup).read_text()
        self.store = LocalStore(self.data, self.control)
        self.k = Knowledge(self.store)
        self.assertNotEqual(self.store.incarnation, old)
        operation = self.operations()[0]
        self.assertEqual(operation["state"], "dispatching")
        self.assertTrue(operation["reconciliation_required"])
        self.fails("history_changed", self.resume)
        self.fails("checkpoint_reconciliation_required", lambda: self.save(revision=1))
        self.assign(writer="owner")
        self.fails("operation_identity_consumed", self.intent)
        self.fails("operation_reconciliation_required", lambda: self.transition("dispatching", 2))
        self.transition("succeeded", 2, reconciled=True)
        self.assertFalse(self.operations()[0]["reconciliation_required"])
        self.save(revision=2)
        self.assertEqual(self.resume()["status"], "ready")

    def test_independent_journal_crash_replays_intent_and_original_retry(self):
        self.save()
        command = self.command(
            "operation_intent",
            {
                **self.scope(),
                "operation": "op",
                "target_hash": "a" * 64,
                "parameters_hash": "b" * 64,
                "method": "manual",
                "provider_key": None,
            },
            "crash",
        )
        self.store.close()
        script = """
import json,os,sys
from pathlib import Path
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.working import Working
store=LocalStore(Path(sys.argv[1]),Path(sys.argv[2]))
store.fault=lambda point: os._exit(71) if point=='after_journal' else None
Working(store).execute((Path(sys.argv[2])/'owner.credential').read_text(),json.loads(sys.argv[3]))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.data), str(self.control), json.dumps(command)],
            env={k: v for k, v in os.environ.items() if k not in {"PYTHONHOME", "PYTHONPATH"}},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 71, result.stderr)
        self.store = LocalStore(self.data, self.control)
        self.assertEqual(self.operations()[0]["state"], "intent_recorded")
        self.assertTrue(self.execute(command)["replayed"])

    def test_real_socket_working_request_and_closed_schema(self):
        server = Server(self.store)
        socket = server.path
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            command = self.command(
                "save",
                {
                    **self.scope(),
                    "expected_revision": 0,
                    "readers": ["owner"],
                    "checkpoint": checkpoint(),
                },
            )
            result = request(socket, self.owner, "working", {"command": command})
            self.assertEqual(result["status"], "durable")
            bad = copy.deepcopy(command)
            bad["args"]["checkpoint"]["hidden_chain_of_thought"] = "not accepted"
            self.fails("invalid_request", lambda: self.execute(bad))
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_shared_contract_vectors(self):
        vectors = json.loads((ROOT / "fixtures/contracts/working-vectors.json").read_text())
        for vector in vectors:
            with self.subTest(vector=vector["name"]):
                if vector["valid"]:
                    validate_working(vector["request"])
                else:
                    with self.assertRaises(ContractError):
                        validate_working(vector["request"])

    def test_restore_retains_safe_operation_identity_when_result_source_was_lost(self):
        self.save()
        backup = self.root / "backup"
        self.store.backup(backup)
        self.intent()
        self.transition("dispatching", 1)
        extra = self.store.capture(
            self.owner,
            self.ns,
            "late",
            {
                "version": 1,
                "project": "p",
                "source": "test",
                "source_event": "late",
                "text": "External result observed after backup",
                "readers": ["owner"],
                "classification": "internal",
                "observed_at_ms": 1,
            },
        )
        self.transition(
            "succeeded", 2, evidence=[{"kind": "observation", "id": extra["observation"]}]
        )
        self.store.close()
        self.owner = LocalStore.restore(self.data, self.control, backup).read_text()
        self.store = LocalStore(self.data, self.control)
        operation = self.operations()[0]
        self.assertEqual(operation["state"], "succeeded")
        self.assertFalse(operation["evidence_available"])
        self.assertEqual(operation["evidence"], [])
        self.assertIsNone(operation["result_hash"])
        self.assertTrue(operation["reconciliation_required"])
        self.fails("operation_reconciliation_required", lambda: self.transition("succeeded", 3))
        self.transition("succeeded", 3, reconciled=True)
        self.assertFalse(self.operations()[0]["reconciliation_required"])

    def test_schema_three_migrates_without_rewriting_existing_observations(self):
        import sqlite3

        self.store.close()
        with sqlite3.connect(self.data / "store.sqlite") as db:
            for table in ["checkpoint_streams", "checkpoints", "operation_intents"]:
                db.execute("DROP TABLE " + table)
            historical_inventory(db, 3)
        self.store = LocalStore(self.data, self.control)
        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0], 22)
        self.assertEqual(
            self.store.db.execute("SELECT id FROM observations").fetchone()[0],
            self.obs["observation"],
        )
        self.save()
        self.assertEqual(self.resume()["status"], "ready")

    def test_text_resume_reads_as_a_handover_note(self):
        body = checkpoint()
        body["failed_attempts"] = [
            {
                "action": "Increase every timeout",
                "outcome": "Exceeded the deadline",
                "do_not_repeat_when": "the total deadline is unchanged",
            }
        ]
        saved = self.save(body)
        packet = self.resume(format="text")
        self.assertEqual(packet["format"], "text")
        text = packet["text"]
        self.assertTrue(text.startswith("# Resume: " + body["objective"]))
        self.assertIn("## Where it stands", text)
        self.assertIn(body["current_state"], text)
        self.assertIn("## Next actions", text)
        self.assertIn("1. " + body["next_actions"][0], text)
        self.assertIn("## Do not repeat", text)
        self.assertIn("Increase every timeout", text)
        self.assertIn("## Blockers", text)
        self.assertIn(saved["checkpoint"], text)
        self.assertNotIn("checkpoint", {k for k in packet if k != "receipt"})

    def test_capacity_rejects_before_a_stream_becomes_unresumable(self):
        self.save()
        for number in range(32):
            self.intent(operation=f"op{number}")
        self.fails("operation_scope_capacity", lambda: self.intent(operation="overflow"))
        self.assertEqual(len(self.resume(max_output_tokens=16000)["operations"]), 32)
        self.assertEqual(
            self.store.status(self.owner, "p")["capacity"]["operation_intents"]["used"], 32
        )
        # Resolving an intent releases its slot while its identity stays consumed.
        self.transition("dispatching", 1, operation="op0")
        self.transition("succeeded", 2, operation="op0")
        self.intent(operation="overflow")
        self.fails("operation_identity_consumed", lambda: self.intent(operation="op0"))
        self.assertEqual(
            self.store.status(self.owner, "p")["capacity"]["operation_intents"]["used"], 32
        )

    def test_a_long_task_resumes_with_every_open_operation_and_the_newest_resolved(self):
        self.save()
        self.long_history()  # 41 recorded operations: past the 32 a stream may hold open
        listed = self.execute(self.command("operations", self.scope()))
        self.assertEqual(len(listed["operations"]), 32)
        self.assertTrue(listed["operations_truncated"])
        # The oldest operation is still unresolved, so truncation can never hide it.
        ids = [op["id"] for op in listed["operations"]]
        self.assertIn("open-first", ids)
        self.assertEqual(
            [op["state"] for op in listed["operations"] if op["id"] == "open-first"],
            ["intent_recorded"],
        )
        self.assertEqual(sum(op["state"] == "succeeded" for op in listed["operations"]), 31)
        self.assertIn("done39", ids)
        self.assertNotIn("done00", ids)
        packet = self.resume(max_output_tokens=16000)
        self.assertEqual(len(packet["operations"]), 32)
        self.assertTrue(packet["operations_truncated"])
        self.assertIn("open-first", [op["id"] for op in packet["operations"]])
        summary = self.summarize()
        self.assertEqual(summary["method"], "extractive-v1")

    def test_every_open_operation_is_returned_even_when_they_fill_the_window(self):
        self.save()
        for number in range(32):
            self.intent(operation=f"open{number:02d}")
        packet = self.resume(max_output_tokens=16000)
        self.assertEqual(len(packet["operations"]), 32)
        self.assertFalse(packet["operations_truncated"])
        # Resolve one, add resolved history past the bound: all 31 open stay, no error.
        self.transition("dispatching", 1, operation="open00")
        self.transition("succeeded", 2, operation="open00")
        for number in range(3):
            name = f"later{number}"
            self.intent(operation=name)
            self.transition("dispatching", 1, operation=name)
            self.transition("succeeded", 2, operation=name)
        listed = self.execute(self.command("operations", self.scope()))
        self.assertTrue(listed["operations_truncated"])
        ids = {op["id"] for op in listed["operations"]}
        self.assertEqual({f"open{n:02d}" for n in range(1, 32)} - ids, set())
        self.assertEqual(len(listed["operations"]), 32)

    def test_unacknowledged_dispatch_is_recovered_as_ambiguous_after_deadline(self):
        self.save()
        self.intent()
        clock = self.clock()
        self.store.fault = lambda point: (
            clock.advance(5001) if point == "after_validation" else None
        )
        self.fails("release_expired", lambda: self.transition("dispatching", 1))
        self.fails("recovery_required", self.operations)
        self.store.close()
        self.store = LocalStore(self.data, self.control, clock=clock)
        self.assertTrue(self.operations()[0]["reconciliation_required"])
        self.assertEqual(self.operations()[0]["state"], "dispatching")

    def test_expired_retained_resumes_are_collected_without_losing_checkpoint(self):
        from memoryking.adapters.local_store import RETRY_MS

        self.save()
        old = self.resume()
        clock = self.clock()
        clock.advance(RETRY_MS)
        self.assertEqual(self.resume()["status"], "ready")
        row = self.store.db.execute(
            "SELECT state,body FROM rendered_artifacts WHERE id=?", (old["receipt"],)
        ).fetchone()
        self.assertEqual(tuple(row), ("expired", None))

    def test_status_reports_the_bounds_that_hold_history(self):
        capacity = self.store.status(self.owner, "p")["capacity"]
        for name, limit in {
            "checkpoints": 4096,
            "checkpoint_bytes": 268435456,
            "handoffs": 4096,
            "handoff_views": 4096,
            "experience_records": 10000,
        }.items():
            self.assertEqual(capacity[name], {"used": 0, "limit": limit, "warning": False}, name)
        self.save()
        self.assertEqual(self.checkpoint_capacity()["used"], 1)

    def test_old_revisions_stop_counting_and_a_full_tenant_checkpoints_again(self):
        self.fabricate_checkpoints(8, 512)  # 4,096 rows: the old refusal point
        full = self.checkpoint_capacity()
        self.assertEqual((full["used"], full["warning"]), (4096, True))
        self.save()  # refused as checkpoint_capacity before live counting and release
        # Above 80 percent of the bound an ordinary stream keeps its newest 32 revisions.
        self.assertEqual(self.checkpoint_capacity()["used"], 8 * 32 + 1)
        rows = self.store.db.execute("SELECT count(*) FROM checkpoints").fetchone()[0]
        self.assertEqual(rows, 4097)  # retired revisions stay as tombstones
        old, newest = (
            self.store.db.execute(
                "SELECT state,body,revision FROM checkpoints WHERE id=?", (f"ckpt_bulk0_{n}",)
            ).fetchone()
            for n in (480, 481)
        )
        self.assertEqual(tuple(old), ("retired", None, 480))
        self.assertEqual(tuple(newest)[0], "available")  # 512 - 31 is the oldest kept
        # The stream's revision number was never freed: compare-and-set still counts on.
        self.assertEqual(self.save(checkpoint(), 512, task="bulk0")["revision"], 513)
        self.fails("checkpoint_revision_conflict", lambda: self.save(revision=1, task="bulk0"))

    def test_housekeeping_retires_old_revisions_without_waiting_for_the_cap(self):
        self.fabricate_checkpoints(2, 200)
        self.assertEqual(self.checkpoint_capacity()["used"], 400)
        self.store.expire_results()
        self.assertEqual(self.checkpoint_capacity()["used"], 260)
        self.store.expire_results()
        self.assertEqual(self.checkpoint_capacity()["used"], 260)

    def test_a_restored_tenant_that_was_at_the_cap_checkpoints_again(self):
        from recovery_helpers import backup_fixture, restore_fixture

        self.fabricate_checkpoints(64, 32)  # 2,048 rows; ordinary streams within the window
        self.fabricate_checkpoints(64, 32, prefix="more")  # 4,096 live in all
        self.assertEqual(self.checkpoint_capacity()["used"], 4096)
        self.fails("checkpoint_capacity", lambda: self.save())
        archive = backup_fixture(self)
        restore_fixture(self, archive)
        self.assertEqual(self.checkpoint_capacity()["used"], 0)
        self.assertEqual(self.save()["revision"], 1)
        self.assertEqual(self.checkpoint_capacity()["used"], 1)
