"""Tests for scripts/rewrite-bundle-id.sh (F5).

Covers the allow-list (only project files may change), --check, test-bundle
suffixes, the Godot preset and the authoritative --verify against a real
.xcarchive and .ipa layout.
"""
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "rewrite-bundle-id.sh")

OLD_ID = "com.old.app"
NEW_ID = "com.new.app"


def registry_payload(build_type="xcode", bundle_id_original=OLD_ID):
    return {
        "version": 3,
        "default_app": "demo",
        "apps": [
            {
                "slug": "demo",
                "name": "Demo",
                "status": "active",
                "build_type": build_type,
                "source": {"mode": "local", "licence_status": "verified"},
                "toolchain": {
                    "runner": "macos-26",
                    "project": "Demo.xcodeproj",
                    "scheme": "Demo",
                },
                "identity": {
                    "bundle_id_original": bundle_id_original,
                    "bundle_id": NEW_ID,
                },
                "patches": [],
                "build_settings": {},
                "permitted_overrides": [],
                "signing": {"mode": "unsigned"},
                "output": {"ipa_name": "Demo-unsigned.ipa"},
            }
        ],
    }


class Tree:
    """A throwaway project tree plus a registry file."""

    def __init__(self, build_type="xcode", bundle_id_original=OLD_ID):
        self.build_type = build_type
        self.original = bundle_id_original

    def __enter__(self):
        self.root = tempfile.mkdtemp()
        self.tree = os.path.join(self.root, "src")
        os.makedirs(os.path.join(self.tree, "Demo.xcodeproj"))
        with open(os.path.join(self.tree, "Demo.xcodeproj", "project.pbxproj"), "w", encoding="utf-8") as out:
            out.write(
                "PRODUCT_BUNDLE_IDENTIFIER = %s;\n"
                "PRODUCT_BUNDLE_IDENTIFIER = %sTests;\n" % (OLD_ID, OLD_ID)
            )
        os.makedirs(os.path.join(self.tree, "Demo"))
        with open(os.path.join(self.tree, "Demo", "Info.plist"), "w", encoding="utf-8") as out:
            out.write("<plist><dict><key>CFBundleIdentifier</key><string>%s</string></dict></plist>\n" % OLD_ID)
        with open(os.path.join(self.tree, "notes.json"), "w", encoding="utf-8") as out:
            out.write(json.dumps({"mention": OLD_ID}))
        with open(os.path.join(self.tree, "README.md"), "w", encoding="utf-8") as out:
            out.write("The app used to be %s\n" % OLD_ID)
        handle, self.registry = tempfile.mkstemp(suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(registry_payload(self.build_type, self.original), out)
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.root, ignore_errors=True)
        os.unlink(self.registry)
        return False

    def run(self, *args):
        return subprocess.run(
            [SCRIPT, "--app", "demo", "--registry", self.registry, *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    def read(self, rel):
        with open(os.path.join(self.tree, rel), encoding="utf-8") as handle:
            return handle.read()


class RewriteTests(unittest.TestCase):
    def test_rewrites_project_files_and_leaves_resources_alone(self):
        with Tree() as tree:
            result = tree.run("--target", tree.tree)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            pbx = tree.read("Demo.xcodeproj/project.pbxproj")
            self.assertIn(NEW_ID, pbx)
            self.assertIn(NEW_ID + "Tests", pbx)
            self.assertNotIn(OLD_ID, pbx)
            self.assertIn(NEW_ID, tree.read("Demo/Info.plist"))
            self.assertIn(OLD_ID, tree.read("notes.json"), "JSON must never be rewritten")
            self.assertIn(OLD_ID, tree.read("README.md"), "Markdown must never be rewritten")

    def test_check_reports_work_and_changes_nothing(self):
        with Tree() as tree:
            before = tree.read("Demo.xcodeproj/project.pbxproj")
            result = tree.run("--target", tree.tree, "--check")
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("still need rewriting", result.stdout)
            self.assertEqual(tree.read("Demo.xcodeproj/project.pbxproj"), before)

    def test_check_passes_after_rewrite(self):
        with Tree() as tree:
            tree.run("--target", tree.tree)
            result = tree.run("--target", tree.tree, "--check")
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("Dry run passed", result.stdout)

    def test_equal_ids_are_a_no_op(self):
        # Regression (run 46541660429): when the registered id already equals
        # the original, the rewrite is a no-op and must pass --check and
        # rewrite instead of failing on the identifier left in project.pbxproj.
        with Tree(bundle_id_original=NEW_ID) as tree:
            pbx = os.path.join(tree.tree, "Demo.xcodeproj", "project.pbxproj")
            with open(pbx, "w", encoding="utf-8") as out:
                out.write("PRODUCT_BUNDLE_IDENTIFIER = %s;\n" % NEW_ID)
            result = tree.run("--target", tree.tree, "--check")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("nothing to rewrite", result.stdout)
            result = tree.run("--target", tree.tree)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("nothing to rewrite", result.stdout)
            self.assertIn(NEW_ID, tree.read("Demo.xcodeproj/project.pbxproj"))

    def test_godot_export_preset_is_rewritten(self):
        with Tree(build_type="godot") as tree:
            with open(os.path.join(tree.tree, "export_presets.cfg"), "w", encoding="utf-8") as out:
                out.write('[preset.0]\nname="iOS"\napplication/bundle_identifier="com.godot.original"\n')
            result = tree.run("--target", tree.tree)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn('application/bundle_identifier="%s"' % NEW_ID, tree.read("export_presets.cfg"))

    def test_unknown_app_fails(self):
        with Tree() as tree:
            result = subprocess.run(
                [SCRIPT, "--app", "nope", "--registry", tree.registry],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("not registered", result.stderr)


class VerifyTests(unittest.TestCase):
    def make_archive(self, root, bundle_id):
        app = os.path.join(root, "Demo.xcarchive", "Products", "Applications", "Demo.app")
        os.makedirs(app)
        with open(os.path.join(app, "Info.plist"), "wb") as out:
            plistlib.dump({"CFBundleIdentifier": bundle_id}, out)
        return os.path.join(root, "Demo.xcarchive")

    def test_verify_accepts_the_registered_identifier(self):
        with Tree() as tree, tempfile.TemporaryDirectory() as out:
            archive = self.make_archive(out, NEW_ID)
            result = tree.run("--verify", archive)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("verified: " + NEW_ID, result.stdout)

    def test_verify_rejects_a_stale_identifier(self):
        with Tree() as tree, tempfile.TemporaryDirectory() as out:
            archive = self.make_archive(out, OLD_ID)
            result = tree.run("--verify", archive)
            self.assertEqual(result.returncode, 1)
            self.assertIn("expected '%s'" % NEW_ID, result.stderr)

    def test_verify_reads_an_ipa(self):
        with Tree() as tree, tempfile.TemporaryDirectory() as out:
            ipa = os.path.join(out, "Demo.ipa")
            with zipfile.ZipFile(ipa, "w") as archive:
                archive.writestr("Payload/Demo.app/Info.plist", plistlib.dumps({"CFBundleIdentifier": NEW_ID}))
            result = tree.run("--verify", ipa)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
