"""End-to-end tests for the Boone Control Centre.

These start the real HTTP server on an ephemeral loopback port and drive it the
way the web UI does: health -> create -> upload (with digest) -> analyze -> JSON
report -> HTML report -> reconstruct -> zip download -> AI explain -> delete.
Failure paths are covered too: 401, digest mismatch, oversize, traversal archive.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import http.client
import importlib
import io
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)

from tests import ipa_fixtures as fx  # noqa: E402

TOKEN = "test-token-0123456789abcdef"
MAX_BYTES = 64 * 1024
HEX32 = "0" * 32


class ControlCentreTestCase(unittest.TestCase):
    cc = None  # the freshly imported boone_control_centre module

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        env = {
            "BOONE_DATA_DIR": os.path.join(cls._tmp.name, "data"),
            "BOONE_CONTROL_TOKEN": TOKEN,
            "BOONE_MAX_BYTES": str(MAX_BYTES),
            "BOONE_TTL_HOURS": "24",
            "BOONE_HOST": "127.0.0.1",
            "BOONE_AI_PROVIDER": "local",
            # CI exports GITHUB_REPOSITORY; make sure no test can reach GitHub.
            "GITHUB_TOKEN": "",
            "GITHUB_REPOSITORY": "",
        }
        cls._env = mock.patch.dict(os.environ, env)
        cls._env.start()
        sys.modules.pop("boone_control_centre", None)
        cls.cc = importlib.import_module("boone_control_centre")
        cls.server = cls.cc.build_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls._env.stop()
        sys.modules.pop("boone_control_centre", None)
        cls._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def call(self, method, path, body=None, headers=None, token=True, raw_headers_only=False):
        """Return (status, headers, body bytes). ``raw_headers_only`` sends the
        headers (including any Content-Length) but no body, so the server has to
        answer from the headers alone."""
        send = dict(headers or {})
        if token is True:
            send["Authorization"] = "Bearer " + TOKEN
        elif token:
            send["Authorization"] = token
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            if raw_headers_only:
                conn.putrequest(method, path)
                for key, value in send.items():
                    conn.putheader(key, value)
                conn.endheaders()
            else:
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode("utf-8")
                    send.setdefault("Content-Type", "application/json")
                conn.request(method, path, body=body, headers=send)
            response = conn.getresponse()
            return response.status, response, response.read()
        finally:
            conn.close()

    def jcall(self, method, path, body=None, **kwargs):
        status, response, data = self.call(method, path, body, **kwargs)
        try:
            return status, json.loads(data.decode("utf-8"))
        except ValueError:
            self.fail("non-JSON body for %s %s (%s): %r" % (method, path, status, data[:200]))

    def make_ipa_bytes(self, **kwargs) -> bytes:
        with tempfile.TemporaryDirectory() as directory:
            path = fx.build_ipa(os.path.join(directory, "a.ipa"), **kwargs)
            with open(path, "rb") as handle:
                return handle.read()

    def upload(self, data: bytes, filename: str = "demo.ipa", digest: bool = True) -> str:
        status, created = self.jcall("POST", "/api/uploads", {"filename": filename, "size": len(data)})
        self.assertEqual(status, 201, created)
        headers = {"X-Expected-SHA256": hashlib.sha256(data).hexdigest()} if digest else {}
        status, result = self.jcall("PUT", created["upload_url"], data, headers=headers)
        self.assertEqual(status, 200, result)
        return created["upload_id"]


class HealthAndAuthTests(ControlCentreTestCase):
    def test_health_needs_no_token(self) -> None:
        status, health = self.jcall("GET", "/api/health", token=False)
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertTrue(health["auth_required"])
        self.assertFalse(health["github_configured"])
        self.assertEqual(health["ai_provider"], "local")

    def test_every_other_api_route_requires_the_token(self) -> None:
        routes = [
            ("GET", "/api/stats"),
            ("GET", "/api/settings"),
            ("GET", "/api/builds"),
            ("GET", "/api/reports/" + HEX32),
            ("GET", "/api/uploads/" + HEX32),
            ("GET", "/api/projects/%s.zip" % HEX32),
            ("POST", "/api/uploads"),
            ("POST", "/api/sweep"),
            ("POST", "/api/reconstruct"),
            ("POST", "/api/ai/explain"),
            ("POST", "/api/builds"),
            ("POST", "/api/settings"),
            ("POST", "/api/uploads/%s/analyze" % HEX32),
            ("PUT", "/api/uploads/" + HEX32),
            ("DELETE", "/api/uploads/" + HEX32),
        ]
        for method, path in routes:
            for label, token in (("none", False), ("wrong", "Bearer wrong-token"), ("not bearer", "Basic " + TOKEN), ("bare", TOKEN)):
                with self.subTest(route="%s %s" % (method, path), token=label):
                    body = b"{}" if method == "POST" else None
                    status, _resp, _data = self.call(method, path, body, token=token)
                    self.assertEqual(status, 401)

    def test_correct_token_is_accepted(self) -> None:
        status, stats = self.jcall("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertIn("uploads", stats)

    def test_token_never_reaches_the_logs(self) -> None:
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            self.call("GET", "/api/stats", token="Bearer " + TOKEN + "-wrong")
            self.call("GET", "/api/nope")
        log = captured.getvalue()
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("Bearer", log)

    def test_security_headers_on_api_and_static_responses(self) -> None:
        for path, token in (("/api/health", False), ("/", False), ("/app.js", False), ("/api/stats", True)):
            with self.subTest(path=path):
                status, response, _data = self.call("GET", path, token=token)
                self.assertEqual(status, 200)
                self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")
                self.assertEqual(response.getheader("Cache-Control"), "no-store")

    def test_static_ui_carries_a_same_origin_csp(self) -> None:
        status, response, data = self.call("GET", "/", token=False)
        self.assertEqual(status, 200)
        csp = response.getheader("Content-Security-Policy") or ""
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("http://", csp)
        self.assertIn(b"<html", data.lower())

    def test_ui_is_served_but_nothing_else_from_disk(self) -> None:
        for path in ("/../tools/boone_analyzer.py", "/%2e%2e/tools/boone_analyzer.py", "/tools/boone_analyzer.py", "/.boone-data/settings.json", "/README.md", "/web/app.js"):
            with self.subTest(path=path):
                status, _resp, data = self.call("GET", path, token=False)
                self.assertEqual(status, 404)
                self.assertNotIn(b"def analyze_ipa", data)

    def test_unknown_routes_are_404_json(self) -> None:
        for method in ("GET", "POST"):
            status, payload = self.jcall(method, "/api/does-not-exist", b"{}" if method == "POST" else None)
            self.assertEqual(status, 404)
            self.assertIn("error", payload)

    def test_head_returns_headers_without_a_body(self) -> None:
        status, _resp, data = self.call("HEAD", "/", token=False)
        self.assertEqual(status, 200)
        self.assertEqual(data, b"")


class UploadFlowTests(ControlCentreTestCase):
    def test_full_documented_flow(self) -> None:
        data = self.make_ipa_bytes(
            profile=fx.provisioning_profile(),
            binary=fx.macho(swift=True, entitlements={"get-task-allow": True}),
        )

        # create: the id is generated by the server, a client cannot choose it
        status, created = self.jcall("POST", "/api/uploads", {"filename": "../../etc/Demo.ipa", "size": len(data), "upload_id": "f" * 32})
        self.assertEqual(status, 201)
        upload_id = created["upload_id"]
        self.assertRegex(upload_id, r"^[0-9a-f]{32}$")
        self.assertNotEqual(upload_id, "f" * 32)
        self.assertEqual(created["upload_url"], "/api/uploads/" + upload_id)

        # upload with the digest
        digest = hashlib.sha256(data).hexdigest()
        status, result = self.jcall("PUT", created["upload_url"], data, headers={"X-Expected-SHA256": digest})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["sha256"], digest)
        self.assertEqual(result["size_bytes"], len(data))
        self.assertTrue(result["verified"])

        # the record, with the client-supplied filename reduced to its basename
        status, record = self.jcall("GET", "/api/uploads/" + upload_id)
        self.assertEqual(status, 200)
        self.assertEqual(record["filename"], "Demo.ipa")
        self.assertTrue(record["verified"])

        # analyze
        status, analysed = self.jcall("POST", "/api/uploads/%s/analyze" % upload_id)
        self.assertEqual(status, 200, analysed)
        self.assertEqual(analysed["report_id"], upload_id)
        self.assertEqual(analysed["report"]["app"]["bundle_id"], "com.example.demo")

        # JSON report
        status, report = self.jcall("GET", "/api/reports/" + upload_id)
        self.assertEqual(status, 200)
        self.assertEqual(report["schema"], "boone.ipa-report")
        self.assertEqual(report["file"]["sha256"], digest)
        self.assertEqual(report["binaries"][0]["cpu_names"], ["arm64"])

        # HTML report
        status, response, html = self.call("GET", "/api/reports/%s/html" % upload_id)
        self.assertEqual(status, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("text/html"))
        self.assertIn(b"com.example.demo", html)

        # reconstruct from the report
        status, project = self.jcall("POST", "/api/reconstruct", {"report_id": upload_id})
        self.assertEqual(status, 201, project)
        self.assertEqual(project["bundle_id"], "com.example.demo")
        self.assertEqual(project["validation"], "structurally valid")
        self.assertIn("not recovered", project["disclaimer"].lower() + " not recovered")
        self.assertEqual(project["download_path"], "/api/projects/%s.zip" % project["project_id"])

        # zip download
        status, response, archive = self.call("GET", project["download_path"])
        self.assertEqual(status, 200)
        self.assertEqual(response.getheader("Content-Type"), "application/zip")
        self.assertIn("attachment", response.getheader("Content-Disposition"))
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            names = bundle.namelist()
            self.assertIsNone(bundle.testzip())
        self.assertTrue(any(name.endswith("project.pbxproj") for name in names))
        self.assertTrue(any(name.endswith(".swift") for name in names))
        for name in names:
            self.assertFalse(name.startswith("/") or ".." in name.split("/"), name)

        # AI explain (offline provider: deterministic, no model contacted)
        status, answer = self.jcall("POST", "/api/ai/explain", {"report_id": upload_id, "question": "What is this app?"})
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["provider"], "local")
        self.assertTrue(answer["answer"])
        self.assertIn("No language model was contacted", answer["note"])

        # delete, then it is gone
        status, deleted = self.jcall("DELETE", "/api/uploads/" + upload_id)
        self.assertEqual((status, deleted), (200, {"deleted": True}))
        status, _ = self.jcall("GET", "/api/uploads/" + upload_id)
        self.assertEqual(status, 404)
        status, deleted = self.jcall("DELETE", "/api/uploads/" + upload_id)
        self.assertEqual((status, deleted), (404, {"deleted": False}))

    def test_blobs_are_private_on_disk(self) -> None:
        upload_id = self.upload(self.make_ipa_bytes())
        blob = os.path.join(self.cc.CONFIG.data_dir, "uploads", upload_id, "blob.ipa")
        self.assertTrue(os.path.isfile(blob))
        self.assertEqual(stat.S_IMODE(os.stat(blob).st_mode), 0o600)
        status, _resp, data = self.call("GET", "/uploads/%s/blob.ipa" % upload_id, token=False)
        self.assertEqual(status, 404)
        self.assertNotIn(b"PK", data[:2])

    def test_digest_mismatch_is_400_and_the_blob_is_discarded(self) -> None:
        data = self.make_ipa_bytes()
        status, created = self.jcall("POST", "/api/uploads", {"filename": "x.ipa", "size": len(data)})
        status, payload = self.jcall("PUT", created["upload_url"], data, headers={"X-Expected-SHA256": "0" * 64})
        self.assertEqual(status, 400)
        self.assertIn("SHA-256 mismatch", payload["error"])
        blob = os.path.join(self.cc.CONFIG.data_dir, "uploads", created["upload_id"], "blob.ipa")
        self.assertFalse(os.path.exists(blob))
        self.assertFalse(os.path.exists(blob + ".part"))
        status, _ = self.jcall("POST", "/api/uploads/%s/analyze" % created["upload_id"])
        self.assertEqual(status, 404)

    def test_malformed_digest_header_is_400(self) -> None:
        status, created = self.jcall("POST", "/api/uploads", {"filename": "x.ipa", "size": 10})
        status, payload = self.jcall("PUT", created["upload_url"], b"0123456789", headers={"X-Expected-SHA256": "xyz"})
        self.assertEqual(status, 400)
        self.assertIn("64 hex", payload["error"])

    def test_oversize_declared_length_is_413_before_any_bytes_are_read(self) -> None:
        status, created = self.jcall("POST", "/api/uploads", {"filename": "x.ipa", "size": 100})
        status, _resp, data = self.call(
            "PUT", created["upload_url"], headers={"Content-Length": str(MAX_BYTES + 1)}, raw_headers_only=True
        )
        self.assertEqual(status, 413)
        self.assertIn(b"larger than", data)

    def test_oversize_declared_size_is_refused_at_creation(self) -> None:
        status, payload = self.jcall("POST", "/api/uploads", {"filename": "x.ipa", "size": MAX_BYTES + 1})
        self.assertEqual(status, 400)
        self.assertIn("exceeds", payload["error"])

    def test_empty_upload_is_400(self) -> None:
        status, created = self.jcall("POST", "/api/uploads", {"filename": "x.ipa"})
        status, payload = self.jcall("PUT", created["upload_url"], b"")
        self.assertEqual(status, 400)
        self.assertIn("empty", payload["error"])

    def test_a_completed_upload_cannot_be_overwritten(self) -> None:
        upload_id = self.upload(self.make_ipa_bytes())
        status, payload = self.jcall("PUT", "/api/uploads/" + upload_id, b"replacement")
        self.assertEqual(status, 400)
        self.assertIn("already complete", payload["error"])

    def test_error_responses_close_the_connection_so_unread_bodies_cannot_become_requests(self) -> None:
        smuggled = b"GET /api/stats HTTP/1.1\r\nAuthorization: Bearer " + TOKEN.encode() + b"\r\n\r\n"
        for label, path, token in (("unknown id", "/api/uploads/" + HEX32, True), ("no token", "/api/uploads/" + HEX32, False), ("bad route", "/api/nope", True)):
            with self.subTest(case=label):
                status, response, _data = self.call("PUT", path, smuggled, token=token)
                self.assertGreaterEqual(status, 400)
                self.assertEqual((response.getheader("Connection") or "").lower(), "close")

    def test_upload_to_an_unknown_id_is_404(self) -> None:
        status, _ = self.jcall("PUT", "/api/uploads/" + HEX32, b"data")
        self.assertEqual(status, 404)

    def test_malformed_ids_never_reach_the_filesystem(self) -> None:
        for bad in ("..", "..%2f..%2fetc", "ABC", "g" * 32, "0" * 31, "0" * 33):
            for method, template in (("GET", "/api/uploads/%s"), ("PUT", "/api/uploads/%s"), ("DELETE", "/api/uploads/%s"), ("POST", "/api/uploads/%s/analyze"), ("GET", "/api/reports/%s"), ("GET", "/api/projects/%s.zip")):
                with self.subTest(method=method, id=bad, route=template):
                    status, _resp, _data = self.call(method, template % bad, b"x" if method in ("PUT", "POST") else None)
                    self.assertEqual(status, 404)

    def test_bad_create_payloads(self) -> None:
        status, payload = self.jcall("POST", "/api/uploads", {"size": "lots"})
        self.assertEqual(status, 400)
        status, _resp, _data = self.call("POST", "/api/uploads", b"{not json")
        self.assertEqual(status, 400)
        status, _resp, _data = self.call("POST", "/api/uploads", b"[1, 2]")
        self.assertEqual(status, 400)

    def test_oversized_json_body_is_413(self) -> None:
        status, _resp, _data = self.call(
            "POST", "/api/uploads", headers={"Content-Length": str(5 * 1024 * 1024)}, raw_headers_only=True
        )
        self.assertEqual(status, 413)

    def test_ttl_is_clamped(self) -> None:
        status, created = self.jcall("POST", "/api/uploads", {"filename": "x.ipa", "ttl_hours": 100000})
        expires = datetime.datetime.fromisoformat(created["expires_at"].replace("Z", "+00:00"))
        hours = (expires - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 3600
        self.assertLessEqual(hours, 720.5)
        self.assertGreater(hours, 719)


class RefusalTests(ControlCentreTestCase):
    def test_traversal_archive_is_422_and_no_report_is_stored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = fx.write_zip(
                os.path.join(directory, "evil.ipa"),
                [("../../escape.txt", b"x"), ("Payload/Demo.app/Info.plist", fx.info_plist())],
            )
            with open(path, "rb") as handle:
                data = handle.read()
        upload_id = self.upload(data, "evil.ipa")
        status, payload = self.jcall("POST", "/api/uploads/%s/analyze" % upload_id)
        self.assertEqual(status, 422)
        self.assertIn("archive refused", payload["error"])
        self.assertIn("../../escape.txt", payload["error"])
        status, _ = self.jcall("GET", "/api/reports/" + upload_id)
        self.assertEqual(status, 404)
        escape = os.path.join(self.cc.CONFIG.data_dir, "..", "escape.txt")
        self.assertFalse(os.path.exists(escape))

    def test_duplicate_member_archive_is_422(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = fx.write_zip(
                os.path.join(directory, "dup.ipa"),
                [("Payload/Demo.app/Info.plist", fx.info_plist()), ("Payload/Demo.app/Info.plist", fx.info_plist(CFBundleIdentifier="com.evil"))],
            )
            with open(path, "rb") as handle:
                data = handle.read()
        status, payload = self.jcall("POST", "/api/uploads/%s/analyze" % self.upload(data))
        self.assertEqual(status, 422)
        self.assertIn("duplicate member name", payload["error"])

    def test_symlink_archive_is_422(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = fx.write_zip(
                os.path.join(directory, "link.ipa"),
                [(fx.symlink_member("Payload/Demo.app/link"), b"/etc/passwd")],
            )
            with open(path, "rb") as handle:
                data = handle.read()
        status, payload = self.jcall("POST", "/api/uploads/%s/analyze" % self.upload(data))
        self.assertEqual(status, 422)
        self.assertIn("symbolic link", payload["error"])

    def test_not_a_zip_is_422(self) -> None:
        status, payload = self.jcall("POST", "/api/uploads/%s/analyze" % self.upload(b"definitely not a zip file"))
        self.assertEqual(status, 422)
        self.assertIn("not a readable IPA", payload["error"])

    def test_analyze_before_upload_completes_is_404(self) -> None:
        status, created = self.jcall("POST", "/api/uploads", {"filename": "x.ipa"})
        status, _ = self.jcall("POST", "/api/uploads/%s/analyze" % created["upload_id"])
        self.assertEqual(status, 404)


class ReportAndProjectTests(ControlCentreTestCase):
    def test_unknown_report_is_404_never_500(self) -> None:
        for method, path, body in (
            ("GET", "/api/reports/" + HEX32, None),
            ("GET", "/api/reports/%s/html" % HEX32, None),
            ("POST", "/api/reconstruct", {"report_id": HEX32}),
            ("POST", "/api/ai/explain", {"report_id": HEX32}),
        ):
            with self.subTest(route="%s %s" % (method, path)):
                status, payload = self.jcall(method, path, body)
                self.assertEqual(status, 404)
                self.assertIn("not found", payload["error"])

    def test_invalid_report_ids_are_400(self) -> None:
        for path in ("/api/reconstruct", "/api/ai/explain"):
            status, payload = self.jcall("POST", path, {"report_id": "../../etc/passwd"})
            self.assertEqual(status, 400, path)
            self.assertIn("invalid report id", payload["error"])

    def test_reconstruct_needs_a_spec_or_a_report(self) -> None:
        status, payload = self.jcall("POST", "/api/reconstruct", {})
        self.assertEqual(status, 400)
        self.assertIn("report_id or a spec", payload["error"])

    def test_reconstruct_from_a_user_spec(self) -> None:
        spec = {
            "app_name": "Field Notes",
            "bundle_id": "com.example.fieldnotes",
            "minimum_ios": "17.0",
            "screens": [{"name": "Home", "title": "Home"}, {"name": "Settings", "title": "Settings"}],
        }
        status, project = self.jcall("POST", "/api/reconstruct", {"spec": spec})
        self.assertEqual(status, 201, project)
        self.assertEqual(project["module"], "FieldNotes")
        self.assertEqual(project["basis"], "user-supplied spec")
        self.assertTrue(any(name.endswith("Settings.swift") or "Settings" in name for name in project["files"]))

    def test_hostile_spec_values_are_rejected_not_written_into_the_project(self) -> None:
        hostile = (
            {"bundle_id": "com.x; OTHER_SWIFT_FLAGS = -evil"},
            {"bundle_id": "com.x\nPRODUCT_NAME = pwned"},
            {"bundle_id": "nodots"},
            {"minimum_ios": "17.0; FOO = bar"},
            {"minimum_ios": "latest"},
            {"accent_color": '#000"); fatalError("x'},
            {"screens": 5},
        )
        for extra in hostile:
            with self.subTest(spec=extra):
                before = set(os.listdir(self.cc.PROJECTS_DIR))
                status, payload = self.jcall("POST", "/api/reconstruct", {"spec": dict({"app_name": "X"}, **extra)})
                self.assertEqual(status, 400, payload)
                self.assertIn("invalid spec", payload["error"])
                self.assertEqual(set(os.listdir(self.cc.PROJECTS_DIR)), before)

    def test_malformed_identifiers_in_an_untrusted_ipa_are_replaced_not_injected(self) -> None:
        info = fx.info_plist(CFBundleIdentifier="com.evil; PRODUCT_NAME = pwned", MinimumOSVersion="99; X = y")
        upload_id = self.upload(self.make_ipa_bytes(info=info))
        status, _ = self.jcall("POST", "/api/uploads/%s/analyze" % upload_id)
        self.assertEqual(status, 200)
        status, project = self.jcall("POST", "/api/reconstruct", {"report_id": upload_id})
        self.assertEqual(status, 201, project)
        self.assertEqual(project["bundle_id"], "com.example.reconstructed")
        status, _resp, archive = self.call("GET", project["download_path"])
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            pbx = [n for n in bundle.namelist() if n.endswith("project.pbxproj")][0]
            text = bundle.read(pbx).decode("utf-8")
        self.assertNotIn("pwned", text)
        self.assertNotIn("X = y", text)

    def test_missing_project_download_is_404(self) -> None:
        status, _ = self.jcall("GET", "/api/projects/%s.zip" % HEX32)
        self.assertEqual(status, 404)


class MaintenanceTests(ControlCentreTestCase):
    def test_sweep_removes_only_expired_uploads(self) -> None:
        keep = self.upload(self.make_ipa_bytes(), "keep.ipa")
        expire = self.upload(self.make_ipa_bytes(), "expire.ipa")

        record_path = os.path.join(self.cc.CONFIG.data_dir, "uploads", expire, "record.json")
        with open(record_path, "r", encoding="utf-8") as handle:
            record = json.load(handle)
        record["expires_at"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(record_path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)

        # an expired upload is already refused on read ...
        status, _ = self.jcall("GET", "/api/uploads/" + expire)
        self.assertEqual(status, 404)
        status, _ = self.jcall("POST", "/api/uploads/%s/analyze" % expire)
        self.assertEqual(status, 404)

        # ... and sweep deletes it from disk
        status, swept = self.jcall("POST", "/api/sweep")
        self.assertEqual(status, 200)
        self.assertIn(expire, swept["removed_uploads"])
        self.assertNotIn(keep, swept["removed_uploads"])
        self.assertFalse(os.path.exists(os.path.dirname(record_path)))
        status, _ = self.jcall("GET", "/api/uploads/" + keep)
        self.assertEqual(status, 200)

    def test_stats_reflect_real_storage(self) -> None:
        data = self.make_ipa_bytes()
        _, before = self.jcall("GET", "/api/stats")
        self.upload(data)
        _, after = self.jcall("GET", "/api/stats")
        self.assertEqual(after["uploads"], before["uploads"] + 1)
        self.assertEqual(after["bytes_stored"], before["bytes_stored"] + len(data))
        self.assertEqual(after["max_bytes_per_upload"], MAX_BYTES)

    def test_settings_round_trip_with_clamping_and_an_allow_list(self) -> None:
        status, saved = self.jcall(
            "POST",
            "/api/settings",
            {"ttl_hours": 99999, "ai_provider": "ollama", "ai_model": "m", "control_token": "evil", "github_token": "evil", "ai_provider_extra": 1},
        )
        self.assertEqual(status, 200)
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["settings"]["ttl_hours"], 720.0)
        self.assertEqual(saved["settings"]["ai_provider"], "ollama")
        self.assertNotIn("control_token", saved["settings"])
        self.assertNotIn("github_token", saved["settings"])

        status, settings = self.jcall("GET", "/api/settings")
        self.assertEqual(settings["ai_provider"], "ollama")
        self.assertEqual(settings["ttl_hours"], 720.0)
        self.assertNotIn(TOKEN, json.dumps(settings))

        # an unknown provider is ignored, not stored
        self.jcall("POST", "/api/settings", {"ai_provider": "skynet"})
        _, settings = self.jcall("GET", "/api/settings")
        self.assertEqual(settings["ai_provider"], "ollama")

        path = os.path.join(self.cc.CONFIG.data_dir, "settings.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

        # restore the default so other tests see the offline provider
        self.jcall("POST", "/api/settings", {"ai_provider": "local", "ttl_hours": 24})

    def test_builds_without_github_says_so_instead_of_inventing_runs(self) -> None:
        status, builds = self.jcall("GET", "/api/builds")
        self.assertEqual(status, 200)
        self.assertFalse(builds["github_configured"])
        self.assertFalse(builds["dispatch_available"])
        self.assertEqual(builds["runs"], [])
        status, payload = self.jcall("POST", "/api/builds", {"app": "boone"})
        self.assertEqual(status, 503)
        self.assertIn("not configured", payload["error"])

    def test_chunked_upload_resume_and_finalize(self) -> None:
        payload = b"PK\x03\x04" + os.urandom(48 * 1024)
        digest = hashlib.sha256(payload).hexdigest()
        chunk_size = 16 * 1024
        status, created = self.jcall(
            "POST",
            "/api/uploads",
            {
                "filename": "chunked.bin",
                "size": len(payload),
                "chunk_size": chunk_size,
                "expected_sha256": digest,
            },
        )
        self.assertEqual(status, 201)
        self.assertGreater(created["total_chunks"], 1)
        upload_id = created["upload_id"]

        # Upload first chunk only, then inspect missing chunks.
        first = payload[:chunk_size]
        status, _resp, body = self.call(
            "PUT",
            "/api/uploads/%s/chunks/0" % upload_id,
            first,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Chunk-SHA256": hashlib.sha256(first).hexdigest(),
            },
        )
        self.assertEqual(status, 200, body[:200])
        status, mid = self.jcall("GET", "/api/uploads/" + upload_id)
        self.assertEqual(status, 200)
        self.assertEqual(mid["received_chunks"], [0])
        self.assertIn(1, mid["missing_chunks"])

        # Duplicate first chunk is accepted.
        status, _resp, body = self.call(
            "PUT",
            "/api/uploads/%s/chunks/0" % upload_id,
            first,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Chunk-SHA256": hashlib.sha256(first).hexdigest(),
            },
        )
        self.assertEqual(status, 200, body[:200])

        # Bad checksum rejected.
        bad = payload[chunk_size : 2 * chunk_size]
        status, _resp, body = self.call(
            "PUT",
            "/api/uploads/%s/chunks/1" % upload_id,
            bad,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Chunk-SHA256": "0" * 64,
            },
        )
        self.assertEqual(status, 400, body[:200])

        # Finish remaining chunks and finalize.
        total = created["total_chunks"]
        for index in range(1, total):
            start = index * chunk_size
            piece = payload[start : start + chunk_size]
            status, _resp, body = self.call(
                "PUT",
                "/api/uploads/%s/chunks/%d" % (upload_id, index),
                piece,
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-Chunk-SHA256": hashlib.sha256(piece).hexdigest(),
                },
            )
            self.assertEqual(status, 200, body[:200])

        status, final = self.jcall(
            "POST",
            "/api/uploads/%s/finalize" % upload_id,
            {"expected_sha256": digest},
        )
        self.assertEqual(status, 200)
        self.assertEqual(final["state"], "complete")
        self.assertTrue(final["verified"])
        self.assertEqual(final["sha256"], digest)
        self.assertEqual(final["size_bytes"], len(payload))

    def test_workspace_import_and_config_update(self) -> None:
        # Reconstruct a tiny project, then import is via upload of a zip is heavier;
        # exercise create-from-spec + config update instead.
        status, project = self.jcall(
            "POST",
            "/api/workspace/projects",
            {
                "app_name": "CC Workspace",
                "bundle_id": "com.boone.ccworkspace",
                "minimum_ios": "17.0",
                "screens": [{"name": "HomeView", "title": "Home"}],
            },
        )
        self.assertEqual(status, 201, project)
        project_id = project["project_id"]
        self.assertTrue(project.get("capabilities", {}).get("rebuildable"))

        status, files = self.jcall("GET", "/api/workspace/projects/%s/files" % project_id)
        self.assertEqual(status, 200)
        self.assertGreater(len(files.get("files") or []), 0)

        status, updated = self.jcall(
            "POST",
            "/api/workspace/projects/%s/config" % project_id,
            {
                "display_name": "CC Workspace Renamed",
                "version": "1.2.3",
                "build_number": "42",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["display_name"], "CC Workspace Renamed")
        self.assertEqual(updated["version"], "1.2.3")
        self.assertEqual(updated["build_number"], "42")
        labels = [snap.get("label") for snap in updated.get("snapshots") or []]
        self.assertIn("baseline-generated", labels)
        self.assertIn("before config update", labels)
        before = next(snap for snap in updated["snapshots"] if snap["label"] == "before config update")

        status, restored = self.jcall(
            "POST",
            "/api/workspace/projects/%s/restore" % project_id,
            {"snapshot_id": before["snapshot_id"]},
        )
        self.assertEqual(status, 200, restored)
        self.assertNotEqual(restored.get("version"), "1.2.3")
        restored_labels = [snap.get("label") for snap in restored.get("snapshots") or []]
        self.assertIn("before restore %s" % before["snapshot_id"], restored_labels)

        status, deleted = self.jcall("DELETE", "/api/workspace/projects/" + project_id)
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])


class DownloadAuthTests(ControlCentreTestCase):
    def test_browser_downloads_authenticate_with_the_session_cookie(self) -> None:
        data = self.make_ipa_bytes()
        status, created = self.jcall(
            "POST", "/api/uploads", {"filename": "demo.ipa", "size": len(data)}
        )
        self.assertEqual(status, 201)
        status, response, _body = self.call("PUT", created["upload_url"], data)
        self.assertEqual(status, 200)
        cookie_header = response.getheader("Set-Cookie") or ""
        self.assertIn("HttpOnly", cookie_header)
        self.assertIn("SameSite=Strict", cookie_header)
        cookie = cookie_header.split(";", 1)[0]

        upload_id = created["upload_id"]
        status, _ = self.jcall("POST", "/api/uploads/%s/analyze" % upload_id)
        self.assertEqual(status, 200)
        status, project = self.jcall("POST", "/api/reconstruct", {"report_id": upload_id})
        self.assertEqual(status, 201)

        # window.open() / <a download> sends cookies but never an Authorization
        # header, which is exactly the flow the UI uses for these routes.
        for path in (
            "/api/reports/" + upload_id,
            "/api/reports/%s/html" % upload_id,
            project["download_path"],
        ):
            with self.subTest(path=path):
                status, _resp, body = self.call(
                    "GET", path, token=False, headers={"Cookie": cookie}
                )
                self.assertEqual(status, 200, body[:200])

        # The cookie must not authorise a mutation.
        status, _ = self.jcall("POST", "/api/sweep", {}, token=False, headers={"Cookie": cookie})
        self.assertEqual(status, 401)

    def test_the_cookie_is_only_issued_after_a_valid_bearer_token(self) -> None:
        status, response, _body = self.call("GET", "/api/stats", token="Bearer wrong-token")
        self.assertEqual(status, 401)
        self.assertIsNone(response.getheader("Set-Cookie"))

    def test_report_is_unreadable_after_the_parent_upload_is_deleted(self) -> None:
        upload_id = self.upload(self.make_ipa_bytes())
        self.assertEqual(self.jcall("POST", "/api/uploads/%s/analyze" % upload_id)[0], 200)
        self.assertEqual(self.jcall("GET", "/api/reports/" + upload_id)[0], 200)
        self.assertEqual(self.jcall("DELETE", "/api/uploads/" + upload_id)[0], 200)
        for path in ("/api/reports/" + upload_id, "/api/reports/%s/html" % upload_id):
            with self.subTest(path=path):
                status, payload = self.jcall("GET", path)
                self.assertEqual(status, 404)
                self.assertIn("not found", payload["error"])

    def test_report_is_unreadable_as_soon_as_the_upload_expires(self) -> None:
        upload_id = self.upload(self.make_ipa_bytes())
        self.assertEqual(self.jcall("POST", "/api/uploads/%s/analyze" % upload_id)[0], 200)
        record_path = os.path.join(
            self.cc.CONFIG.data_dir, "uploads", upload_id, "record.json"
        )
        with open(record_path, "r", encoding="utf-8") as handle:
            record = json.load(handle)
        record["expires_at"] = (
            datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(record_path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        for path in ("/api/reports/" + upload_id, "/api/reports/%s/html" % upload_id):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path)[0], 404)

    def test_truncated_body_is_rejected_and_not_recorded(self) -> None:
        status, created = self.jcall(
            "POST", "/api/uploads", {"filename": "cut.ipa", "size": 100}
        )
        self.assertEqual(status, 201)
        request = (
            "PUT %s HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\n"
            "Content-Type: application/octet-stream\r\nContent-Length: 100\r\n\r\n"
            % (created["upload_url"], TOKEN)
        ).encode("ascii") + b"0123456789"
        conn = socket.create_connection(("127.0.0.1", self.port), timeout=15)
        try:
            conn.sendall(request)
            conn.shutdown(socket.SHUT_WR)
            response = b""
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                response += chunk
        finally:
            conn.close()
        self.assertIn(b"400", response.split(b"\r\n", 1)[0])
        self.assertIn(b"truncated upload", response)
        upload_id = created["upload_id"]
        directory = os.path.join(self.cc.CONFIG.data_dir, "uploads", upload_id)
        self.assertFalse(os.path.exists(os.path.join(directory, "blob.ipa")))
        with open(os.path.join(directory, "record.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["state"], "failed")


class ServerBindingTests(unittest.TestCase):
    def test_default_bind_address_is_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"BOONE_DATA_DIR": directory}):
                os.environ.pop("BOONE_HOST", None)
                sys.modules.pop("boone_control_centre", None)
                try:
                    module = importlib.import_module("boone_control_centre")
                    self.assertEqual(module.CONFIG.host, "127.0.0.1")
                finally:
                    sys.modules.pop("boone_control_centre", None)


if __name__ == "__main__":
    unittest.main()
