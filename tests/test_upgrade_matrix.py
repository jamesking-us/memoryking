"""The parts of tools/upgrade_matrix.py that need no old installation. The matrix itself (every
release's installation, run by the current code) is a step of its own in tools/check.py."""

import argparse
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("upgrade_matrix", ROOT / "tools/upgrade_matrix.py")
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)

LOCK = "attrs==26.1.0 \\\n    --hash=sha256:00\ncolorama==0.4.6 ; os_name == \"nt\" \\\n"  # fmt: skip


class ReleaseTests(unittest.TestCase):
    def test_every_release_in_the_changelog_is_in_the_matrix_oldest_first(self):
        found = matrix.releases()
        self.assertEqual(["v0.1.0a1", "v0.1.0a2", "v0.1.0a3", "v0.1.0", "v0.2.0"], found[:5])
        self.assertIn("v0.9.0", found)
        self.assertEqual(len(found), len(set(found)))

    def test_a_release_without_its_tag_is_named_except_the_one_being_made(self):
        with patch.object(matrix, "git", return_value="v0.1.0a1\n"):
            self.assertEqual(["v0.1.0a2"], matrix.untagged(["v0.1.0a1", "v0.1.0a2"]))
            current = "v" + importlib.import_module("memoryking").__version__
            self.assertEqual([], matrix.untagged(["v0.1.0a1", current]))

    @unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the matrix needs the store")
    def test_a_release_that_cannot_be_built_fails_and_is_not_skipped(self):
        options = argparse.Namespace(environments=Path("/nowhere"), offline=True, own=False, until=None)  # fmt: skip
        with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
            found = matrix.run_release("v0.0.0-none", Path(scratch), options)
        self.assertEqual("FAIL", found["build"]["result"])


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock = self.root / "requirements-core.lock"
        self.lock.write_bytes(LOCK.encode())  # its hash names the environment

    def test_this_environment_runs_a_release_whose_pins_it_has(self):
        self.assertEqual({"attrs": "26.1.0"}, matrix.pins(self.lock))
        with patch.object(matrix.importlib.metadata, "version", return_value="26.1.0"):
            self.assertEqual(sys.executable, matrix.environment_of(self.lock, self.root, True))

    def test_another_release_needs_its_own_built_once_and_offline_says_so(self):
        with patch.object(matrix.importlib.metadata, "version", return_value="1"):
            with self.assertRaisesRegex(matrix.StepError, "without --offline"):
                matrix.environment_of(self.lock, self.root, True)
            kept = self.root / matrix.hashlib.sha256(LOCK.encode()).hexdigest()[:16]
            kept.mkdir()
            (kept / "complete").touch()
            self.assertEqual(
                str(kept / "bin" / "python"), matrix.environment_of(self.lock, self.root, True)
            )


class ReportTests(unittest.TestCase):
    def test_the_table_says_what_a_limit_and_a_failure_were_and_where(self):
        limit = {"result": "limit", "detail": "do this"}
        text = matrix.table(
            {
                "v1": {"build": {"result": "pass", "detail": ""}, "after restore": limit},
                "v2": {"build": {"result": "FAIL", "detail": "why"}, "after restore": limit},
            }
        )
        self.assertIn("| v2 | FAIL | not run |", text)
        self.assertIn("- v1, v2: limit after restore: do this", text)
        self.assertIn("- v2: FAIL build: why", text)


if __name__ == "__main__":
    unittest.main()
