"""Tests for the engine lanes (F12-F14) that can run off-macOS.

What is covered: build-type gating, missing-evidence refusals, the Unity
secrets/disk gate and its honest "not ready" report. What is not covered: an
actual export, because that needs macOS and a real fixture — see
docs/ENGINES.md and docs/VALIDATION.md.
"""
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def lane(name):
    return os.path.join(ROOT, "scripts", "lanes", name + ".sh")


def app(slug="engine", build_type="unity", engine="2022.3.62f1", preset="iOS"):
    return {
        "slug": slug,
        "name": "Engine",
        "status": "active",
        "build_type": build_type,
        "source": {"mode": "remote", "url": "https://github.com/example/engine",
                   "ref": "a" * 40, "licence": "MIT", "licence_status": "verified"},
        "toolchain": {
            "runner": "macos-26",
            "project": "",
            "workspace": "Runner.xcworkspace" if build_type == "flutter" else "",
            "scheme": "Engine",
            "engine_version": engine,
            "export_preset": preset,
        },
        "identity": {"bundle_id_original": "com.example.engine",
                     "bundle_id": "com.example.demo"},
        "patches": [],
        "assets": {"overrides_dir": "", "required": []},
        "signing": {"mode": "unsigned", "export_method": "ad-hoc", "secret_set": "default"},
        "secrets": [],
        "output": {"ipa_name": "Engine-unsigned.ipa"},
        "build_settings": {},
        "permitted_overrides": [],
        "unity_licence_confirmed": build_type == "unity",
    }


def run(script, payload, *args, env=None):
    handle, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump({"version": 3, "default_app": payload["slug"], "apps": [payload]}, out)
    merged = {key: value for key, value in os.environ.items()
              if key not in ("UNITY_LICENSE", "UNITY_EMAIL", "UNITY_PASSWORD")}
    if env:
        merged.update(env)
    try:
        return subprocess.run(
            [script, "--app", payload["slug"], "--registry", path, *args],
            cwd=ROOT, capture_output=True, text=True, env=merged, timeout=60,
        )
    finally:
        os.unlink(path)


class BuildTypeGatingTests(unittest.TestCase):
    def test_godot_lane_refuses_another_build_type(self):
        result = run(lane("godot"), app(build_type="unity"), "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not 'godot'", result.stderr)

    def test_unity_lane_refuses_another_build_type(self):
        result = run(lane("unity"), app(build_type="xcode", engine=""), "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not 'unity'", result.stderr)

    def test_flutter_lane_refuses_another_build_type(self):
        result = run(lane("flutter"), app(build_type="godot"), "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not 'flutter'", result.stderr)

    def test_godot_needs_fetched_source(self):
        result = run(lane("godot"), app(slug="no-such-app", build_type="godot"), "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("source not fetched", result.stderr)


class UnityGateTests(unittest.TestCase):
    def test_check_reports_every_missing_gate(self):
        result = run(lane("unity"), app(), "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("UNITY_LICENSE is not set", result.stdout)
        self.assertIn("no fetched Unity project", result.stdout)
        self.assertIn("UNITY LANE NOT READY", result.stdout)

    def test_credentials_do_not_make_an_unfetched_project_ready(self):
        env = {"UNITY_LICENSE": "x", "UNITY_EMAIL": "a@b.c", "UNITY_PASSWORD": "y"}
        result = run(lane("unity"), app(), "--check", env=env)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("UNITY_LICENSE is not set", result.stdout)
        self.assertIn("no fetched Unity project", result.stdout)

    def test_build_refuses_rather_than_pretending(self):
        # With credentials present but no project/disk headroom the gate stops
        # first; either way it refuses and says the lane is experimental.
        env = {"UNITY_LICENSE": "x", "UNITY_EMAIL": "a@b.c", "UNITY_PASSWORD": "y"}
        result = run(lane("unity"), app(), env=env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR (unity-lane):", result.stderr)
        self.assertIn("experimental", result.stderr)


if __name__ == "__main__":
    unittest.main()
