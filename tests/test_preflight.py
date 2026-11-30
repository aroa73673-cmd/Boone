"""Tests for scripts/preflight.sh: readiness, refusal and diagnostics.

The tests drive the real shell script with a temporary registry, so they cover
argument parsing, the resolve/validate wiring and the messages a human sees.
"""
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREFlight = os.path.join(ROOT, "scripts", "preflight.sh")

SECRET_VARS = (
    "IOS_P12_BASE64", "IOS_P12_PASSWORD", "IOS_MOBILEPROVISION_BASE64", "IOS_TEAM_ID",
    "BETA_IOS_P12_BASE64", "BETA_IOS_P12_PASSWORD",
    "BETA_IOS_MOBILEPROVISION_BASE64", "BETA_IOS_TEAM_ID",
    "CERT_P12_BASE64", "CERT_PASSWORD", "PROVISIONING_PROFILE_BASE64", "TEAM_ID",
)


def app(slug="demo", **overrides):
    payload = {
        "slug": slug,
        "name": "Demo",
        "status": "active",
        "build_type": "xcode",
        "source": {
            "mode": "local",
            "url": "",
            "ref": "",
            "ref_type": "in-repo",
            "licence": "own-work (in-repository)",
            "licence_status": "verified",
            "licence_sha256": "",
            "submodules": False,
            "lfs": False,
        },
        "toolchain": {
            "xcode_major": "26",
            "runner": "macos-26",
            "engine_version": "",
            "project": "BooneApp.xcodeproj",
            "workspace": "",
            "scheme": "BooneApp",
            "configuration": "Release",
            "min_ios": "17.0",
            "dependency_install": "",
            "export_preset": "",
            "unity_target": "",
        },
        "identity": {
            "bundle_id_original": "com.example.demo",
            "bundle_id": "com.example.demo",
            "entitlements": "",
            "url_schemes": [],
        },
        "patches": [],
        "assets": {"overrides_dir": "", "required": []},
        "signing": {"mode": "unsigned", "export_method": "ad-hoc", "secret_set": "default"},
        "secrets": [],
        "output": {"ipa_name": "DemoApp-unsigned.ipa"},
        "build_settings": {"IPHONEOS_DEPLOYMENT_TARGET": "17.0"},
        "permitted_overrides": ["CURRENT_PROJECT_VERSION"],
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(payload.get(key), dict):
            payload[key] = {**payload[key], **value}
        else:
            payload[key] = value
    return payload


def run_preflight(payload, *args):
    handle, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        if isinstance(payload, str):
            out.write(payload)
        else:
            json.dump({"version": 3, "default_app": "demo", "apps": [payload]}, out)
    env = {key: value for key, value in os.environ.items() if key not in SECRET_VARS}
    try:
        return subprocess.run(
            [PREFlight, "--registry", path, "--skip-tests", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=env,
        )
    finally:
        os.unlink(path)


class ReadyTests(unittest.TestCase):
    def test_repository_default_app_is_ready(self):
        result = subprocess.run(
            [PREFlight, "--skip-tests"], cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("app 'boone' resolved", result.stdout)
        self.assertIn("PREFLIGHT OK", result.stdout)

    def test_unsigned_local_app_is_ready(self):
        result = run_preflight(app())
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("unsigned build: no signing secrets needed", result.stdout)
        self.assertIn("PREFLIGHT OK", result.stdout)

    def test_unity_is_warned_as_experimental_but_not_blocked(self):
        payload = app(
            build_type="unity",
            toolchain={"engine_version": "2022.3.62f1"},
            unity_licence_confirmed=True,
        )
        result = run_preflight(payload)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("experimental", result.stdout)

    def test_unfetched_remote_source_is_a_warning_not_a_failure(self):
        payload = app(
            source={
                "mode": "remote",
                "url": "https://github.com/example/demo",
                "ref": "a" * 40,
                "licence": "MIT",
                "licence_status": "verified",
            },
            identity={"bundle_id_original": "com.example.original", "bundle_id": "com.example.demo"},
        )
        result = run_preflight(payload)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("source not fetched yet", result.stdout)

    def test_strict_turns_the_warning_into_a_failure(self):
        payload = app(
            source={
                "mode": "remote",
                "url": "https://github.com/example/demo",
                "ref": "a" * 40,
                "licence": "MIT",
                "licence_status": "verified",
            },
            identity={"bundle_id_original": "com.example.original", "bundle_id": "com.example.demo"},
        )
        result = run_preflight(payload, "--strict")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("PREFLIGHT FAILED", result.stdout)


class RefusalTests(unittest.TestCase):
    def test_unknown_app_is_refused_with_the_registered_list(self):
        result = run_preflight(app(), "--app", "nope")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("app could not be resolved", result.stdout)
        self.assertIn("not in apps/registry.json", result.stdout)

    def test_inactive_app_is_refused(self):
        result = run_preflight(app(status="registered"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("only 'active' apps build", result.stdout)

    def test_unreal_is_refused_with_the_reason(self):
        result = run_preflight(app(build_type="unreal", toolchain={"engine_version": "5.4"}))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Epic-linked GitHub account", result.stdout)

    def test_floating_runner_label_is_refused(self):
        result = run_preflight(app(toolchain={"runner": "macos-latest"}))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("not allowed", result.stdout)

    def test_missing_local_project_is_refused(self):
        result = run_preflight(app(toolchain={"project": "Nope.xcodeproj", "workspace": ""}))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("local project missing", result.stdout)

    def test_invalid_json_registry_is_refused(self):
        result = run_preflight("{not json")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("not valid JSON", result.stdout)

    def test_signed_mode_without_secrets_names_what_is_missing(self):
        result = run_preflight(app(signing={"mode": "signed"}))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("secrets are missing", result.stdout)
        self.assertIn("IOS_P12_BASE64", result.stdout)

    def test_named_secret_set_expects_the_prefixed_names(self):
        result = run_preflight(app(signing={"mode": "signed", "secret_set": "beta"}))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("BETA_IOS_P12_BASE64", result.stdout)

    def test_unknown_argument_is_a_usage_error(self):
        result = run_preflight(app(), "--bogus")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("unknown argument", result.stderr)


if __name__ == "__main__":
    unittest.main()
