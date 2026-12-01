"""Tests for boone_ai: provider selection, the offline default and failure modes."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_ai as ai  # noqa: E402

REPORT = {
    "app": {
        "bundle_id": "com.example.demo",
        "version": "3.2.1",
        "minimum_version": "16.0",
    },
    "binaries": [
        {
            "path": "Payload/Demo.app/Demo",
            "cpu_names": ["arm64"],
            "architectures": [
                {"cpu": "arm64", "entitlements": {"keys": ["aps-environment"]}}
            ],
        }
    ],
    "frameworks": [{"path": "Payload/Demo.app/Frameworks/Kit.framework"}],
    "warnings": ["no embedded provisioning profile"],
    "conclusions": [],
}


class ProviderTests(unittest.TestCase):
    def test_default_is_local(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(ai.configured_provider(), "local")

    def test_unknown_provider_falls_back_to_local(self) -> None:
        self.assertEqual(ai.configured_provider({"ai_provider": "wat"}), "local")

    def test_explicit_provider_is_honoured(self) -> None:
        self.assertEqual(ai.configured_provider({"ai_provider": "ollama"}), "ollama")

    def test_local_explain_uses_report_facts(self) -> None:
        answer = ai.explain(REPORT, "what is it?", {"ai_provider": "local"})
        self.assertEqual(answer["provider"], "local")
        self.assertIsNone(answer["model"])
        self.assertIn("com.example.demo", answer["answer"])
        self.assertIn("3.2.1", answer["answer"])
        self.assertIn("arm64", answer["answer"])
        self.assertIn("aps-environment", answer["answer"])
        self.assertIn("no model was called", answer["answer"])
        self.assertIn("No language model", answer["note"])

    def test_openai_provider_without_key_fails_loudly(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ai.AIError):
                ai.explain(REPORT, "hi", {"ai_provider": "openai"})

    def test_ollama_transport_error_is_reported(self) -> None:
        with mock.patch.object(ai, "_post_json", side_effect=ai.AIError("unreachable")):
            with self.assertRaises(ai.AIError):
                ai.explain(REPORT, "hi", {"ai_provider": "ollama"})

    def test_status_lists_every_provider(self) -> None:
        status = ai.status({"ai_provider": "local"})
        self.assertEqual(status["provider"], "local")
        self.assertEqual(status["providers"], ["local", "ollama", "openai"])
        self.assertTrue(status["local_always_available"])

    def test_prompt_forbids_source_recovery_claims(self) -> None:
        prompt = ai._prompt(REPORT, "explain")
        self.assertIn("Do not claim the source", prompt)


if __name__ == "__main__":
    unittest.main()
