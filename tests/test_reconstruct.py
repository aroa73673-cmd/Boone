"""Tests for boone_reconstruct: generation, validation and honest labelling."""

from __future__ import annotations

import contextlib
import io
import os
import plistlib
import sys
import tempfile
import unittest
from unittest import mock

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


def _read(path: str, mode: str = "r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as handle:
        return handle.read()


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
        text = _read(pbx)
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
        data = plistlib.loads(_read(info, "rb"))
        # Xcode substitutes the bundle id from the build settings, so Info.plist
        # carries the variable and the project file carries the real value.
        self.assertEqual(data["CFBundleIdentifier"], "$(PRODUCT_BUNDLE_IDENTIFIER)")
        pbx = _read(os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj"))
        self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = com.example.fieldnotes;", pbx)

    def test_reconstruction_md_is_honest(self) -> None:
        self._generate()
        text = _read(os.path.join(self.out, "RECONSTRUCTION.md"))
        self.assertIn("not the original", text.lower())

    def test_validation_detects_missing_file(self) -> None:
        self._generate()
        os.remove(os.path.join(self.out, "FieldNotes", "App.swift"))
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("App.swift" in p for p in problems))

    def test_validation_detects_a_project_that_lists_a_deleted_file(self) -> None:
        # The reverse direction: the project still names a Swift file that is no
        # longer on disk (Xcode would fail to compile it).
        self._generate()
        pbx = os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj")
        with open(pbx, "a", encoding="utf-8") as handle:
            handle.write('/* stale */ path = "Screens/Deleted.swift";\n')
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(
            any("Deleted.swift" in p and "missing on disk" in p for p in problems), problems
        )

    def test_validation_detects_an_unreferenced_swift_file(self) -> None:
        self._generate()
        extra = os.path.join(self.out, "FieldNotes", "Orphan.swift")
        with open(extra, "w", encoding="utf-8") as handle:
            handle.write("import SwiftUI\n")
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("Orphan.swift" in p and "not referenced" in p for p in problems), problems)

    def test_validation_detects_a_missing_info_plist(self) -> None:
        self._generate()
        os.remove(os.path.join(self.out, "FieldNotes", "Info.plist"))
        self.assertTrue(any("Info.plist is missing" in p for p in reconstruct.validate_project(self.out)))

    def test_validation_reports_an_empty_directory(self) -> None:
        problems = reconstruct.validate_project(self._tmp.name)
        self.assertEqual(problems, ["no .xcodeproj directory found in %s" % self._tmp.name])

    def test_spec_rejects_values_that_would_corrupt_the_project(self) -> None:
        for bad in (
            {"bundle_id": "com.x; FOO = bar"},
            {"bundle_id": "com.x\nFOO = bar"},
            {"bundle_id": "nodots"},
            {"bundle_id": "com..double"},
            {"bundle_id": "-com.leading"},
            {"minimum_ios": "17.0; FOO = bar"},
            {"minimum_ios": "latest"},
            {"minimum_ios": "1.2.3.4"},
            {"accent_color": "red"},
            {"accent_color": '#000"); x("'},
        ):
            with self.subTest(spec=bad):
                with self.assertRaises(ValueError):
                    reconstruct.spec_from_dict(dict(SPEC, **bad))

    def test_spec_accepts_normal_values(self) -> None:
        spec = reconstruct.spec_from_dict(dict(SPEC, minimum_ios="17", accent_color="#aBc123"))
        self.assertEqual(spec.minimum_ios, "17")
        self.assertEqual(spec.accent_color, "#aBc123")
        self.assertEqual(spec.bundle_id, "com.example.fieldnotes")

    def test_report_with_malformed_identifiers_uses_a_recorded_placeholder(self) -> None:
        report = {"app": {"bundle_id": "com.evil; X = y", "minimum_version": "17; Y = z", "bundle_name": "Evil"}}
        spec = reconstruct.spec_from_report(report)
        self.assertEqual(spec.bundle_id, "com.example.reconstructed")
        self.assertEqual(spec.minimum_ios, "16.0")
        self.assertTrue(any("bundle identifier" in note for note in spec.notes))
        self.assertTrue(any("minimum iOS" in note for note in spec.notes))
        reconstruct.generate(spec, self.out)
        self.assertEqual(reconstruct.validate_project(self.out), [])
        self.assertNotIn("X = y", _read(os.path.join(self.out, "Evil.xcodeproj", "project.pbxproj")))

    def test_report_with_valid_identifiers_is_used_as_is(self) -> None:
        report = {"app": {"bundle_id": "com.example.real", "minimum_version": "17.2", "bundle_name": "Real"}}
        spec = reconstruct.spec_from_report(report)
        self.assertEqual((spec.bundle_id, spec.minimum_ios), ("com.example.real", "17.2"))

    def test_validation_detects_unbalanced_braces(self) -> None:
        self._generate()
        pbx = os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj")
        with open(pbx, "a", encoding="utf-8") as handle:
            handle.write("{")
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("brace" in p.lower() for p in problems))

    def test_validation_detects_a_missing_bundle_identifier(self) -> None:
        self._generate()
        info = os.path.join(self.out, "FieldNotes", "Info.plist")
        data = plistlib.loads(_read(info, "rb"))
        del data["CFBundleIdentifier"]
        with open(info, "wb") as handle:
            handle.write(plistlib.dumps(data))
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("CFBundleIdentifier" in p for p in problems), problems)

    def test_validation_detects_an_empty_build_setting_bundle_identifier(self) -> None:
        self._generate()
        pbx = os.path.join(self.out, "FieldNotes.xcodeproj", "project.pbxproj")
        text = _read(pbx).replace(
            "PRODUCT_BUNDLE_IDENTIFIER = com.example.fieldnotes;",
            "PRODUCT_BUNDLE_IDENTIFIER = ;",
            1,
        )
        with open(pbx, "w", encoding="utf-8") as handle:
            handle.write(text)
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("invalid bundle identifier" in p for p in problems), problems)

    def test_validation_detects_a_missing_shared_scheme(self) -> None:
        self._generate()
        scheme = os.path.join(
            self.out, "FieldNotes.xcodeproj", "xcshareddata", "xcschemes", "FieldNotes.xcscheme"
        )
        os.remove(scheme)
        problems = reconstruct.validate_project(self.out)
        self.assertTrue(any("shared scheme" in p for p in problems), problems)

    def test_validation_detects_case_insensitive_filename_collisions(self) -> None:
        # HomeScreen.swift and homescreen.swift are one file on macOS; the
        # second silently overwrites the first. They cannot both exist on a
        # case-insensitive test runner, so the directory listing is simulated.
        self._generate()
        listing = [
            (self.out, ["FieldNotes"], []),
            (
                os.path.join(self.out, "FieldNotes"),
                ["Screens"],
                ["App.swift", "HomeScreen.swift", "homescreen.swift"],
            ),
        ]
        with mock.patch.object(reconstruct.os, "walk", return_value=listing):
            problems = reconstruct._case_collisions(self.out)
        self.assertTrue(any("filename collision" in p for p in problems), problems)

    def test_multiline_values_are_escaped_not_serialized_raw(self) -> None:
        spec = dict(
            SPEC,
            display_name="Line one\nLine two",
            screens=[{
                "name": "Home",
                "title": 'Title "quoted" \\ slash\nsecond line',
                "summary": "Summary\nline",
                "items": ["Item\nline"],
            }],
        )
        reconstruct.generate(reconstruct.spec_from_dict(spec), self.out)
        swift = _read(os.path.join(self.out, "FieldNotes", "Screens", "HomeScreen.swift"))
        self.assertIn(
            'navigationTitle("Title \\"quoted\\" \\\\ slash\\nsecond line")', swift
        )
        self.assertIn('Label("Item\\nline"', swift)
        yaml = _read(os.path.join(self.out, "project.yml"))
        self.assertIn('CFBundleDisplayName: "Line one\\nLine two"', yaml)
        self.assertEqual(reconstruct.validate_project(self.out), [])

    def test_spec_rejects_screen_names_that_collide_on_disk(self) -> None:
        for screens in (
            [{"name": "Home"}, {"name": "home"}],
            [{"name": "Home"}, {"name": "Home!"}],
        ):
            with self.subTest(screens=screens):
                with self.assertRaises(ValueError):
                    reconstruct.spec_from_dict(dict(SPEC, screens=screens))

    def test_cli_generates_and_validates(self) -> None:
        spec_path = os.path.join(self._tmp.name, "spec.json")
        import json

        with open(spec_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(SPEC))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(reconstruct.main(["--spec", spec_path, "--out", self.out]), 0)
            self.assertEqual(reconstruct.main(["--validate", self.out]), 0)


if __name__ == "__main__":
    unittest.main()
