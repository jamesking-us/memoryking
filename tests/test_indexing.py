"""Indexing speed settings, the batched loop, progress in `status`, and batched vectors.

The vector comparison runs the real model when it is installed (MEMORYKING_MODELS, else the
default models directory) and is skipped otherwise; everything else needs no model."""

import json
import os
import random
import time
import unittest
from unittest.mock import patch

from test_review_cli import DaemonCase

from memoryking import __main__ as cli
from memoryking import semantic
from memoryking.adapters import local_embeddings
from memoryking.adapters.local_embeddings import LocalOnnxEmbedding, default_threads
from memoryking.contracts.canonical import canonical_hash
from memoryking.domain.embeddings import EmbeddingBatch, cosine_ppm


class ThreadSettingTests(unittest.TestCase):
    def threads(self, value, cores=4):
        env = {} if value is None else {"MEMORYKING_EMBEDDING_THREADS": value}
        with (
            patch.dict(os.environ, env),
            patch.object(local_embeddings.os, "cpu_count", return_value=cores),
        ):
            if value is None:
                os.environ.pop("MEMORYKING_EMBEDDING_THREADS", None)
            return default_threads()

    def test_default_leaves_one_core_free_from_one_to_four_threads(self):
        self.assertEqual(self.threads(None, 4), 3)
        self.assertEqual(self.threads(None, 2), 1)
        self.assertEqual(self.threads(None, 1), 1)
        self.assertEqual(self.threads(None, 8), 4)
        self.assertEqual(self.threads(None, 64), 4)

    def test_the_setting_wins_but_never_exceeds_the_cores_and_junk_is_ignored(self):
        self.assertEqual(self.threads("3", 4), 3)
        self.assertEqual(self.threads("64", 4), 4)
        for junk in ("0", "-2", "many", ""):
            self.assertEqual(self.threads(junk, 4), 3, junk)


def model_available():
    return semantic.runtime_problem() is None and semantic.verified()


@unittest.skipUnless(model_available(), "the verified search model is not installed")
class BatchedVectorTests(unittest.TestCase):
    """Texts of mixed length give the same vectors alone, in a batch, and on another thread count."""

    @classmethod
    def setUpClass(cls):
        cls.model = LocalOnnxEmbedding(semantic.model_dir(), semantic.MODEL, threads=2)
        rng = random.Random(3)
        words = ["alpha", "brook", "cedar", "delta", "ember", "fjord", "grove", "harbor"]
        cls.texts = [
            f"turn {n}: " + " ".join(rng.choice(words) for _ in range(size))
            for n, size in enumerate(
                [3, 900, 12, 150, 40, 700, 8, 300, 60, 520, 2, 90, 450, 25, 1, 200]
            )
        ]

    def test_a_mixed_length_batch_equals_one_at_a_time(self):
        alone = [self.model.embed([text]).vectors[0] for text in self.texts]
        together = self.model.embed(self.texts)
        self.assertEqual(len(together.vectors), len(self.texts))
        for one, many in zip(alone, together.vectors, strict=True):
            self.assertLessEqual(max(abs(a - b) for a, b in zip(one, many, strict=True)), 2)
            self.assertGreaterEqual(cosine_ppm(one, many), 999_999)
        # Documented measurement: identical on this model and runtime.
        self.assertEqual(alone, together.vectors)
        self.assertEqual(together.input_hashes, [canonical_hash(text) for text in self.texts])
        self.assertEqual(sum(together.input_token_counts), together.input_tokens)
        self.assertEqual(
            together.truncated, [count >= 512 for count in together.input_token_counts]
        )

    def test_the_order_of_the_texts_does_not_matter(self):
        forward = self.model.embed(self.texts).vectors
        backward = self.model.embed(self.texts[::-1]).vectors[::-1]
        self.assertEqual(forward, backward)

    def test_the_thread_count_does_not_change_a_vector(self):
        single = LocalOnnxEmbedding(semantic.model_dir(), semantic.MODEL, threads=1)
        self.assertEqual(
            single.embed(self.texts[:8]).vectors, self.model.embed(self.texts[:8]).vectors
        )

    def test_a_query_waits_for_at_most_one_group_of_a_document_batch(self):
        import threading
        import time

        many = threading.Thread(target=self.model.embed, args=(self.texts,))
        many.start()
        time.sleep(0.05)
        start = time.perf_counter()
        self.model.embed(["what did we decide?"], kind="query")
        waited = time.perf_counter() - start
        many.join()
        self.assertEqual(self.model.urgent, 0)
        self.assertLess(waited, 5.0)


