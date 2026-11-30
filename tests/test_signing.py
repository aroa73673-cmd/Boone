"""Tests for check-signing-secrets.sh (F10).

setup-signing.sh itself needs macOS security tooling, so it is covered by its
explicit guards and the real signed run; the presence checker is fully tested
here, including the prefix/fallback rules.
"""
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "check-signing-secrets.sh")

ALL = {
    "CERT_P12_BASE64": "x",
    "CERT_PASSWORD": "x",
    "PROVISIONING_PROFILE_BASE64": "x",
    "TEAM_ID": "x",
}
NAMES = list(ALL) + ["BETA_IOS_P12_BASE64", "BETA_IOS_P12_PASSWORD",
                     "BETA_IOS_MOBILEPROVISION_BASE64", "BETA_IOS_TEAM_ID",
                     "IOS_P12_BASE64", "IOS_P12_PASSWORD",
                     "IOS_MOBILEPROVISION_BASE64", "IOS_TEAM_ID",
                     "GITHUB_ACTIONS", "GITHUB_OUTPUT"]


def run(*args, env=None):
    clean = {key: value for key, value in os.environ.items() if key not in NAMES}
    if env:
        clean.update(env)
    return subprocess.run([SCRIPT, *args], cwd=ROOT, capture_output=True,
                          text=True, env=clean)


class PresenceTests(unittest.TestCase):
    def test_no_secrets_is_available_false_and_exit_zero(self):
        result = run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Signing material missing", result.stdout)

    def test_required_turns_missing_into_a_failure_naming_them(self):
        result = run("--required")
        self.assertEqual(result.returncode, 1)
        self.assertIn("a signed build was requested", result.stderr)
        self.assertIn("CERT_P12_BASE64", result.stderr)

    def test_repository_wide_secrets_are_enough(self):
        result = run(env=ALL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Signing material present", result.stdout)

    def test_prefixed_names_win_when_a_secret_set_is_named(self):
        prefixed = {
            "BETA_IOS_P12_BASE64": "x",
            "BETA_IOS_P12_PASSWORD": "x",
            "BETA_IOS_MOBILEPROVISION_BASE64": "x",
            "BETA_IOS_TEAM_ID": "x",
        }
        result = run("--secret-set", "beta", env=prefixed)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BETA_IOS_P12_BASE64", result.stdout)

    def test_prefixed_lookup_falls_back_to_repository_names(self):
        result = run("--secret-set", "beta", env=ALL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CERT_P12_BASE64", result.stdout)

    def test_partial_material_names_what_is_missing(self):
        result = run("--secret-set", "beta", env={"BETA_IOS_P12_BASE64": "x", "TEAM_ID": "x"})
        self.assertEqual(result.returncode, 0)
        self.assertIn("BETA_IOS_P12_PASSWORD", result.stdout)
        self.assertIn("BETA_IOS_MOBILEPROVISION_BASE64", result.stdout)

    def test_github_output_is_written(self):
        handle, path = tempfile.mkstemp()
        os.close(handle)
        try:
            result = run(env={"GITHUB_OUTPUT": path, **ALL})
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(path, encoding="utf-8") as source:
                self.assertIn("available=true", source.read())
        finally:
            os.unlink(path)

    def test_unknown_argument_is_a_usage_error(self):
        result = run("--bogus")
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
