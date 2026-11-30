"""Tests for fetch-source.sh (F4) that need no network.

The network paths (clone, pin check, licence detection upstream) are exercised
by a real fetch; everything that can be decided from the registry is covered
here, including the refusals that must happen before any macOS minute.
"""
import json
import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "fetch-source.sh")


def app(**overrides):
    payload = {
        "slug": "demo",
        "name": "Demo",
        "status": "registered",
        "build_type": "xcode",
        "source": {
            "mode": "remote",
            "url": "https://github.com/example/demo",
            "ref": "a" * 40,
            "licence": "MIT",
            "licence_status": "verified",
        },
        "toolchain": {"project": "Demo.xcodeproj", "scheme": "Demo"},
        "identity": {"bundle_id": "com.example.demo"},
        "patches": [],
        "build_settings": {},
        "permitted_overrides": [],
    }
    for key, value in overrides.items():
        payload[key] = value
    return payload


def run(payload, *args, env=None):
    import tempfile

    handle, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump({"version": 3, "default_app": "demo", "apps": [payload]}, out)
    merged = {key: value for key, value in os.environ.items() if key != "GITHUB_ACTIONS"}
    if env:
        merged.update(env)
    try:
        return subprocess.run(
            [SCRIPT, "--app", "demo", "--registry", path, *args],
            cwd=ROOT, capture_output=True, text=True, env=merged, timeout=60,
        )
    finally:
        os.unlink(path)


class RefusalTests(unittest.TestCase):
    def test_unregistered_app(self):
        result = run(app(), "--app", "nope")
        # --app nope wins over the positional passed by run(); the script must
        # still refuse it.
        self.assertEqual(result.returncode, 1)
        self.assertIn("not registered", result.stderr)

    def test_http_url_is_refused(self):
        result = run(app(source={"mode": "remote", "url": "http://example.com/demo",
                                 "ref": "a" * 40}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("must be https://", result.stderr)

    def test_credentials_in_url_are_refused(self):
        result = run(app(source={"mode": "remote", "url": "https://user:token@example.com/demo",
                                 "ref": "a" * 40}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("must not embed credentials", result.stderr)

    def test_missing_ref_is_refused(self):
        result = run(app(source={"mode": "remote", "url": "https://github.com/example/demo",
                                 "ref": ""}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("no source_ref", result.stderr)

    def test_unknown_source_mode_is_refused(self):
        result = run(app(source={"mode": "ftp", "url": "https://example.com/x", "ref": "a"}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown source_mode", result.stderr)

    def test_local_app_without_project_is_refused(self):
        result = run(app(source={"mode": "local"}, toolchain={"project": "", "scheme": "Demo"}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("has no project", result.stderr)

    def test_local_app_with_a_missing_project_is_refused(self):
        result = run(app(source={"mode": "local"}, toolchain={"project": "Nope.xcodeproj"}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("which does not exist", result.stderr)


class LocalModeTests(unittest.TestCase):
    """boone is local: fetching it must verify, not clone."""

    def test_boone_local_source_verifies_and_writes_the_record(self):
        doc = os.path.join(ROOT, "apps", "boone", "SOURCE.md")
        existed = os.path.exists(doc)
        before = None
        if existed:
            with open(doc, encoding="utf-8") as handle:
                before = handle.read()
        try:
            result = subprocess.run(
                [SCRIPT, "--app", "boone"], cwd=ROOT, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Local source verified", result.stdout)
            with open(doc, encoding="utf-8") as handle:
                record = handle.read()
            self.assertIn("| Build type | xcode |", record)
            self.assertIn("| Licence status | verified |", record)
            self.assertIn("BooneApp.xcodeproj", record)
        finally:
            if existed:
                with open(doc, "w", encoding="utf-8") as handle:
                    handle.write(before)
            elif os.path.exists(doc):
                os.unlink(doc)


if __name__ == "__main__":
    unittest.main()