class FakeBatchModel:
    """A LocalOnnxEmbedding that never loads a model; its vectors are fixed."""

    def __new__(cls):
        provider = object.__new__(LocalOnnxEmbedding)
        provider.fingerprint = semantic.fingerprint_of()
        provider.dimensions = 384
        provider.name = semantic.MODEL
        provider.kinds = True
        provider.calls = []

        def embed(texts, kind="document"):
            provider.calls.append(len(texts))
            return EmbeddingBatch(
                provider.fingerprint,
                384,
                [[1000000] + [0] * 383 for _ in texts],
                [canonical_hash(text) for text in texts],
                3 * len(texts),
                [False] * len(texts),
                [3] * len(texts),
            )

        provider.embed = embed
        return provider


class IdleLoopTests(DaemonCase):
    """An idle store is left alone: no claim request, so no receipt, lease renewal or anchor write."""

    def loop(self):
        from memoryking.embedding_loop import EmbeddingLoop

        provider = FakeBatchModel()
        self.store.embedder = provider
        loop = EmbeddingLoop(
            self.store, self.server.path, self.owner_file, provider, batch=4, records_per_call=4
        )
        loop.enable_new_projects()
        return loop, provider

    def settle(self, loop):
        while loop.tick():
            pass

    def counts(self):
        with self.store.lock:
            return (
                self.store.db.execute("SELECT count(*) FROM receipts").fetchone()[0],
                self.store.db.total_changes,
                dict(self.store.anchor),
            )

    def ticks(self, loop, n):
        from memoryking import embedding_worker

        with patch.object(embedding_worker, "run_batch", wraps=embedding_worker.run_batch) as run:
            done = [loop.tick() for _ in range(n)]
        return done, run.call_count

    def test_an_idle_loop_makes_no_request_and_writes_nothing(self):
        for n in range(3):
            self.capture(f"k{n}", f"Observation number {n} about the release train.")
        loop, provider = self.loop()
        self.settle(loop)
        self.assertEqual(sum(provider.calls), 3)
        before = self.counts()
        done, requests = self.ticks(loop, 20)
        self.assertEqual(done, [0] * 20)
        self.assertEqual(requests, 0)
        self.assertEqual(self.counts(), before)  # no receipt, no row changed, anchor untouched

    def test_a_record_added_while_idle_is_claimed_on_the_next_tick(self):
        self.capture("k0", "The first observation about the release train.")
        loop, provider = self.loop()
        self.settle(loop)
        self.assertEqual(self.ticks(loop, 3)[1], 0)
        self.capture("k1", "A second observation, written while the loop was idle.")
        done, requests = self.ticks(loop, 1)
        self.assertEqual(done, [1])
        self.assertGreaterEqual(requests, 1)
        self.assertEqual(sum(provider.calls), 2)

    def set_job(self, state, lease_until):
        with self.store.lock:
            self.store.db.execute(
                "UPDATE embedding_jobs SET state=?,lease_until=?,attempts=1,fence=fence+1 WHERE position=(SELECT max(position) FROM embedding_jobs WHERE observation IS NOT NULL)",
                (state, lease_until),
            )
            if self.store.db.in_transaction:
                self.store.db.commit()

    def test_a_job_whose_lease_has_expired_is_claimed_and_a_live_lease_is_not(self):
        self.capture("k0", "An observation about the release train.")
        loop, provider = self.loop()
        self.settle(loop)
        calls = sum(provider.calls)
        self.set_job("leased", self.store.clock.utc_ms() + 3_600_000)  # held by a live worker
        done, requests = self.ticks(loop, 3)
        self.assertEqual((done, requests), ([0, 0, 0], 0))
        self.set_job("leased", 1)  # the worker is gone and its lease ran out
        done, requests = self.ticks(loop, 1)
        self.assertEqual(done, [1])
        self.assertEqual(sum(provider.calls), calls + 1)

    def test_a_project_with_no_live_partition_is_left_to_the_claim_to_answer(self):
        self.capture("k0", "An observation about the release train.")
        loop, provider = self.loop()
        self.settle(loop)
        fingerprint = provider.fingerprint
        with self.store.lock:
            self.assertFalse(loop.has_work("p"))  # live partition, nothing to do
            self.assertTrue(loop.has_work("no-such-project"))  # no row: the claim says so
            for change in (
                "state='disabled'",  # a claim answers embedding_disabled
                "state='experimental',incarnation='hist_other'",  # history_changed
            ):
                self.store.db.execute(
                    f"UPDATE embedding_partitions SET {change} WHERE project='p' AND fingerprint=?",
                    (fingerprint,),
                )
                self.assertTrue(loop.has_work("p"), change)

    def test_pending_jobs_are_still_claimed(self):
        for n in range(6):
            self.capture(f"k{n}", f"Observation number {n} about the release train.")
        loop, provider = self.loop()
        self.assertEqual(loop.tick(), 4)
        self.assertEqual(loop.tick(), 2)
        self.assertEqual(sum(provider.calls), 6)
        self.assertEqual(self.ticks(loop, 2)[1], 0)


