"""Tests for provenance_lib and the write-provenance.sh contract (F9)."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import provenance_lib  # noqa: E402
import registry_lib  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "write-provenance.sh")


def registry_payload():
    return {
        "version": 3,
        "default_app": "demo",
        "apps": [
            {
                "slug": "demo",
                "name": "Demo",
                "status": "active",
                "build_type": "xcode",
                "source": {
                    "mode": "remote",
                    "url": "https://github.com/example/demo",
                    "ref": "a" * 40,
                    "licence": "MIT",
                    "licence_status": "verified",
                    "licence_sha256": "b" * 64,
                },
                "toolchain": {"runner": "macos-26-intel", "project": "Demo.xcodeproj",
                              "scheme": "Demo", "configuration": "Release", "engine_version": ""},
                "identity": {"bundle_id_original": "com.example.original", "bundle_id": "com.example.demo"},
                "patches": ["001-rename-app.patch"],
                "assets": {"overrides_dir": "", "required": []},
                "signing": {"mode": "unsigned", "export_method": "ad-hoc", "secret_set": "default"},
                "secrets": [],
                "output": {"ipa_name": "Demo-unsigned.ipa"},
                "build_settings": {},
                "permitted_overrides": [],
            }
        ],
    }


class Workspace:
    def __init__(self):
        self.root = tempfile.mkdtemp()

    def __enter__(self):
        os.makedirs(os.path.join(self.root, "apps", "demo", "patches"))
        with open(os.path.join(self.root, "apps", "demo", "patches", "001-rename-app.patch"), "w") as out:
            out.write("--- a/file\n+++ b/file\n")
        os.makedirs(os.path.join(self.root, "build"))
        self.ipa = os.path.join(self.root, "build", "Demo-unsigned.ipa")
        with open(self.ipa, "wb") as out:
            out.write(b"PK\x03\x04 pretend ipa")
        # Dependency evidence in a nested directory.
        os.makedirs(os.path.join(self.root, "app", "Project.xcodeproj", "project.xcworkspace", "xshareddata"))
        with open(os.path.join(self.root, "app", "Project.xcodeproj", "project.xcworkspace",
                               "xshareddata", "Package.resolved"), "w") as out:
            out.write('{"pins": []}')
        return self

    def __exit__(self, *exc):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)
        return False


class ManifestTests(unittest.TestCase):
    def test_manifest_schema_and_hashes(self):
        with Workspace() as space:
            registry = registry_payload()
            toolchain = {"xcode": "26.6", "xcode_build": "17F113", "ios_sdk": "iphoneos26.5",
                         "swift": "6.2", "macos": "26.6.1", "runner_label": "macos-26-intel"}
            manifest = provenance_lib.build_manifest(
                "demo", space.ipa, toolchain, registry, root=space.root,
                apps_dir=os.path.join(space.root, "apps"),
                env={"BUILD_NUMBER": "14", "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1"},
                finished_at="2026-11-30T21:03:49Z",
            )

        self.assertEqual(manifest["schema"], "boone.provenance/1")
        self.assertEqual(manifest["app"], {"slug": "demo", "name": "Demo", "build_type": "xcode"})
        self.assertEqual(manifest["toolchain"]["runner_label"], "macos-26-intel")
        self.assertEqual(manifest["build"]["bundle_id"], "com.example.demo")
        self.assertEqual(manifest["build"]["bundle_id_original"], "com.example.original")
        self.assertEqual(manifest["build"]["build_number"], "14")
        self.assertEqual(manifest["build"]["run_id"], 123)
        self.assertFalse(manifest["signed"])
        self.assertEqual(manifest["source"]["licence"], "MIT")
        self.assertEqual(len(manifest["patches"]), 1)
        self.assertEqual(manifest["patches"][0]["name"], "001-rename-app.patch")
        expected = hashlib.sha256(b"PK\x03\x04 pretend ipa").hexdigest()
        self.assertEqual(manifest["artifacts"]["ipa_sha256"], expected)
        self.assertEqual(manifest["artifacts"]["ipa_bytes"], 16)
        self.assertTrue(manifest["dependencies"]["package_resolved_sha256"])

    def test_missing_ipa_is_a_value_error(self):
        with self.assertRaises(ValueError):
            provenance_lib.build_manifest("demo", "/nonexistent.ipa", {}, registry_payload())

    def test_unknown_app_is_a_value_error(self):
        with Workspace() as space:
            with self.assertRaises(ValueError):
                provenance_lib.build_manifest("nope", space.ipa, {}, registry_payload())

    def test_outputs_include_a_checkable_sha256_file(self):
        with Workspace() as space:
            manifest = provenance_lib.build_manifest(
                "demo", space.ipa, {"xcode": "26.6"}, registry_payload(),
                root=space.root, apps_dir=os.path.join(space.root, "apps"),
                finished_at="2030-01-01T00:00:00Z",
            )
            outdir = os.path.join(space.root, "build", "provenance")
            paths = provenance_lib.write_outputs(manifest, space.ipa, outdir)

            self.assertTrue(os.path.isfile(paths["json"]))
            self.assertTrue(os.path.isfile(paths["markdown"]))
            self.assertTrue(os.path.isfile(paths["sha256"]))
            with open(paths["json"], encoding="utf-8") as handle:
                reloaded = json.load(handle)
            self.assertEqual(reloaded["artifacts"]["ipa_sha256"], manifest["artifacts"]["ipa_sha256"])
            with open(paths["sha256"], encoding="utf-8") as handle:
                line = handle.read()
            digest, name = line.split("  ")
            self.assertEqual(name.strip(), "Demo-unsigned.ipa")
            self.assertEqual(digest, manifest["artifacts"]["ipa_sha256"])
            with open(paths["markdown"], encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn(digest, text)
            self.assertIn("Build provenance", text)

    def test_signed_ipa_is_marked_signed(self):
        with Workspace() as space:
            signed = os.path.join(space.root, "build", "Demo-signed.ipa")
            with open(signed, "wb") as out:
                out.write(b"PK\x03\x04 signed")
            manifest = provenance_lib.build_manifest(
                "demo", signed, {"xcode": "26.6"}, registry_payload(), root=space.root,
                apps_dir=os.path.join(space.root, "apps"),
            )
        self.assertTrue(manifest["signed"])


class ShellContractTests(unittest.TestCase):
    def test_refuses_without_an_ipa(self):
        with Workspace() as space:
            os.unlink(space.ipa)
            result = subprocess.run(
                [SCRIPT, "--app", "demo"],
                cwd=ROOT, capture_output=True, text=True,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("no IPA in build/", result.stderr)

    def test_requires_app(self):
        result = subprocess.run([SCRIPT], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--app is required", result.stderr)


if __name__ == "__main__":
    unittest.main()
