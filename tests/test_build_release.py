"""The release build's archives do not depend on the builder's umask."""

import hashlib
import importlib.util
import io
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "build_release", Path(__file__).resolve().parents[1] / "tools/build_release.py"
)
build_release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_release)

# (name, permission bits under umask 0002, under umask 022, contents)
ENTRIES = (
    ("pkg/__init__.py", 0o664, 0o644, b"VALUE = 1\n" * 50),
    ("pkg/tool.sh", 0o775, 0o755, b"#!/bin/sh\necho hi\n"),
    # The wheel builder writes RECORD as 0664 under any umask, and it stays so.
    ("pkg-1.0.dist-info/RECORD", 0o664, 0o664, b"pkg/__init__.py,,\n"),
)


def wheel(path: Path, umask_022: bool) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, loose, strict, payload in ENTRIES:
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 8, 6, 39, 44))
            info.compress_type = zipfile.ZIP_DEFLATED
            # Made on Unix, as a wheel built in WSL2 or on Linux is; ZipInfo's default is the
            # running system's, which on Windows marks the entries as not Unix-made, and those
            # the release build leaves alone.
            info.create_system = 3
            info.external_attr = (0o100000 | (strict if umask_022 else loose)) << 16
            archive.writestr(info, payload)
    return path


def sdist(path: Path, umask_022: bool) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        directory = tarfile.TarInfo("pkg-1.0")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755 if umask_022 else 0o775
        directory.mtime = time.time()
        archive.addfile(directory)
        for name, loose, strict, payload in ENTRIES:
            member = tarfile.TarInfo(f"pkg-1.0/{name}")
            member.size = len(payload)
            member.mode = strict if umask_022 else loose
            member.mtime = time.time()
            archive.addfile(member, io.BytesIO(payload))
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BuildReleaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_wheel_from_either_umask_is_identical_and_022_is_untouched(self):
        loose = wheel(self.root / "loose.whl", umask_022=False)
        strict = wheel(self.root / "strict.whl", umask_022=True)
        before = sha(strict)
        self.assertNotEqual(sha(loose), before)
        build_release.normalise_wheel(loose)
        build_release.normalise_wheel(strict)
        self.assertEqual(sha(strict), before, "a umask 022 wheel must not change")
        self.assertEqual(sha(loose), before)
        with zipfile.ZipFile(loose) as archive:
            self.assertIsNone(archive.testzip())
            for (name, _, strict_mode, payload), info in zip(
                ENTRIES, archive.infolist(), strict=True
            ):
                self.assertEqual(info.filename, name)
                self.assertEqual(info.external_attr >> 16, 0o100000 | strict_mode)
                self.assertEqual(archive.read(name), payload)

    def test_wheel_entries_not_made_on_unix_are_left_alone(self):
        path = self.root / "dos.whl"
        with zipfile.ZipFile(path, "w") as archive:
            info = zipfile.ZipInfo("pkg/a.py")
            info.create_system = 0
            info.external_attr = 0x20
            archive.writestr(info, b"x")
        before = sha(path)
        build_release.normalise_wheel(path)
        self.assertEqual(sha(path), before)

    def test_wheel_that_is_not_a_zip_is_refused(self):
        path = self.root / "broken.whl"
        path.write_bytes(b"not a zip")
        with self.assertRaises(SystemExit):
            build_release.normalise_wheel(path)

    def test_sdist_from_either_umask_is_identical(self):
        loose = sdist(self.root / "loose.tar.gz", umask_022=False)
        strict = sdist(self.root / "strict.tar.gz", umask_022=True)
        build_release.normalise_sdist(loose, 1796711985)
        build_release.normalise_sdist(strict, 1796711985)
        self.assertEqual(sha(loose), sha(strict))
        with tarfile.open(loose) as archive:
            modes = {member.name: member.mode for member in archive.getmembers()}
        self.assertEqual(modes["pkg-1.0"], 0o755)
        self.assertEqual(modes["pkg-1.0/pkg/tool.sh"], 0o755)
        self.assertEqual(modes["pkg-1.0/pkg/__init__.py"], 0o644)

    def test_normal_mode(self):
        self.assertEqual(build_release.normal_mode(0o664), 0o644)
        self.assertEqual(build_release.normal_mode(0o600), 0o644)
        self.assertEqual(build_release.normal_mode(0o775), 0o755)
        self.assertEqual(build_release.normal_mode(0o700), 0o755)
        self.assertEqual(build_release.normal_mode(0o700, directory=True), 0o755)


if __name__ == "__main__":
    unittest.main()