class BacklogTests(DaemonCase):
    """A backlog finishes on its own, and status and doctor tell the true share and any stall.

    The store is shaped like the one in the field report: an agent's notes, some private to
    the agent (another principal than the daemon's indexer), and here also one held record."""

    def loop(self, batch=64):
        from memoryking.embedding_loop import EmbeddingLoop

        provider = FakeBatchModel()
        self.store.embedder = provider
        loop = EmbeddingLoop(
            self.store,
            self.server.path,
            self.owner_file,
            provider,
            batch=batch,
            records_per_call=16,
        )
        loop.enable_new_projects()
        return loop

    def note(self, key, readers=None, source="agent"):
        return self.store.capture(
            self.owner,
            self.store.namespace(self.owner, "p"),
            key,
            {
                "version": 1,
                "project": "p",
                "source": source,
                "source_event": key,
                "text": f"Note {key}: the build uses setting {len(key)}.",
                "readers": readers,
                "classification": "internal",
                "observed_at_ms": 1,
            },
        )["observation"]

    def partition(self):
        status = json.loads(self.cli("status", "--json"))
        (item,) = status["semantic"]["partitions"]
        return item

    def findings(self):
        return [
            finding
            for finding in cli.doctor(
                self.base / "store", self.base / "control", self.server.path, self.owner_file
            )
            if finding[1] == "semantic index"
        ]

    def test_the_backlog_finishes_and_leaves_out_only_what_the_indexer_may_not_read(self):
        self.cli("trust", "set", "--project", "p", "--source", "scraper-*", "--level", "untrusted")
        held = self.note("held", source="scraper-web")
        for n in range(45):
            self.note(f"n{n}", readers=["codex"] if n % 3 == 0 else None)
        loop = self.loop()
        while loop.tick():
            pass
        self.assertFalse(loop.has_work("p"))  # settled: the loop leaves the store alone
        item = self.partition()
        self.assertEqual(
            (item["records"], item["records_indexed"], item["records_withheld"]), (46, 30, 16)
        )
        self.assertEqual(item["percent_indexed"], 65)
        self.assertNotIn("records_left", item)
        self.assertEqual(
            item["indexed_position"], json.loads(self.cli("status", "--json"))["position"]
        )
        line = self.cli("status")
        self.assertIn("p 30 vectors, 65% indexed (16 not readable by the indexer", line)
        self.assertNotIn("left", line.split("Semantic", 1)[1].splitlines()[0])
        ((level, _, detail),) = self.findings()
        self.assertEqual(level, "warn")
        self.assertIn("30 of 46 records indexed (65%)", detail)
        self.assertIn("16 records the indexer may not read", detail)
        self.cli("trust", "release", held, "--project", "p")
        while loop.tick():
            pass
        item = self.partition()
        self.assertEqual((item["records_indexed"], item["records_withheld"]), (31, 15))

    def test_an_index_that_cannot_progress_says_so_and_rebuild_repairs_it(self):
        for n in range(6):
            self.note(f"n{n}")
        loop = self.loop()
        # A loop that has been up for minutes, whose claims of the project fail.
        self.store._embedding_started = time.monotonic() - 400
        self.store._embedding_paused["p"] = "usage_retention_limit"
        item = self.partition()
        self.assertEqual((item["stalled"], item["error"]), ("no_progress", "usage_retention_limit"))
        line = self.cli("status")
        self.assertIn(
            "6 of 6 records left, stalled: the daemon has indexed nothing for 6 min", line
        )
        self.assertIn("usage_retention_limit; restart it", line)
        self.assertNotIn(" a second", line)  # no time is promised
        self.store._embedding_paused.clear()
        loop.tick()
        self.assertNotIn("stalled", self.partition())  # a completion is progress again
        while loop.tick():
            pass
        with self.store.lock:
            self.store.db.execute(
                "DELETE FROM embedding_vectors WHERE subject IN (SELECT subject FROM embedding_vectors LIMIT 2)"
            )
            self.store.db.commit()
        item = self.partition()
        self.assertEqual((item["records_left"], item["stalled"]), (2, "no_jobs"))
        line = self.cli("status")
        self.assertIn("no indexing job is left for them", line)
        self.assertIn("`memoryking semantic rebuild --project p`", line)
        ((level, _, detail),) = self.findings()
        self.assertEqual(level, "warn")
        self.assertIn("semantic rebuild --project p", detail)
        self.assertIn("being built again", self.cli("semantic", "rebuild", "--project", "p"))
        while loop.tick():
            pass
        item = self.partition()
        self.assertEqual((item["records_indexed"], item["percent_indexed"]), (6, 100))
        self.assertEqual(self.findings()[0][0], "ok")


