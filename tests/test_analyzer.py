"""Tests for boone_analyzer: metadata, Mach-O, entitlements, profiles, reports."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_analyzer as analyzer  # noqa: E402

from tests import ipa_fixtures as fx  # noqa: E402


class AnalyzerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name

    def ipa(self, name: str = "app.ipa", **kwargs) -> str:
        return fx.build_ipa(os.path.join(self.dir, name), **kwargs)

    def analyze(self, **kwargs) -> dict:
        return analyzer.analyze_ipa(self.ipa(**kwargs))

    def run_cli(self, *argv: str):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = analyzer.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class MetadataTests(AnalyzerTestCase):
    def test_reads_info_plist_facts(self) -> None:
        report = self.analyze()
        app = report["app"]
        self.assertEqual(app["bundle_id"], "com.example.demo")
        self.assertEqual(app["version"], "1.2.3")
        self.assertEqual(app["build"], "45")
        self.assertEqual(app["display_name"], "Demo App")
        self.assertEqual(app["executable"], "Demo")
        self.assertEqual(app["url_schemes"], ["demoapp"])
        self.assertEqual(app["device_families"], [1, 2])

    def test_minimum_version_key_matches_what_consumers_read(self) -> None:
        # boone_reconstruct, boone_ai and the web UI all read app.minimum_version.
        report = self.analyze()
        self.assertEqual(report["app"]["minimum_version"], "17.0")
        self.assertNotIn("minimum_os", report["app"])

    def test_reconstruction_keeps_the_observed_minimum_ios(self) -> None:
        import boone_reconstruct as reconstruct

        spec = reconstruct.spec_from_report(self.analyze())
        self.assertEqual(spec.minimum_ios, "17.0")
        self.assertEqual(spec.bundle_id, "com.example.demo")

    def test_file_hashes_are_real(self) -> None:
        path = self.ipa()
        report = analyzer.analyze_ipa(path)
        with open(path, "rb") as handle:
            data = handle.read()
        self.assertEqual(report["file"]["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(report["file"]["size_bytes"], len(data))

    def test_xml_info_plist_is_also_read(self) -> None:
        import plistlib

        xml = plistlib.dumps({"CFBundleIdentifier": "com.example.xml", "CFBundleExecutable": "Demo"}, fmt=plistlib.FMT_XML)
        report = self.analyze(info=xml)
        self.assertEqual(report["app"]["bundle_id"], "com.example.xml")
        encodings = [o.get("encoding") for o in report["observations"] if o.get("fact") == "Info.plist parsed"]
        self.assertEqual(encodings, ["xml"])

    def test_missing_info_plist_is_reported_not_raised(self) -> None:
        path = os.path.join(self.dir, "noinfo.ipa")
        fx.write_zip(path, [("Payload/Demo.app/Demo", fx.macho())])
        report = analyzer.analyze_ipa(path)
        self.assertTrue(any("Info.plist not found" in e for e in report["errors"]))
        self.assertEqual(report["app"], {})

    def test_corrupt_info_plist_is_reported(self) -> None:
        report = self.analyze(info=b"this is not a plist")
        self.assertTrue(any("could not be parsed" in e for e in report["errors"]))

    def test_not_an_app_bundle(self) -> None:
        path = os.path.join(self.dir, "other.zip")
        fx.write_zip(path, [("readme.txt", b"hello")])
        report = analyzer.analyze_ipa(path)
        self.assertTrue(any("not an iOS app bundle" in e for e in report["errors"]))
        self.assertTrue(any("not an installable" in c["statement"] for c in report["conclusions"]))

    def test_stored_blob_ipa_name_does_not_hide_an_xcode_project(self) -> None:
        # Control Centre stores every upload as blob.ipa. The suffix is not the
        # uploaded filename and must not force IPA analysis.
        path = os.path.join(self.dir, "blob.ipa")
        fx.write_zip(
            path,
            [
                ("Demo.xcodeproj/project.pbxproj", b"PRODUCT_BUNDLE_IDENTIFIER = com.example.demo;"),
                ("Demo/DemoApp.swift", b"import SwiftUI\n"),
            ],
        )
        report = analyzer.analyze_package(path)
        self.assertEqual(report["package_kind"], "xcode_project")
        self.assertTrue(report["capabilities"]["source_available"])
        self.assertTrue(report["capabilities"]["rebuildable"])

    def test_stored_blob_ipa_with_payload_is_still_an_ipa(self) -> None:
        path = os.path.join(self.dir, "blob.ipa")
        fx.write_zip(path, [("Payload/Demo.app/Info.plist", fx.info_plist()), ("Payload/Demo.app/Demo", fx.macho())])
        report = analyzer.analyze_package(path)
        self.assertEqual(report["package_kind"], "ipa")
        self.assertEqual(report["app"]["bundle_id"], "com.example.demo")


class MachOTests(AnalyzerTestCase):
    def test_thin_arm64(self) -> None:
        report = self.analyze(binary=fx.macho(swift=True))
        binary = report["binaries"][0]
        self.assertFalse(binary["is_fat"])
        self.assertEqual(binary["cpu_names"], ["arm64"])
        arch = binary["architectures"][0]
        self.assertEqual(arch["bits"], 64)
        self.assertEqual(arch["filetype"], "executable")
        self.assertEqual(arch["endian"], "little")
        self.assertIn("__swift5_", arch["swift_markers"])
        self.assertEqual(arch["objc_markers"], [])

    def test_big_endian_image_is_parsed_too(self) -> None:
        parsed = analyzer.parse_macho(fx.macho(big_endian=True))
        self.assertEqual(parsed["architectures"][0]["endian"], "big")
        self.assertEqual(parsed["cpu_names"], ["arm64"])

    def test_universal_binary_lists_every_slice(self) -> None:
        fat = fx.fat_macho(
            [
                (fx.CPU_ARM64, fx.SUBTYPE_ARM64, fx.macho(swift=True)),
                (fx.CPU_X86_64, fx.SUBTYPE_X86_64, fx.macho(cputype=fx.CPU_X86_64, subtype=fx.SUBTYPE_X86_64, objc=True)),
            ]
        )
        report = self.analyze(binary=fat)
        binary = report["binaries"][0]
        self.assertTrue(binary["is_fat"])
        self.assertEqual(binary["cpu_names"], ["arm64", "x86_64"])
        self.assertEqual(len(binary["architectures"]), 2)
        statements = [c["statement"] for c in report["conclusions"]]
        self.assertTrue(any("universal binary" in s for s in statements))

    def test_objc_and_swift_markers_are_inferred_not_certain(self) -> None:
        report = self.analyze(binary=fx.macho(swift=True, objc=True))
        by_statement = {c["statement"]: c for c in report["conclusions"]}
        swift = by_statement["The app contains Swift runtime metadata indicators."]
        objc = by_statement["The app contains Objective-C metadata indicators."]
        self.assertEqual(swift["basis"], "inferred")
        self.assertEqual(objc["basis"], "inferred")

    def test_non_macho_binary_gives_a_warning(self) -> None:
        report = self.analyze(binary=b"just text, no header at all, but long enough to read")
        self.assertEqual(report["binaries"], [])
        self.assertTrue(any("does not begin with a Mach-O header" in w for w in report["warnings"]))

    def test_garbage_is_not_macho(self) -> None:
        self.assertEqual(analyzer.parse_macho(b""), {})
        self.assertEqual(analyzer.parse_macho(b"\x00" * 64), {})
        self.assertEqual(analyzer.parse_macho(b"MZ" + b"\x00" * 100), {})

    def test_truncated_macho_does_not_crash(self) -> None:
        image = fx.macho(entitlements={"a": True})
        for cut in (4, 12, 28, 40, len(image) - 10):
            analyzer.parse_macho(image[:cut])  # must not raise


class EntitlementsTests(AnalyzerTestCase):
    ENTITLEMENTS = {
        "application-identifier": "ABCDE12345.com.example.demo",
        "get-task-allow": True,
        "com.apple.developer.associated-domains": ["applinks:example.com"],
    }

    def test_entitlements_are_parsed_from_the_signature(self) -> None:
        report = self.analyze(binary=fx.macho(entitlements=self.ENTITLEMENTS))
        ent = report["binaries"][0]["architectures"][0]["entitlements"]
        self.assertEqual(ent["keys"], sorted(self.ENTITLEMENTS))
        self.assertIs(ent["detail"]["get-task-allow"], True)
        self.assertEqual(ent["detail"]["com.apple.developer.associated-domains"], ["applinks:example.com"])

    def test_entitlements_in_a_fat_slice_use_slice_relative_offsets(self) -> None:
        fat = fx.fat_macho(
            [
                (fx.CPU_X86_64, fx.SUBTYPE_X86_64, fx.macho(cputype=fx.CPU_X86_64, subtype=fx.SUBTYPE_X86_64)),
                (fx.CPU_ARM64, fx.SUBTYPE_ARM64, fx.macho(entitlements={"only-on-arm64": True})),
            ]
        )
        parsed = analyzer.parse_macho(fat)
        by_cpu = {a["cpu"]: a for a in parsed["architectures"]}
        self.assertEqual(by_cpu["arm64"]["entitlements"]["keys"], ["only-on-arm64"])
        self.assertEqual(by_cpu["x86_64"]["entitlements"], {})

    def test_conclusion_lists_the_entitlement_keys(self) -> None:
        report = self.analyze(binary=fx.macho(entitlements={"get-task-allow": True}))
        self.assertTrue(any("get-task-allow" in c["statement"] and c["basis"] == "observed" for c in report["conclusions"]))

    def test_unsigned_binary_has_no_entitlements(self) -> None:
        report = self.analyze(binary=fx.macho())
        self.assertEqual(report["binaries"][0]["architectures"][0]["entitlements"], {})

    def test_bad_signature_blob_is_ignored(self) -> None:
        image = bytearray(fx.macho(entitlements={"x": True}))
        image[48:52] = b"\xde\xad\xbe\xef"  # clobber the SuperBlob magic
        parsed = analyzer.parse_macho(bytes(image))
        self.assertEqual(parsed["architectures"][0]["entitlements"], {})


class ProvisioningTests(AnalyzerTestCase):
    def test_profile_facts(self) -> None:
        report = self.analyze(profile=fx.provisioning_profile(devices=3))
        profile = report["provisioning"]
        self.assertEqual(profile["name"], "Demo Development")
        self.assertEqual(profile["team_identifiers"], ["ABCDE12345"])
        self.assertEqual(profile["device_count"], 3)
        self.assertEqual(profile["certificate_count"], 1)
        self.assertIs(profile["expired"], False)
        self.assertFalse(profile["get_task_allow"])
        self.assertIn("application-identifier", profile["entitlement_keys"])

    def test_expired_profile_is_a_warning(self) -> None:
        report = self.analyze(profile=fx.provisioning_profile(expires_in_days=-5))
        self.assertIs(report["provisioning"]["expired"], True)
        self.assertTrue(any("expired" in w for w in report["warnings"]))

    def test_debug_profile_is_a_warning(self) -> None:
        report = self.analyze(profile=fx.provisioning_profile(get_task_allow=True))
        self.assertTrue(report["provisioning"]["get_task_allow"])
        self.assertTrue(any("get-task-allow" in w for w in report["warnings"]))

    def test_missing_profile_is_stated_plainly(self) -> None:
        report = self.analyze()
        self.assertIsNone(report["provisioning"])
        self.assertTrue(any("no embedded.mobileprovision" in w for w in report["warnings"]))
        self.assertTrue(any("No provisioning profile" in c["statement"] for c in report["conclusions"]))

    def test_unparseable_profile_is_a_warning(self) -> None:
        report = self.analyze(profile=b"\x30\x82 no plist in here")
        self.assertIsNone(report["provisioning"])
        self.assertTrue(any("could not be parsed" in w for w in report["warnings"]))

    def test_profile_signature_is_not_claimed_verified(self) -> None:
        self.assertIsNone(analyzer.parse_provisioning_profile(b""))
        doc = analyzer.parse_provisioning_profile.__doc__ or ""
        self.assertIn("not verified", doc)


class FrameworkTests(AnalyzerTestCase):
    def test_frameworks_and_dylibs_are_listed(self) -> None:
        report = self.analyze(
            frameworks=("Alamofire.framework",),
            extra={"Payload/Demo.app/Frameworks/libswiftCore.dylib": fx.macho(filetype=fx.MH_DYLIB)},
        )
        listed = {(f["path"], f["kind"]) for f in report["frameworks"]}
        self.assertIn(("Frameworks/Alamofire.framework", "framework"), listed)
        self.assertIn(("Frameworks/libswiftCore.dylib", "dylib"), listed)

    def test_no_frameworks(self) -> None:
        self.assertEqual(self.analyze()["frameworks"], [])


class ReportTests(AnalyzerTestCase):
    def test_every_conclusion_states_basis_confidence_and_evidence(self) -> None:
        report = self.analyze(binary=fx.macho(swift=True, entitlements={"get-task-allow": True}), profile=fx.provisioning_profile())
        self.assertTrue(report["conclusions"])
        for conclusion in report["conclusions"]:
            self.assertEqual(set(conclusion), {"statement", "basis", "confidence", "evidence"})
            self.assertIn(conclusion["basis"], ("observed", "inferred"))
            self.assertTrue(conclusion["evidence"])

    def test_report_never_claims_to_recover_source(self) -> None:
        report = self.analyze()
        last = report["conclusions"][-1]["statement"]
        self.assertIn("does not recover source", last)
        self.assertIn("FairPlay", last)

    def test_schema_and_limits_are_echoed(self) -> None:
        report = self.analyze()
        self.assertEqual(report["schema"], "boone.ipa-report")
        self.assertTrue(report["archive"]["safe"])
        self.assertEqual(report["archive"]["limits"]["max_compression_ratio"], analyzer.MAX_COMPRESSION_RATIO)

    def test_json_round_trips(self) -> None:
        report = self.analyze(profile=fx.provisioning_profile(), binary=fx.macho(entitlements={"get-task-allow": True}))
        again = json.loads(analyzer.render_json(report))
        self.assertEqual(again["app"]["bundle_id"], "com.example.demo")
        self.assertEqual(again["provisioning"]["team_identifiers"], ["ABCDE12345"])

    def test_html_report_renders_the_facts(self) -> None:
        html = analyzer.render_html(self.analyze(profile=fx.provisioning_profile()))
        self.assertIn("com.example.demo", html)
        self.assertIn("1.2.3", html)
        self.assertTrue(html.lstrip().lower().startswith("<!doctype html"))

    def test_html_escapes_untrusted_values(self) -> None:
        hostile = '<script>alert("x")</script>'
        info = fx.info_plist(CFBundleDisplayName=hostile, CFBundleName=hostile, CFBundleIdentifier="com.example.<img src=x onerror=alert(1)>")
        html = analyzer.render_html(self.analyze(info=info))
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;", html)


class CommandLineTests(AnalyzerTestCase):
    def test_summary_and_files(self) -> None:
        path = self.ipa()
        json_path = os.path.join(self.dir, "out.json")
        html_path = os.path.join(self.dir, "out.html")
        code, out, _err = self.run_cli(path, "--json", json_path, "--html", html_path)
        self.assertEqual(code, 0)
        self.assertIn("com.example.demo", out)
        with open(json_path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["app"]["bundle_id"], "com.example.demo")
        with open(html_path, encoding="utf-8") as handle:
            self.assertIn("com.example.demo", handle.read())

    def test_check_only_for_a_safe_archive(self) -> None:
        code, out, _err = self.run_cli(self.ipa(), "--check-only")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("safe:"))

    def test_exit_code_2_for_a_non_zip(self) -> None:
        path = os.path.join(self.dir, "bad.ipa")
        with open(path, "wb") as handle:
            handle.write(b"not a zip at all")
        code, _out, err = self.run_cli(path)
        self.assertEqual(code, 2)
        self.assertIn("not a ZIP archive", err)

    def test_exit_code_2_for_a_missing_file(self) -> None:
        code, _out, err = self.run_cli(os.path.join(self.dir, "missing.ipa"))
        self.assertEqual(code, 2)
        self.assertIn("no such file", err)

    def test_exit_code_3_for_an_unsafe_archive(self) -> None:
        path = os.path.join(self.dir, "evil.ipa")
        fx.write_zip(path, [("../escape.txt", b"x")])
        code, _out, err = self.run_cli(path, "--check-only")
        self.assertEqual(code, 3)
        self.assertIn("REFUSED", err)
        self.assertIn("../escape.txt", err)

    def test_analyzing_an_unsafe_archive_also_exits_3(self) -> None:
        # analyze_ipa() turns UnsafeArchive into a report, so the CLI used to
        # print the refusal and still exit 0.
        path = os.path.join(self.dir, "evil-report.ipa")
        fx.write_zip(path, [("../escape.txt", b"x")])
        code, _out, err = self.run_cli(path)
        self.assertEqual(code, 3, err)
        self.assertIn("REFUSED", err)

    def test_exit_code_1_when_the_written_report_contains_errors(self) -> None:
        path = os.path.join(self.dir, "noinfo.ipa")
        fx.write_zip(path, [("Payload/Demo.app/Demo", fx.macho())])
        code, out, _err = self.run_cli(path)
        self.assertEqual(code, 1)
        self.assertIn("Info.plist not found", out)

    def test_unsafe_metadata_is_refused_before_the_crc_scan(self) -> None:
        # A traversal entry whose stored payload has a broken CRC used to be
        # reported as a corrupt archive after inspect_archive scanned the whole
        # archive with testzip(). The safety refusal must win without the scan.
        path = os.path.join(self.dir, "traversal-corrupt.ipa")
        fx.write_zip(path, [("../escape.txt", b"AAAA")], compression=zipfile.ZIP_STORED)
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        offset = data.find(b"AAAA")
        self.assertNotEqual(offset, -1)
        data[offset] ^= 0xFF
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(analyzer.UnsafeArchive) as caught:
            analyzer.inspect_archive(path)
        self.assertTrue(any("escape.txt" in f["name"] for f in caught.exception.findings))


if __name__ == "__main__":
    unittest.main()
