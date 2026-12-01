"""Reverse-proxy configs must allow the documented large-upload path."""

from __future__ import annotations

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ProxyLimitTests(unittest.TestCase):
    def test_nginx_streams_large_bodies(self) -> None:
        path = os.path.join(ROOT, "deploy", "nginx-boone.conf")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("client_max_body_size 2560m", text)
        self.assertIn("proxy_request_buffering off", text)
        self.assertIn("proxy_buffering off", text)
        self.assertIn("proxy_read_timeout 600s", text)
        self.assertIn("proxy_send_timeout 600s", text)
        self.assertIn("client_body_timeout 600s", text)

    def test_caddy_streams_large_bodies(self) -> None:
        path = os.path.join(ROOT, "deploy", "Caddyfile")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("max_size 2560MB", text)
        self.assertIn("flush_interval -1", text)
        self.assertIn("read_timeout 600s", text)
        self.assertIn("write_timeout 600s", text)

    def test_workspace_workflow_does_not_treat_false_as_truthy(self) -> None:
        path = os.path.join(ROOT, ".github", "workflows", "workspace-build.yml")
        if not os.path.isfile(path):
            self.skipTest(
                "workspace-build.yml is not in this checkout; publishing it needs a token with the workflow scope"
            )
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("inputs.build_signed == 'true'", text)
        self.assertNotIn("\n        if: inputs.build_signed\n", text)
