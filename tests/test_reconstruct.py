"""Tests for boone_reconstruct: generation, validation and honest labelling."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_reconstruct as reconstruct  # noqa: E402


SPEC = {
    "app_name": "Field Notes",
    "bundle_id": "com.example.fieldnotes",
    "minimum_ios": "16.0",
    "screens": [
        {"name": "Home", "title": "Home", "summary": "Landing screen"},
        {"name": "Settings", "title": "Settings", "summary": "Preferences"},
    ],
    "components": ["Card", "PrimaryButton"],
    "assets": [],
}


class ReconstructTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.out = os.path.join(self._tmp.name, "project")

    def _generate(self) -> dict:
        return reconstruct.generate(reconstruct.spec_from_dict(SPEC), self.out)

    def test_generates_a_project(self) -> None:
        result = self._generate()
        self.assertTrue(os.path.isdir(self.out))
        self.assertGreaterEqual(len(result["files"]), 10)

    def test_project_validates(self) -> None:
        self._generate()
        problems = reconstruct.validate_project(self.out)
        self.assertEqual(problems, [])

    def test_pbxproj_braces_balance(self) -> None:
        self._generate()
        pbx = os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj")
        text = open(pbx, encoding="utf-8").read()
        self.assertEqual(text.count("{"), text.count("}"))

    def test_scheme_is_valid_xml(self) -> None:
        self._generate()
        scheme = os.path.join(
            self.out, "FieldNotes.xcodeproj", "xcshareddata", "xcschemes", "FieldNotes.xcscheme"
        )
        import xml.etree.ElementTree as ET

        ET.parse(scheme)

    def test_info_plist_has_bundle_id(self) -> None:
        self._generate()
        import plistlib

        info = os.path.join(self.out, "FieldNotes", "Info.plist")
        data = plistlib.load(open(info, "rb"))
        # Xcode substitutes the bundle id from the build settings, so Info.plist
        # carries the variable and the project file carries the real value.
        self.assertEqual(data["CFBundleIdentifier"], "$(PRODUCT_BUNDLE_IDENTIFIER)")
        pbx = open(
            os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj"), encoding="utf-8"
        ).read()
        self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = com.example.fieldnotes;", pbx)

    def test_reconstruction_md_is_honest(self) -> None:
        self._generate()
        text = open(os.path.join(self.out, "RECONSTRUCTION.md"), encoding="utf-8").read()
        self.assertIn("not the original", text.lower())

    def test_validation_detects_missing_file(self) -> None:
        self._generate()
        os.remove(os.path.join(self.out, "FieldNotes", "App.swift"))
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("App.swift" in p for p in problems))

    def test_validation_detects_unbalanced_braces(self) -> None:
        self._generate()
        pbx = os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj")
        open(pbx, "a", encoding="utf-8").write("{")
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("brace" in p.lower() for p in problems))

    def test_cli_generates_and_validates(self) -> None:
        spec_path = os.path.join(self._tmp.name, "spec.json")
        import json

        open(spec_path, "w", encoding="utf-8").write(json.dumps(SPEC))
        self.assertEqual(reconstruct.main(["--spec", spec_path, "--out", self.out]), 0)
        self.assertEqual(reconstruct.main(["--validate", self.out]), 0)


if __name__ == "__main__":
    unittest.main()
