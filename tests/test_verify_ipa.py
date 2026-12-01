"""Regression tests for the unsigned IPA verifier and Package gate."""

import hashlib
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import ipa_fixtures as fx

ROOT = Path(__file__).resolve().parents[1]
APP = fx.DEFAULT_APP_DIR


class VerifyIPATests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.ipa = Path(work.name) / "Demo-unsigned.ipa"

    def run_verifier(self):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/verify-ipa.py"), str(self.ipa)],
            capture_output=True, text=True, check=False,
        )

    def test_valid_bundle_reports_byte_count_and_digest(self):
        fx.write_zip(str(self.ipa), [
            (APP + "Info.plist", fx.info_plist()),
            (fx.special_member(APP + "Demo", stat.S_IFREG | 0o755), fx.macho()),
        ])
        result = self.run_verifier()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"bytes: {self.ipa.stat().st_size}", result.stdout)
        self.assertIn(hashlib.sha256(self.ipa.read_bytes()).hexdigest(), result.stdout)

    def test_rejects_directory_only_and_incomplete_app(self):
        for entry, content in ((APP, b""), (APP + "Info.plist", fx.info_plist())):
            with self.subTest(entry=entry):
                fx.write_zip(str(self.ipa), [(entry, content)])
                result = self.run_verifier()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("IPA verification failed:", result.stderr)

    def test_package_provenance_rejects_missing_executable_before_xcode(self):
        fx.write_zip(str(self.ipa), [(APP + "Info.plist", fx.info_plist())])
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/write-provenance.sh"), "--app", "boone", "--ipa", str(self.ipa)],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("app executable is missing or empty", result.stderr)
