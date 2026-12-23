"""Real eligibility, fusion and release gates; synthetic vectors are fixture geometry."""

import unittest
from unittest.mock import patch

import test_embedding_jobs as jobs
import test_knowledge as knowledge
import test_retrieval as retrieval

from memoryking.adapters import retrieval as retrieval_module
from memoryking.contracts.canonical import canonical_hash


class DenseCases:
    run_e = jobs.EmbeddingJobCases.run_e
    configure = jobs.EmbeddingJobCases.configure
    claim_e = jobs.EmbeddingJobCases.claim_e
    complete_e = jobs.EmbeddingJobCases.complete_e
    fails = retrieval.RetrievalTests.fails
    brief_args = retrieval.RetrievalTests.brief_args
    receipt = retrieval.RetrievalTests.receipt
    body = retrieval.RetrievalTests.body
    propose = retrieval.RetrievalTests.propose
    review = retrieval.RetrievalTests.review
    constraint = retrieval.RetrievalTests.constraint

    def dense_args(self, config, **extra):
        return self.brief_args(
            query="latency",
            dense={
                "fingerprint": config["fingerprint"],
                "query_hash": canonical_hash("latency"),
                "vector": [1000000] + [0] * 383,
            },
            **extra,
        )

    def drain(self, config):
        for _ in range(32):
            job = self.claim_e(config)
            if job["job"] is None:
                return
            self.complete_e(job)
        self.fail("fixture did not drain")

    def test_incomplete_then_ready_without_stale_cached_absence(self):
        config = self.configure()
        required = {"required_channels": ["lexical", "dense"]}
        self.fails(
            "index_not_ready",
            lambda: self.run_r(args=self.dense_args(config, consistency=required)),
        )
        pending = self.run_r(args=self.dense_args(config))
        self.assertEqual(pending["coverage"]["dense"], "indexing")
        self.assertEqual(pending["guidance"], [])
        self.assertEqual(pending["status"], "partial")
        self.drain(config)
        result = self.run_r(args=self.dense_args(config, consistency=required))
        self.assertEqual(result["coverage"]["dense"], "ready")
        self.assertEqual(result["guidance"][0]["reference"], self.obs["observation"])
        self.assertEqual(result["guidance"][0]["selection_reason"], "semantic_similarity")
        self.assertEqual(result["guidance"][0]["authority"], "observed_episode")
        diag = self.receipt(result)["diagnostics"]
        self.assertEqual(diag["model_fingerprints"], [config["fingerprint"]])
        self.assertEqual(diag["trace"][-2]["metric"], retrieval_module.DEFAULT_FUSION["name"])
        replay = self.run_r("replay", {"project": "p", "receipt": result["receipt"]})
        self.assertEqual(result, replay)

    def test_dense_never_competes_with_mandatory_or_bypasses_budget(self):
        self.constraint()
        config = self.configure()
        self.drain(config)
        result = self.run_r(args=self.dense_args(config, top_k=0))
        self.assertEqual(len(result["constraints"]), 1)
        self.assertEqual(result["guidance"], [])
        result = self.run_r(args=self.dense_args(config, max_output_tokens=100))
        self.assertEqual(result["status"], "budget_insufficient")
        attested = self.run_r(args=self.dense_args(config, freshness="attested"))
        self.assertEqual(attested["coverage"]["dense"], "unsupported_freshness")

    def test_filter_precedes_scan_limit_and_purge_invalidates_replay(self):
        reader = self.store.grant(self.owner, "reader", "p", ["read"])
        for i in range(3):
            self.store.capture(
                self.owner,
                self.ns,
                f"hidden{i}",
                {
                    "version": 1,
                    "project": "p",
                    "source": "fixture",
                    "source_event": f"hidden{i}",
                    "text": "secret latency",
                    "readers": ["owner"],
                    "classification": "internal",
                    "observed_at_ms": 1,
                },
            )
        config = self.configure()
        self.drain(config)
        with (
            patch("memoryking.adapters.dense_search.SCAN_VECTORS", 1),
            patch("memoryking.adapters.dense_search.SCAN_VECTORS_PYTHON", 1),
        ):
            result = self.run_r(args=self.dense_args(config), credential=reader)
            self.assertEqual(result["coverage"]["dense"], "ready")
            self.assertEqual(
                [i["reference"] for i in result["guidance"]], [self.obs["observation"]]
            )
            owner = self.run_r(args=self.dense_args(config))
            # Past the bound the newest vectors are scanned and the trace says so; the
            # channel still answers.
            self.assertEqual(owner["coverage"]["dense"], "ready")
            stage = next(
                s for s in self.receipt(owner)["diagnostics"]["trace"] if s["stage"] == "dense"
            )
            self.assertTrue(stage["scan_truncated"])
            self.assertEqual(stage["scan_limit"], 1)
        self.store.purge(self.owner, self.obs["observation"])
        self.fails(
            "replay_purged",
            lambda: self.run_r("replay", {"project": "p", "receipt": result["receipt"]}, reader),
        )
        after = self.run_r(args=self.dense_args(config), credential=reader)
        self.assertEqual(after["guidance"], [])

    def test_daemon_model_fills_dense_queries_only_for_enabled_projects(self):
        from memoryking.contracts.canonical import canonical_hash

        class FakeEmbedder:
            def __init__(self, fingerprint):
                self.fingerprint, self.dimensions, self.calls = fingerprint, 384, []

            def embed(self, texts):
                self.calls.extend(texts)
                vectors = [[1000000] + [0] * 383 for _ in texts]
                return type("Batch", (), {"vectors": vectors})()

        before = self.run_r()
        self.assertEqual(before["coverage"]["dense"], "unavailable")

        def reason(result):
            stages = self.receipt(result)["diagnostics"]["trace"]
            return next(s["reason"] for s in stages if s["stage"] == "dense")

        self.assertEqual(reason(before), "no_model_loaded")
        self.store.embedder = FakeEmbedder("1" * 64)
        self.assertEqual(reason(self.run_r()), "project_not_enabled")
        self.store.embedder = None
        config = self.configure()
        job = self.claim_e(config)
        self.complete_e(job)
        self.store.embedder = FakeEmbedder(config["fingerprint"])
        result = self.run_r()
        self.assertEqual(result["coverage"]["dense"], "ready")
        self.assertEqual(self.store.embedder.calls, [self.brief_args()["query"]])
        diag = self.receipt(result)["diagnostics"]
        self.assertEqual(diag["model_fingerprints"], [config["fingerprint"]])
        # An explicit dense request is never overridden by the daemon's model.
        explicit = self.dense_args(config)
        explicit["dense"]["query_hash"] = canonical_hash(explicit["query"])
        self.run_r(args=explicit)
        self.assertEqual(len(self.store.embedder.calls), 1)
        # A different model fingerprint means no matching partition: lexical only.
        self.store.embedder = FakeEmbedder("0" * 64)
        self.assertEqual(self.run_r()["coverage"]["dense"], "unavailable")

    def test_fingerprint_query_dimension_and_zero_vector_validation(self):
        config = self.configure()
        self.drain(config)
        args = self.dense_args(config)
        args["dense"]["query_hash"] = "0" * 64
        self.fails("embedding_query_mismatch", lambda: self.run_r(args=args))
        for vector in ([1], [0] * 384):
            args = self.dense_args(config)
            args["dense"]["vector"] = vector
            self.fails("embedding_vector_invalid", lambda args=args: self.run_r(args=args))
        args = self.dense_args(config)
        args["dense"]["fingerprint"] = "0" * 64
        result = self.run_r(args=args)
        self.assertEqual(result["coverage"]["dense"], "unavailable")
        self.assertEqual(result["status"], "partial")

    def test_native_engine_availability_is_explicit_and_lexical_still_works(self):
        config = self.configure()
        self.drain(config)
        args = self.dense_args(config)
        args["dense"]["engine"] = "pgvector_exact"
        result = self.run_r(args=args)
        self.assertEqual(
            result["coverage"]["dense"],
            "ready" if type(self).__name__ == "PgvectorTests" else "engine_unavailable",
        )
        lexical = self.run_r()
        self.assertEqual(lexical["guidance"][0]["reference"], self.obs["observation"])

    def test_vectors_stored_as_json_by_an_earlier_release_answer_and_then_convert(self):
        import json

        config = self.configure()
        with self.store.transaction():
            tenant = self.store.db.execute("SELECT tenant FROM tenants").fetchone()[0]
            row = self.store.db.execute(
                "SELECT * FROM observations WHERE tenant=? AND id=?",
                (tenant, self.obs["observation"]),
            ).fetchone()
            self.store.db.execute(
                "INSERT INTO embedding_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant,
                    "p",
                    config["fingerprint"],
                    config["generation"],
                    row["id"],
                    self.store.incarnation,
                    row["revision"],
                    row["blob"],
                    "0" * 64,
                    json.dumps([1000000] + [0] * 383),
                    0,
                    10,
                    None,
                    0,
                    row["position"],
                ),
            )
            position = self.store.db.execute(
                "SELECT position FROM tenants WHERE tenant=?", (tenant,)
            ).fetchone()[0]
            self.store.db.execute(
                "UPDATE embedding_partitions SET scheduled=?,frontier=? WHERE tenant=?",
                (position, position, tenant),
            )

        def counts():
            with self.store.transaction():
                return tuple(
                    self.store.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("embedding_items", "embedding_vectors")
                )

        # A store that has not converted yet still answers from the old rows.
        self.assertEqual(counts(), (1, 0))
        result = self.run_r(args=self.dense_args(config))
        self.assertEqual(result["coverage"]["dense"], "ready")
        self.assertEqual(result["guidance"][0]["reference"], self.obs["observation"])
        # The indexing loop's next request converts them, and the answer does not change.
        self.claim_e(config)
        self.assertEqual(counts(), (0, 1))
        again = self.run_r(args=self.dense_args(config))
        self.assertEqual(again["guidance"][0]["reference"], self.obs["observation"])
        self.assertEqual(
            again["guidance"][0]["dense_score_ppm"], result["guidance"][0]["dense_score_ppm"]
        )

    def test_accepted_claims_are_embedded_and_found_by_meaning(self):
        # A reviewed claim that shares no word with the question, embedded after the
        # observations; the question's vector sits where the claim's vector does.
        claim = self.propose(self.body("Deploys freeze every Friday afternoon"), key="freeze")
        self.review(claim)
        config = self.configure()
        jobs = []
        for _ in range(8):
            job = self.claim_e(config)
            if job["job"] is None:
                break
            jobs.append(job)
            at_claim = job.get("kind") == "claim"
            self.complete_e(job, vector=([0, 1000000] if at_claim else [1000000, 0]) + [0] * 382)
        # Observations first, then the claim.
        self.assertEqual([j.get("kind") for j in jobs], [None, "claim"])
        self.assertEqual(jobs[1]["input"], "Deploys freeze every Friday afternoon")
        args = self.dense_args(config)
        args["dense"]["vector"] = [0, 1000000] + [0] * 382
        result = self.run_r(args=args)
        found = [g for g in result["guidance"] if g["reference"] == claim["revision"]]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["selection_reason"], "semantic_similarity")
        self.assertEqual(found[0]["dense_score_ppm"], 1000000)
        # A claim whose evidence is purged loses its vector with its text.
        self.store.purge(self.owner, self.obs["observation"])
        with self.store.transaction():
            left = self.store.db.execute(
                "SELECT count(*) FROM embedding_vectors WHERE kind='claim'"
            ).fetchone()[0]
        self.assertEqual(left, 0)

    def test_the_fusion_in_force_is_named_in_the_receipt_and_is_deterministic(self):
        config = self.configure()
        self.drain(config)

        def stage(result):
            trace = self.receipt(result)["diagnostics"]["trace"]
            return next(s for s in trace if s.get("metric") not in (None, "bm25_word_forms_v1"))

        default = self.run_r(args=self.dense_args(config))
        self.assertEqual(
            stage(default)["fusion"]["method"], retrieval_module.DEFAULT_FUSION["method"]
        )
        convex = {"name": "convex_test_v1", "method": "convex", "lexical": 1, "dense": 1}
        self.store.fusion = convex
        try:
            first = self.run_r(args=self.dense_args(config))
            again = self.run_r(args=self.dense_args(config))
        finally:
            self.store.fusion = None
        self.assertEqual(stage(first)["metric"], "convex_test_v1")
        self.assertEqual(stage(first)["fusion"], {"method": "convex", "lexical": 1, "dense": 1})
        self.assertEqual(first["guidance"], again["guidance"])
        self.assertEqual(first["guidance"][0]["reference"], self.obs["observation"])

    def long_records(self):
        """Four records whose similarity to the query is 1.0 (long), 0.9 (long), 0.8 (short)
        and 0.6 (short), none sharing a word with it, embedded with those vectors."""

        def capture(name, text):
            return self.store.capture(
                self.owner,
                self.ns,
                name,
                {
                    "version": 1,
                    "project": "p",
                    "source": "fixture",
                    "source_event": name,
                    "text": text,
                    "readers": None,
                    "classification": "internal",
                    "observed_at_ms": 1,
                },
            )["observation"]

        ids = {
            "best": capture("best", "Quarterly review notes. " * 40),
            "long": capture("long", "Background reading notes. " * 40),
            "short": capture("short", "A short statement about the review."),
            "far": capture("far", "Something else entirely."),
        }
        vectors = {
            ids["best"]: [1000000],
            ids["long"]: [900000, 435890],
            ids["short"]: [800000, 600000],
            ids["far"]: [600000, 800000],
            self.obs["observation"]: [0, 0, 1000000],
        }
        config = self.configure()
        for _ in range(16):
            job = self.claim_e(config)
            if job["job"] is None:
                break
            self.complete_e(job, vector=(vectors[job["observation"]] + [0] * 384)[:384])
        return config, {v: k for k, v in ids.items()}

    def test_under_the_relevance_floor_only_a_record_close_in_meaning_passes(self):
        """A question about something no record names in its words: a semantic neighbour
        passes the relevance floor only when it is at least FLOOR_SIMILARITY_PPM similar to
        the question, so a nearest neighbour does not stand in for an answer."""
        question = "Did we decide on a Kubernetes autoscaling policy for the workers?"

        def capture(name, text):
            return self.store.capture(
                self.owner,
                self.ns,
                name,
                {
                    "version": 1,
                    "project": "p",
                    "source": "fixture",
                    "source_event": name,
                    "text": text,
                    "readers": None,
                    "classification": "internal",
                    "observed_at_ms": 1,
                },
            )["observation"]

        general = [
            capture(f"g{n}", f"We decided the policy for the workers, item {n}.") for n in range(6)
        ]
        close = capture("close", "The job runners grow and shrink with the queue depth.")
        vectors = {close: [800000, 600000], general[0]: [700000, 714143]}
        config = self.configure()
        for _ in range(16):
            job = self.claim_e(config)
            if job["job"] is None:
                break
            vector = vectors.get(job["observation"], [0, 0, 1000000])
            self.complete_e(job, vector=(vector + [0] * 384)[:384])

        def ask():
            return self.run_r(
                args=self.brief_args(
                    query=question,
                    dense={
                        "fingerprint": config["fingerprint"],
                        "query_hash": canonical_hash(question),
                        "vector": [1000000] + [0] * 383,
                    },
                )
            )

        # In this small project the question's other words are general only with a lower
        # minimum of records.
        with patch.object(retrieval_module, "GENERAL_MIN_RECORDS", 2):
            found = ask()
            self.assertEqual([g["reference"] for g in found["guidance"]], [close])
            self.assertEqual(found["guidance"][0]["selection_reason"], "semantic_similarity")
            stage = next(
                s for s in self.receipt(found)["diagnostics"]["trace"] if s["stage"] == "lexical"
            )
            self.assertEqual(stage["relevance_floor"], "unmatched_with_general_words_v1")
            self.assertEqual(stage["floor_similarity_ppm"], retrieval_module.FLOOR_SIMILARITY_PPM)
            self.assertEqual(stage["passed_relevance_floor"], 1)
            # nothing close enough: no relevant memory, though semantic neighbours exist
            with patch.object(retrieval_module, "FLOOR_SIMILARITY_PPM", 850_000):
                none = ask()
            self.assertEqual(none["status"], "no_relevant_memory")
            self.assertEqual(none["guidance"], [])
        # without the floor every semantic neighbour may be ranked, as before (the kept selection
        # holds the verdict made with the lower minimum)
        self.store.retrieval_cache.clear()
        ranked = [g["reference"] for g in ask()["guidance"]]
        self.assertIn(close, ranked)
        self.assertIn(general[1], ranked)

    def ranked_names(self, config, names, **extra):
        """What a text briefing selected, best first (the receipt lists it in rank order)."""
        result = self.run_r(args=self.dense_args(config, format="text", **extra))
        chosen = self.receipt(result)["diagnostics"]["selected"]
        return [names.get(item["reference"], "other") for item in chosen]

    def test_a_short_statement_scoring_over_half_of_a_long_record_is_ranked_first(self):
        config, names = self.long_records()
        # the best match is long and keeps its place; the second long record, which scored
        # better than the short statement but not twice as well, now follows it; nothing is dropped
        self.assertEqual(self.ranked_names(config, names)[:3], ["best", "short", "long"])
        self.assertEqual(len(self.ranked_names(config, names)), 4)
        with patch.object(retrieval_module, "LONG_RECORD_SHARE_PPM", 1_000_000):
            self.assertEqual(self.ranked_names(config, names)[:3], ["best", "long", "short"])
        # where most candidates are long (whole sessions as records) nothing is changed
        with patch.object(retrieval_module, "LONG_RECORD_SHORT_PPM", 900_000):
            self.assertEqual(self.ranked_names(config, names)[:3], ["best", "long", "short"])
        # a briefing that names a count is ranked as before
        self.assertEqual(self.ranked_names(config, names, top_k=3), ["best", "long", "short"])

    def test_the_long_record_rule_is_named_in_the_receipt_and_a_named_count_leaves_it_off(self):
        config = self.configure()
        self.drain(config)

        def stage(result):
            trace = self.receipt(result)["diagnostics"]["trace"]
            return next(
                s for s in trace if s.get("metric") == retrieval_module.DEFAULT_FUSION["name"]
            )

        text = stage(self.run_r(args=self.dense_args(config, format="text")))
        self.assertEqual(
            text["long_record_prior"],
            {
                "over_bytes": retrieval_module.LONG_RECORD_BYTES,
                "share_ppm": retrieval_module.LONG_RECORD_SHARE_PPM,
                "kept": retrieval_module.LONG_RECORD_KEEP,
                "needs_short_ppm": retrieval_module.LONG_RECORD_SHORT_PPM,
                "short_ppm": 1_000_000,
                "lowered": 0,
            },
        )
        self.assertNotIn(
            "long_record_prior",
            stage(self.run_r(args=self.dense_args(config, format="text", top_k=3))),
        )
        self.assertNotIn("long_record_prior", stage(self.run_r(args=self.dense_args(config))))

    def test_a_long_capture_is_embedded_passage_by_passage_and_found_by_a_late_one(self):
        with patch("memoryking.adapters.embedding_store.EMBED_PASSAGES", True):
            self.passage_by_passage()

    def test_by_default_an_observation_is_embedded_once_from_its_opening(self):
        text = "\n\n".join(f"Paragraph {n} says " + ("word " * 140) for n in range(3))
        long = self.store.capture(
            self.owner,
            self.ns,
            "long",
            {
                "version": 1,
                "project": "p",
                "source": "fixture",
                "source_event": "long",
                "text": text,
                "readers": None,
                "classification": "internal",
                "observed_at_ms": 1,
            },
        )
        config = self.configure()
        self.drain(config)
        with self.store.transaction():
            parts = self.store.db.execute(
                "SELECT count(*) FROM embedding_vectors WHERE subject=?", (long["observation"],)
            ).fetchone()[0]
        self.assertEqual(parts, 1)

    def passage_by_passage(self):
        paragraphs = [f"Paragraph {n} says " + ("word " * 140) for n in range(3)]
        long = self.store.capture(
            self.owner,
            self.ns,
            "long",
            {
                "version": 1,
                "project": "p",
                "source": "fixture",
                "source_event": "long",
                "text": "\n\n".join(paragraphs),
                "readers": None,
                "classification": "internal",
                "observed_at_ms": 1,
            },
        )
        config = self.configure()
        seen = []
        for _ in range(16):
            job = self.claim_e(config)
            if job["job"] is None:
                break
            seen.append((job.get("kind"), job["observation"], job["start_byte"], job["end_byte"]))
            late = job["observation"] == long["observation"] and job["start_byte"] > 0
            self.complete_e(job, vector=([0, 1000000] if late else [1000000, 0]) + [0] * 382)
        mine = [item for item in seen if item[1] == long["observation"]]
        self.assertGreaterEqual(len(mine), 2)
        self.assertEqual([m[0] for m in mine][:1], [None])
        self.assertTrue(all(m[0] == "passage" for m in mine[1:]))
        # Passages are contiguous views of the one observation.
        self.assertEqual(mine[0][3], mine[1][2])
        with self.store.transaction():
            rows = self.store.db.execute(
                "SELECT part,truncated FROM embedding_vectors WHERE subject=? ORDER BY part",
                (long["observation"],),
            ).fetchall()
        self.assertEqual([r[0] for r in rows], list(range(len(mine))))
        self.assertEqual([r[1] for r in rows][-1], 0)  # nothing follows the last one
        args = self.dense_args(config)
        args["dense"]["vector"] = [0, 1000000] + [0] * 382
        found = self.run_r(args=args)
        hit = [g for g in found["guidance"] if g["reference"] == long["observation"]]
        self.assertEqual(hit[0]["dense_score_ppm"], 1000000)


class DenseRetrievalTests(DenseCases, unittest.TestCase):
    setUp = knowledge.KnowledgeTests.setUp
    tearDown = knowledge.KnowledgeTests.tearDown
    run_k = knowledge.KnowledgeTests.run_k
    run_r = retrieval.RetrievalTests.run_r
