"""Archive-safety tests for boone_analyzer.

The analyzer must refuse hostile archives without ever writing a file, and it
must say which entry tripped which rule. Each test builds a tiny ZIP in a
temporary directory; nothing outside that directory may change.
"""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_analyzer as analyzer  # noqa: E402

from tests import ipa_fixtures as fx  # noqa: E402


def _snapshot(root: str) -> list:
    found = []
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files + dirs):
            found.append(os.path.relpath(os.path.join(base, name), root))
    return sorted(found)


class ArchiveSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.sandbox = os.path.join(self.root, "sandbox")
        os.makedirs(self.sandbox)

    def zip(self, members, name: str = "x.ipa") -> str:
        return fx.write_zip(os.path.join(self.sandbox, name), members)

    def refused_reasons(self, members) -> list:
        path = self.zip(members)
        with self.assertRaises(analyzer.UnsafeArchive) as caught:
            analyzer.inspect_archive(path)
        return [finding["reason"] for finding in caught.exception.findings]

    # -- path attacks ----------------------------------------------------

    def test_parent_directory_traversal(self) -> None:
        for name in ("../evil.txt", "Payload/../../evil.txt", "Payload/App.app/../../../evil.txt"):
            with self.subTest(name=name):
                self.assertIn("parent-directory traversal", self.refused_reasons([(name, b"x")]))

    def test_backslash_traversal_is_normalised(self) -> None:
        self.assertIn("parent-directory traversal", self.refused_reasons([("..\\..\\evil.txt", b"x")]))

    def test_absolute_paths(self) -> None:
        self.assertIn("absolute path", self.refused_reasons([("/etc/passwd", b"x")]))
        self.assertIn("absolute path", self.refused_reasons([("\\windows\\system32\\x", b"x")]))

    def test_windows_drive_letter_paths(self) -> None:
        self.assertIn("Windows drive-letter path", self.refused_reasons([("C:/Windows/evil.dll", b"x")]))

    def test_excessive_depth(self) -> None:
        deep = "/".join(["d"] * (analyzer.MAX_PATH_DEPTH + 1)) + "/file"
        reasons = self.refused_reasons([(deep, b"x")])
        self.assertTrue(any("path deeper than" in reason for reason in reasons))

    def test_overlong_names(self) -> None:
        reasons = self.refused_reasons([("a" * (analyzer.MAX_NAME_LENGTH + 1), b"x")])
        self.assertTrue(any("longer than" in reason for reason in reasons))

    def test_dot_segments_alone_are_harmless(self) -> None:
        inspection = analyzer.inspect_archive(self.zip([("Payload/./Demo.app/Info.plist", b"x")]))
        self.assertTrue(inspection.safe)

    # -- entry types -----------------------------------------------------

    def test_symlink_entries(self) -> None:
        reasons = self.refused_reasons([(fx.symlink_member("Payload/Demo.app/link"), b"/etc/passwd")])
        self.assertIn("symbolic link entry", reasons)

    def test_device_fifo_and_socket_entries(self) -> None:
        for label, mode in (("char", 0o020644), ("block", 0o060644), ("fifo", 0o010644), ("socket", 0o140644)):
            with self.subTest(kind=label):
                reasons = self.refused_reasons([(fx.special_member("Payload/Demo.app/" + label, mode), b"")])
                self.assertIn("entry is not a regular file or directory", reasons)

    def test_regular_files_and_directories_are_fine(self) -> None:
        members = [
            (fx.special_member("Payload/Demo.app/Demo", 0o100755), b"binary"),
            (fx.special_member("Payload/Demo.app/Frameworks/", 0o040755), b""),
        ]
        self.assertTrue(analyzer.inspect_archive(self.zip(members)).safe)

    # -- duplicates ------------------------------------------------------

    def test_exact_duplicate_member_is_refused(self) -> None:
        reasons = self.refused_reasons(
            [("Payload/Demo.app/Info.plist", b"first"), ("Payload/Demo.app/Info.plist", b"second")]
        )
        self.assertIn("duplicate member name", reasons)

    def test_case_insensitive_duplicate_is_refused(self) -> None:
        reasons = self.refused_reasons(
            [("Payload/Demo.app/Info.plist", b"first"), ("PAYLOAD/DEMO.APP/INFO.PLIST", b"second")]
        )
        self.assertIn("duplicate member name", reasons)

    def test_duplicate_is_reported_with_the_offending_name(self) -> None:
        path = self.zip([("a.txt", b"1"), ("a.txt", b"2")])
        with self.assertRaises(analyzer.UnsafeArchive) as caught:
            analyzer.inspect_archive(path)
        self.assertEqual(caught.exception.findings[0]["name"], "a.txt")

    # -- size and count limits ------------------------------------------

    def test_too_many_entries(self) -> None:
        path = self.zip([("f%d" % index, b"x") for index in range(6)])
        with mock.patch.object(analyzer, "MAX_ENTRIES", 5):
            with self.assertRaises(analyzer.UnsafeArchive) as caught:
                analyzer.inspect_archive(path)
        self.assertEqual(caught.exception.findings[0]["reason"], "too many entries")

    def test_total_uncompressed_size_limit(self) -> None:
        path = self.zip([("big.bin", b"a" * 4000)])
        with mock.patch.object(analyzer, "MAX_TOTAL_UNCOMPRESSED", 1000):
            with self.assertRaises(analyzer.UnsafeArchive) as caught:
                analyzer.inspect_archive(path)
        self.assertTrue(any("exceeds limit" in f["reason"] for f in caught.exception.findings))

    def test_compression_bomb_is_flagged_but_never_extracted(self) -> None:
        bomb = b"\x00" * (4 * 1024 * 1024)
        path = fx.build_ipa(os.path.join(self.sandbox, "bomb.ipa"), extra={"Payload/Demo.app/padding.dat": bomb})
        inspection = analyzer.inspect_archive(path)
        self.assertTrue(inspection.safe)
        flagged = [item["name"] for item in inspection.suspicious_entries]
        self.assertEqual(flagged, ["Payload/Demo.app/padding.dat"])
        self.assertGreater(inspection.suspicious_entries[0]["ratio"], analyzer.MAX_COMPRESSION_RATIO)
        report = analyzer.analyze_ipa(path)
        self.assertTrue(any("padding.dat" in warning and "never extracted" in warning for warning in report["warnings"]))
        self.assertEqual(_snapshot(self.sandbox), ["bomb.ipa"])

    def test_small_highly_compressible_members_are_not_flagged(self) -> None:
        path = self.zip([("small.bin", b"\x00" * 10_000)])
        self.assertEqual(analyzer.inspect_archive(path).suspicious_entries, [])

    def test_member_read_limit_is_enforced(self) -> None:
        path = fx.build_ipa(os.path.join(self.sandbox, "big-plist.ipa"), info=b"x" * 5000)
        with mock.patch.object(analyzer, "MAX_MEMBER_READ", 1000):
            report = analyzer.analyze_ipa(path)
        self.assertTrue(any("read limit" in error for error in report["errors"]))
        self.assertEqual(report["app"], {})

    # -- malformed archives ---------------------------------------------

    def test_not_a_zip(self) -> None:
        path = os.path.join(self.sandbox, "random.ipa")
        with open(path, "wb") as handle:
            handle.write(os.urandom(512))
        with self.assertRaises(analyzer.ArchiveError) as caught:
            analyzer.inspect_archive(path)
        self.assertNotIsInstance(caught.exception, analyzer.UnsafeArchive)

    def test_empty_file(self) -> None:
        path = os.path.join(self.sandbox, "empty.ipa")
        open(path, "wb").close()
        with self.assertRaises(analyzer.ArchiveError):
            analyzer.inspect_archive(path)

    def test_missing_file(self) -> None:
        with self.assertRaises(analyzer.ArchiveError):
            analyzer.inspect_archive(os.path.join(self.sandbox, "nope.ipa"))

    def test_truncated_zip(self) -> None:
        good = fx.build_ipa(os.path.join(self.sandbox, "good.ipa"))
        with open(good, "rb") as handle:
            data = handle.read()
        path = os.path.join(self.sandbox, "cut.ipa")
        with open(path, "wb") as handle:
            handle.write(data[: len(data) // 2])
        with self.assertRaises(analyzer.ArchiveError):
            analyzer.inspect_archive(path)
        with self.assertRaises(analyzer.ArchiveError):
            analyzer.analyze_ipa(path)

    def test_crc_corruption_is_detected(self) -> None:
        path = fx.write_zip(
            os.path.join(self.sandbox, "crc.ipa"),
            [("Payload/Demo.app/Info.plist", b"A" * 200)],
            compression=zipfile.ZIP_STORED,
        )
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        index = data.index(b"A" * 200)
        data[index + 100] ^= 0xFF
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(analyzer.ArchiveError) as caught:
            analyzer.inspect_archive(path)
        self.assertIn("corrupt member", str(caught.exception))

    def test_lying_directory_sizes_do_not_bypass_read_limits(self) -> None:
        # Claim a tiny size in the central directory while the data is large.
        path = fx.write_zip(
            os.path.join(self.sandbox, "lie.ipa"),
            [("Payload/Demo.app/Info.plist", b"B" * 4000)],
            compression=zipfile.ZIP_STORED,
        )
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        central = data.rfind(b"PK\x01\x02")
        struct.pack_into("<I", data, central + 24, 10)  # uncompressed size field
        with open(path, "wb") as handle:
            handle.write(data)
        try:
            analyzer.analyze_ipa(path)
        except analyzer.ArchiveError:
            pass  # refusing is acceptable; crashing or reading unbounded is not

    # -- the analyzer never writes ---------------------------------------

    def test_hostile_archive_writes_nothing_anywhere(self) -> None:
        victim = os.path.join(self.root, "victim")
        os.makedirs(victim)
        path = self.zip(
            [
                ("../victim/pwned.txt", b"owned"),
                ("/tmp/boone-absolute-escape.txt", b"owned"),
                (fx.symlink_member("Payload/Demo.app/link"), b"../../victim"),
                ("Payload/Demo.app/Info.plist", fx.info_plist()),
            ]
        )
        before_root, before_cwd = _snapshot(self.root), sorted(os.listdir(os.getcwd()))
        report = analyzer.analyze_ipa(path)
        with self.assertRaises(analyzer.UnsafeArchive):
            analyzer.inspect_archive(path)
        self.assertEqual(_snapshot(self.root), before_root)
        self.assertEqual(sorted(os.listdir(os.getcwd())), before_cwd)
        self.assertFalse(os.path.exists(os.path.join(victim, "pwned.txt")))
        self.assertFalse(os.path.exists("/tmp/boone-absolute-escape.txt"))
        self.assertFalse(report["archive"]["safe"])

    def test_refused_archive_is_not_analysed(self) -> None:
        path = self.zip([("../evil", b"x"), ("Payload/Demo.app/Info.plist", fx.info_plist())])
        report = analyzer.analyze_ipa(path)
        self.assertFalse(report["archive"]["safe"])
        self.assertEqual(report["app"], {})
        self.assertEqual(report["binaries"], [])
        self.assertTrue(any("refused" in error for error in report["errors"]))
        names = [f["name"] for f in report["archive"]["unsafe_entries"]]
        self.assertIn("../evil", names)

    def test_a_clean_ipa_is_safe(self) -> None:
        path = fx.build_ipa(os.path.join(self.sandbox, "clean.ipa"), profile=fx.provisioning_profile())
        inspection = analyzer.inspect_archive(path)
        self.assertTrue(inspection.safe)
        self.assertEqual(inspection.duplicate_entries, [])
        self.assertEqual(inspection.unsafe_entries, [])


if __name__ == "__main__":
    unittest.main()
