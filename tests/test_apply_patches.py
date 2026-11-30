"""Tests for apply-patches.sh --list/--json, the ledger provenance consumes (F8)."""
import hashlib
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "apply-patches.sh")


def run(*args):
    return subprocess.run([SCRIPT, *args], cwd=ROOT, capture_output=True, text=True)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        for name, body in (("001-rename-app.patch", "--- a\n+++ b\n"),
                           ("002-hide-ads.patch", "--- c\n+++ d\n")):
            with open(os.path.join(self.dir.name, name), "w", encoding="utf-8") as handle:
                handle.write(body)

    def tearDown(self):
        self.dir.cleanup()

    def test_list_prints_every_patch_with_a_hash(self):
        result = run("--app", "boone", "--list", "--patches-dir", self.dir.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("001-rename-app.patch", result.stdout)
        self.assertIn("002-hide-ads.patch", result.stdout)
        self.assertIn("2 patch(es)", result.stdout)
        digest = hashlib.sha256(b"--- a\n+++ b\n").hexdigest()
        self.assertIn(digest[:16], result.stdout)

    def test_json_has_full_hashes_and_applied_state(self):
        with open(os.path.join(self.dir.name, ".applied"), "w", encoding="utf-8") as handle:
            handle.write("001-rename-app.patch\n")
        result = run("--app", "boone", "--list", "--json", "--patches-dir", self.dir.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entries = json.loads(result.stdout)
        self.assertEqual([entry["name"] for entry in entries],
                         ["001-rename-app.patch", "002-hide-ads.patch"])
        self.assertEqual(entries[0]["sha256"], hashlib.sha256(b"--- a\n+++ b\n").hexdigest())
        self.assertTrue(entries[0]["applied"])
        self.assertFalse(entries[1]["applied"])
        self.assertEqual(entries[0]["bytes"], len(b"--- a\n+++ b\n"))

    def test_patches_json_is_written_to_github_output(self):
        handle, path = tempfile.mkstemp()
        os.close(handle)
        try:
            env = dict(os.environ, GITHUB_OUTPUT=path)
            result = subprocess.run(
                [SCRIPT, "--app", "boone", "--list", "--json", "--patches-dir", self.dir.name],
                cwd=ROOT, capture_output=True, text=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            with open(path, encoding="utf-8") as source:
                written = source.read()
            self.assertIn("patches_json=[", written)
            self.assertIn("002-hide-ads.patch", written)
        finally:
            os.unlink(path)

    def test_empty_directory_lists_zero_patches(self):
        with tempfile.TemporaryDirectory() as empty:
            result = run("--app", "boone", "--list", "--patches-dir", empty)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("0 patch(es)", result.stdout)

            result = run("--app", "boone", "--list", "--json", "--patches-dir", empty)
            self.assertEqual(json.loads(result.stdout), [])


if __name__ == "__main__":
    unittest.main()