class LoopTests(DaemonCase):
    def test_the_loop_indexes_in_batches_and_status_shows_progress_until_done(self):
        from memoryking.embedding_loop import EmbeddingLoop

        for n in range(10):
            self.capture(f"k{n}", f"Observation number {n} about the release train.")
        provider = FakeBatchModel()
        self.store.embedder = provider
        loop = EmbeddingLoop(
            self.store,
            self.server.path,
            self.owner_file,
            provider,
            batch=4,
            records_per_call=4,
        )
        loop.enable_new_projects()
        first = self.cli("status")
        self.assertIn("p 0 vectors, 0% indexed (10 of 10 records left)", first)
        self.assertNotIn(" a second", first)  # no speed measured yet, so no estimate
        self.assertEqual(loop.tick(), 4)
        self.assertEqual(provider.calls, [4])  # four records, one model call
        loop.tick()
        partial = self.cli("status")
        self.assertIn("records left", partial)
        self.assertIn("a second)", partial)  # speed measured by now, so a time is given
        self.assertRegex(partial, r"about [\w ]+ at [\d.]+ a second")
        while loop.tick():
            pass
        self.assertEqual(sum(provider.calls), 10)
        self.assertLessEqual(max(provider.calls), 4)
        done = self.cli("status")
        self.assertNotIn("records left", done)
        self.assertIn("p 10 vectors", done)
        self.assertEqual(loop.records_per_call, 4)

    def test_records_per_call_stays_between_one_and_sixteen(self):
        from memoryking.embedding_loop import EmbeddingLoop

        for value, expected in ((0, 1), (7, 7), (99, 16)):
            loop = EmbeddingLoop(
                self.store,
                self.server.path,
                self.owner_file,
                FakeBatchModel(),
                records_per_call=value,
            )
            self.assertEqual(loop.records_per_call, expected)

    def test_the_line_is_unchanged_when_nothing_is_left(self):
        line = cli.semantic_line(
            {
                "loaded": True,
                "model": semantic.MODEL,
                "partitions": [
                    {
                        "project": "p",
                        "current_model": True,
                        "state": "experimental",
                        "vectors": 3,
                        "percent_indexed": 100,
                    }
                ],
            }
        )
        self.assertEqual(line, f"{semantic.MODEL}: p 3 vectors")


if __name__ == "__main__":
    unittest.main()
