#!/usr/bin/env python3
"""Boone Control Centre - a small, dependency-free server for the mobile UI.

Design rules:

* The UI never invents a result. Every button maps to a route here, and a route
  either does the work or returns an explicit error.
* Uploaded IPAs live in a private data directory with ``0o600`` permissions.
  They are never placed in the repository, never served at a public path, and
  are deleted when their lifetime ends.
* Optional bearer-token authentication (``BOONE_CONTROL_TOKEN``). When the
  token is set every ``/api`` route except ``/api/health`` requires it.
* GitHub integration is optional. Without ``GITHUB_TOKEN`` the build routes
  return ``configured: false`` rather than simulating a run.

Run: ``python3 tools/boone_control_centre.py --port 8787``
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Iterator, Optional

TOOL_VERSION = "1.0.0"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
WEB_DIR = os.path.join(REPO_ROOT, "web")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import boone_ai  # noqa: E402
import boone_analyzer  # noqa: E402
import boone_reconstruct  # noqa: E402
import boone_storage  # noqa: E402

MIB = 1024 * 1024
DEFAULT_MAX_BYTES = 500 * MIB
UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
PROJECT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
GITHUB_API = "https://api.github.com"
# A browser download opened with window.open() or <a download> cannot attach an
# Authorization header, so a bearer-authenticated request also sets this
# HttpOnly, SameSite=Strict cookie. GET/HEAD accept it; mutations still require
# the header, which keeps CSRF out even if a browser sends the cookie.
SESSION_COOKIE = "boone_token"


class Config:
    def __init__(self) -> None:
        self.host = os.environ.get("BOONE_HOST", "127.0.0.1")
        self.port = int(os.environ.get("BOONE_PORT", "8787"))
        self.data_dir = os.environ.get(
            "BOONE_DATA_DIR", os.path.join(REPO_ROOT, ".boone-data")
        )
        self.token = os.environ.get("BOONE_CONTROL_TOKEN", "")
        self.max_bytes = int(os.environ.get("BOONE_MAX_BYTES", str(DEFAULT_MAX_BYTES)))
        self.ttl_hours = float(os.environ.get("BOONE_TTL_HOURS", "24"))
        self.github_token = os.environ.get("GITHUB_TOKEN", "")
        self.github_repository = os.environ.get("GITHUB_REPOSITORY", "")
        self.workflow_file = os.environ.get("BOONE_WORKFLOW", "ios-build.yml")
        self.settings_path = os.path.join(self.data_dir, "settings.json")

    # -- persisted, non-secret settings -----------------------------------
    def settings(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if os.path.isfile(self.settings_path):
            try:
                with open(self.settings_path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
            except (OSError, ValueError):
                payload = {}
        payload.setdefault("ai_provider", boone_ai.configured_provider())
        payload.setdefault("ai_model", os.environ.get("BOONE_AI_MODEL", ""))
        payload.setdefault("ollama_host", os.environ.get("OLLAMA_HOST", ""))
        payload.setdefault("ttl_hours", self.ttl_hours)
        return payload

    def save_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {"ai_provider", "ai_model", "ollama_host", "ttl_hours"}
        payload = self.settings()
        for key, value in updates.items():
            if key not in allowed:
                continue
            if key == "ttl_hours":
                try:
                    value = max(1.0, min(720.0, float(value)))
                except (TypeError, ValueError):
                    continue
            if key == "ai_provider" and value not in boone_ai.PROVIDERS:
                continue
            payload[key] = value
        os.makedirs(self.data_dir, exist_ok=True)
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.chmod(self.settings_path, 0o600)
        return payload


CONFIG = Config()
STORE = boone_storage.UploadStore(
    CONFIG.data_dir,
    max_bytes=CONFIG.max_bytes,
    ttl_seconds=int(CONFIG.ttl_hours * 3600),
)
PROJECTS_DIR = os.path.join(CONFIG.data_dir, "projects")
LOCK = threading.Lock()
GENERATED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Problem(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# --------------------------------------------------------------- GitHub API


def _github_request(path: str, method: str = "GET", payload: Optional[dict] = None) -> Any:
    if not CONFIG.github_token or not CONFIG.github_repository:
        raise Problem(503, "GitHub is not configured on this server")
    url = GITHUB_API + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("Authorization", "Bearer " + CONFIG.github_token)
    request.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:400]
        raise Problem(502, "GitHub returned HTTP %s: %s" % (error.code, detail)) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise Problem(502, "GitHub unreachable: %s" % error) from error


def list_runs() -> Dict[str, Any]:
    if not CONFIG.github_token or not CONFIG.github_repository:
        return {
            "github_configured": False,
            "dispatch_available": False,
            "runs": [],
            "repository": None,
        }
    repo = CONFIG.github_repository
    payload = _github_request("/repos/%s/actions/runs?per_page=8" % repo)
    runs = []
    for run in (payload.get("workflow_runs") or [])[:8]:
        entry = {
            "id": run.get("id"),
            "name": run.get("name"),
            "run_number": run.get("run_number"),
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "created_at": run.get("created_at"),
            "html_url": run.get("html_url"),
            "artifacts": [],
        }
        try:
            artifacts = _github_request(
                "/repos/%s/actions/runs/%s/artifacts" % (repo, run.get("id"))
            )
            for artifact in (artifacts.get("artifacts") or [])[:5]:
                entry["artifacts"].append(
                    {
                        "name": artifact.get("name"),
                        "size_in_bytes": artifact.get("size_in_bytes"),
                        "expires_at": artifact.get("expires_at"),
                        "archive_download_url": artifact.get("archive_download_url"),
                    }
                )
        except Problem:
            pass
        runs.append(entry)
    return {
        "github_configured": True,
        "dispatch_available": True,
        "repository": repo,
        "runs": runs,
    }


def dispatch_build(inputs: Dict[str, Any]) -> Dict[str, Any]:
    if not CONFIG.github_token or not CONFIG.github_repository:
        raise Problem(503, "GitHub is not configured on this server")
    ref = os.environ.get("BOONE_WORKFLOW_REF", "main")
    allowed_inputs = {
        "app",
        "lane",
        "build_unsigned",
        "build_signed",
        "run_tests",
        "notes",
    }
    clean = {key: value for key, value in inputs.items() if key in allowed_inputs}
    _github_request(
        "/repos/%s/actions/workflows/%s/dispatches"
        % (CONFIG.github_repository, CONFIG.workflow_file),
        method="POST",
        payload={"ref": ref, "inputs": clean},
    )
    return {
        "dispatched": True,
        "repository": CONFIG.github_repository,
        "workflow": CONFIG.workflow_file,
        "ref": ref,
        "inputs": clean,
        "message": "Workflow dispatch accepted by GitHub.",
    }


# ------------------------------------------------------------------ projects


def load_report_or_404(report_id: str) -> Dict[str, Any]:
    """STORE.load_report raises for a missing or expired report; a client asking
    for one that does not exist must see 404, never a 500."""
    try:
        report = STORE.load_report(report_id)
    except boone_storage.StorageError as error:
        raise Problem(404, "report not found or expired") from error
    if not report:
        raise Problem(404, "report not found or expired")
    return report


def _project_dir(project_id: str) -> str:
    return os.path.join(PROJECTS_DIR, project_id)


def generate_project(spec_payload: Optional[dict], report_id: Optional[str]) -> Dict[str, Any]:
    if spec_payload:
        try:
            spec = boone_reconstruct.spec_from_dict(spec_payload)
        except (KeyError, TypeError, ValueError) as error:
            raise Problem(400, "invalid spec: %s" % error) from error
        basis = "user-supplied spec"
    elif report_id:
        if not UPLOAD_ID_RE.match(report_id):
            raise Problem(400, "invalid report id")
        report = load_report_or_404(report_id)
        spec = boone_reconstruct.spec_from_report(report)
        basis = "analyzer report %s" % report_id
    else:
        raise Problem(400, "provide a report_id or a spec")

    project_id = os.urandom(16).hex()
    target = _project_dir(project_id)
    os.makedirs(target, mode=0o700, exist_ok=True)
    manifest = boone_reconstruct.generate(spec, target)
    problems = boone_reconstruct.validate_project(target)
    if problems:
        shutil.rmtree(target, ignore_errors=True)
        raise Problem(500, "generated project failed validation: %s" % "; ".join(problems))

    archive = os.path.join(PROJECTS_DIR, project_id + ".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for root, _dirs, files in os.walk(target):
            for name in files:
                full = os.path.join(root, name)
                bundle.write(full, os.path.relpath(full, target))
    os.chmod(archive, 0o600)

    return {
        "project_id": project_id,
        "module": manifest["module"],
        "bundle_id": manifest["bundle_id"],
        "files": manifest["files"],
        "basis": basis,
        "validation": "structurally valid",
        "disclaimer": manifest["disclaimer"],
        "download_path": "/api/projects/%s.zip" % project_id,
    }


# ------------------------------------------------------------------- routes


def route_health() -> Dict[str, Any]:
    settings = CONFIG.settings()
    return {
        "ok": True,
        "version": TOOL_VERSION,
        "analyzer_version": getattr(boone_analyzer, "TOOL_VERSION", "unknown"),
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "github_configured": bool(CONFIG.github_token and CONFIG.github_repository),
        "ai_provider": boone_ai.configured_provider(settings),
        "auth_required": bool(CONFIG.token),
    }


def route_stats() -> Dict[str, Any]:
    stats = STORE.stats()
    stats.setdefault("max_bytes_per_upload", CONFIG.max_bytes)
    stats.setdefault("ttl_seconds", int(CONFIG.ttl_hours * 3600))
    return stats


def route_settings() -> Dict[str, Any]:
    settings = CONFIG.settings()
    return {
        "repository": CONFIG.github_repository or None,
        "github_configured": bool(CONFIG.github_token and CONFIG.github_repository),
        "auth_required": bool(CONFIG.token),
        "ttl_hours": settings.get("ttl_hours", CONFIG.ttl_hours),
        "max_bytes": CONFIG.max_bytes,
        "ai_provider": boone_ai.configured_provider(settings),
        "ai_model": settings.get("ai_model") or "",
        "ollama_host": settings.get("ollama_host") or "",
    }


def route_create_upload(payload: Dict[str, Any]) -> Dict[str, Any]:
    filename = str(payload.get("filename") or "upload.ipa")
    size = payload.get("size")
    try:
        size = int(size) if size is not None else 0
    except (TypeError, ValueError):
        raise Problem(400, "size must be an integer")
    ttl_hours = payload.get("ttl_hours")
    ttl_seconds = None
    if ttl_hours is not None:
        try:
            ttl_seconds = int(max(1.0, min(720.0, float(ttl_hours))) * 3600)
        except (TypeError, ValueError):
            ttl_seconds = None
    record = STORE.create(
        filename=filename, declared_size=size if size > 0 else None, ttl_seconds=ttl_seconds
    )
    return {
        "upload_id": record.upload_id,
        "upload_url": "/api/uploads/%s" % record.upload_id,
        "expires_at": record.expires_at,
        "max_bytes": CONFIG.max_bytes,
    }


def route_receive_upload(upload_id: str, stream: Iterator[bytes], expected: str) -> Dict[str, Any]:
    try:
        record = STORE.write_stream(upload_id, stream, expected_sha256=expected or None)
    except boone_storage.UploadNotFound as error:
        raise Problem(404, str(error)) from error
    except boone_storage.UploadRejected as error:
        raise Problem(400, str(error)) from error
    return {
        "upload_id": record.upload_id,
        "sha256": record.sha256,
        "size_bytes": record.size_bytes,
        "verified": record.verified,
        "expires_at": record.expires_at,
    }


def route_analyze(upload_id: str) -> Dict[str, Any]:
    if not UPLOAD_ID_RE.match(upload_id):
        raise Problem(400, "invalid upload id")
    try:
        path = STORE.blob_path(upload_id)
    except (boone_storage.UploadNotFound, boone_storage.UploadRejected) as error:
        raise Problem(404, str(error)) from error
    try:
        report = boone_analyzer.analyze_ipa(path)
    except boone_analyzer.UnsafeArchive as error:
        raise Problem(422, "archive refused: %s" % error) from error
    except boone_analyzer.ArchiveError as error:
        raise Problem(422, "not a readable IPA: %s" % error) from error
    archive = report.get("archive") or {}
    if archive.get("safe") is False:
        findings = archive.get("unsafe_entries") or []
        detail = "; ".join(
            "%s (%s)" % (item.get("name"), item.get("reason")) for item in findings[:5]
        )
        raise Problem(422, "archive refused: %s" % (detail or "unsafe entries"))
    STORE.save_report(upload_id, report)
    return {"report_id": upload_id, "report": report}


def route_ai(payload: Dict[str, Any]) -> Dict[str, Any]:
    report_id = str(payload.get("report_id") or "")
    if not UPLOAD_ID_RE.match(report_id):
        raise Problem(400, "invalid report id")
    report = load_report_or_404(report_id)
    question = str(payload.get("question") or "Summarise this app for a developer.")[:2000]
    try:
        return boone_ai.explain(report, question, CONFIG.settings())
    except boone_ai.AIError as error:
        raise Problem(502, str(error)) from error


# -------------------------------------------------------------- HTTP server

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "BooneControlCentre/" + TOOL_VERSION
    protocol_version = "HTTP/1.1"

    # -- plumbing ------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:  # quieter logs
        if args and str(args[0]).startswith("4"):
            sys.stderr.write("boone: %s\n" % (fmt % args))

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str = "application/json",
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if getattr(self, "_authenticated_browser", False) and CONFIG.token:
            self.send_header(
                "Set-Cookie",
                "%s=%s; Path=/api; HttpOnly; SameSite=Strict"
                % (SESSION_COOKIE, urllib.parse.quote(CONFIG.token, safe="")),
            )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if status >= 400 and self.command in ("POST", "PUT", "DELETE"):
            # An error can be sent before the request body is read (401, 404,
            # 413 ...). On a keep-alive connection the unread bytes would be
            # parsed as the next request, so the connection is closed instead.
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: Dict[str, Any]) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"))

    def _problem(self, problem: Problem) -> None:
        self._json(problem.status, {"error": problem.message})

    def _cookie_token(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE:
                return urllib.parse.unquote(value)
        return ""

    def _authorised(self, path: str) -> bool:
        if not CONFIG.token or path == "/api/health":
            return True
        expected = CONFIG.token.encode("utf-8")
        header = self.headers.get("Authorization", "")
        prefix = "Bearer "
        if header.startswith(prefix):
            if hmac.compare_digest(header[len(prefix):].encode("utf-8"), expected):
                self._authenticated_browser = True
                return True
            return False
        # The cookie exists only for browser GET downloads (reports and project
        # ZIPs). It deliberately cannot authorise a mutation.
        if self.command in ("GET", "HEAD"):
            supplied = self._cookie_token()
            if supplied and hmac.compare_digest(supplied.encode("utf-8"), expected):
                return True
        return False

    def _body_json(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise Problem(400, "invalid Content-Length")
        if length > 4 * MIB:
            raise Problem(413, "request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            raise Problem(400, "invalid JSON body")
        if not isinstance(payload, dict):
            raise Problem(400, "body must be a JSON object")
        return payload

    # -- verbs ---------------------------------------------------------
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path in STATIC_FILES:
                name, content_type = STATIC_FILES[path]
                full = os.path.join(WEB_DIR, name)
                if not os.path.isfile(full):
                    raise Problem(404, "UI asset missing: %s" % name)
                with open(full, "rb") as handle:
                    body = handle.read()
                headers = {"Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:"}
                self._send(200, body, content_type, headers)
                return
            if not path.startswith("/api"):
                raise Problem(404, "not found")
            if not self._authorised(path):
                raise Problem(401, "missing or invalid control token")

            if path == "/api/health":
                self._json(200, route_health())
                return
            if path == "/api/stats":
                self._json(200, route_stats())
                return
            if path == "/api/settings":
                self._json(200, route_settings())
                return
            if path == "/api/builds":
                self._json(200, list_runs())
                return
            report = re.match(r"^/api/reports/([0-9a-f]{32})(/html)?$", path)
            if report:
                report_id, want_html = report.group(1), bool(report.group(2))
                payload = load_report_or_404(report_id)
                if want_html:
                    body = boone_analyzer.render_html(payload).encode("utf-8")
                    self._send(200, body, "text/html; charset=utf-8")
                else:
                    self._json(200, payload)
                return
            upload = re.match(r"^/api/uploads/([0-9a-f]{32})$", path)
            if upload:
                try:
                    record = STORE.get(upload.group(1))
                except boone_storage.UploadNotFound as error:
                    raise Problem(404, str(error)) from error
                self._json(
                    200,
                    {
                        "upload_id": record.upload_id,
                        "filename": record.filename,
                        "size_bytes": record.size_bytes,
                        "sha256": record.sha256,
                        "verified": record.verified,
                        "expires_at": record.expires_at,
                    },
                )
                return
            project = re.match(r"^/api/projects/([0-9a-f]{32})\.zip$", path)
            if project:
                project_id = project.group(1)
                if not PROJECT_ID_RE.match(project_id):
                    raise Problem(400, "invalid project id")
                archive = os.path.join(PROJECTS_DIR, project_id + ".zip")
                if not os.path.isfile(archive):
                    raise Problem(404, "project not found")
                with open(archive, "rb") as handle:
                    body = handle.read()
                self._send(
                    200,
                    body,
                    "application/zip",
                    {"Content-Disposition": 'attachment; filename="boone-%s.zip"' % project_id},
                )
                return
            raise Problem(404, "unknown route")
        except Problem as problem:
            self._problem(problem)
        except Exception as error:  # never leak a traceback to the client
            sys.stderr.write("boone: unhandled GET error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not path.startswith("/api"):
                raise Problem(404, "not found")
            if not self._authorised(path):
                raise Problem(401, "missing or invalid control token")
            if path == "/api/uploads":
                self._json(201, route_create_upload(self._body_json()))
                return
            if path == "/api/sweep":
                self._json(200, STORE.sweep())
                return
            analyze = re.match(r"^/api/uploads/([0-9a-f]{32})/analyze$", path)
            if analyze:
                self._json(200, route_analyze(analyze.group(1)))
                return
            if path == "/api/reconstruct":
                payload = self._body_json()
                self._json(
                    201,
                    generate_project(
                        payload.get("spec"), str(payload.get("report_id") or "") or None
                    ),
                )
                return
            if path == "/api/ai/explain":
                self._json(200, route_ai(self._body_json()))
                return
            if path == "/api/builds":
                self._json(202, dispatch_build(self._body_json()))
                return
            if path == "/api/settings":
                saved = CONFIG.save_settings(self._body_json())
                self._json(200, {"saved": True, "settings": saved})
                return
            raise Problem(404, "unknown route")
        except Problem as problem:
            self._problem(problem)
        except boone_storage.UploadRejected as error:
            self._problem(Problem(400, str(error)))
        except Exception as error:
            sys.stderr.write("boone: unhandled POST error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))

    def do_PUT(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not self._authorised(path):
                raise Problem(401, "missing or invalid control token")
            match = re.match(r"^/api/uploads/([0-9a-f]{32})$", path)
            if not match:
                raise Problem(404, "unknown route")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise Problem(400, "invalid Content-Length")
            if length <= 0:
                raise Problem(400, "empty upload")
            if length > CONFIG.max_bytes:
                raise Problem(
                    413,
                    "upload is larger than the %d MiB limit" % (CONFIG.max_bytes // MIB),
                )
            expected = (self.headers.get("X-Expected-SHA256") or "").strip().lower()
            if expected and not re.match(r"^[0-9a-f]{64}$", expected):
                raise Problem(400, "X-Expected-SHA256 must be 64 hex characters")

            def stream() -> Iterator[bytes]:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
                # A client that disconnects mid-body must not be recorded as a
                # successful upload: Content-Length said how many bytes were
                # promised, and truncation is knowable even when the client
                # did not declare a size at slot creation.
                if remaining:
                    raise Problem(
                        400,
                        "truncated upload: received %d of %d bytes"
                        % (length - remaining, length),
                    )

            with LOCK:
                result = route_receive_upload(match.group(1), stream(), expected)
            self._json(200, result)
        except Problem as problem:
            self._problem(problem)
        except Exception as error:
            sys.stderr.write("boone: unhandled PUT error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))

    def do_DELETE(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not self._authorised(path):
                raise Problem(401, "missing or invalid control token")
            match = re.match(r"^/api/uploads/([0-9a-f]{32})$", path)
            if not match:
                raise Problem(404, "unknown route")
            deleted = STORE.delete(match.group(1))
            self._json(200 if deleted else 404, {"deleted": deleted})
        except Problem as problem:
            self._problem(problem)
        except Exception as error:
            sys.stderr.write("boone: unhandled DELETE error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))


def build_server(host: Optional[str] = None, port: Optional[int] = None) -> ThreadingHTTPServer:
    os.makedirs(CONFIG.data_dir, mode=0o700, exist_ok=True)
    os.makedirs(PROJECTS_DIR, mode=0o700, exist_ok=True)
    # `is None`, not `or`: port 0 asks the OS for a free port (used by the tests).
    return ThreadingHTTPServer(
        (CONFIG.host if host is None else host, CONFIG.port if port is None else port), Handler
    )


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Boone Control Centre server")
    parser.add_argument("--host", default=CONFIG.host)
    parser.add_argument("--port", type=int, default=CONFIG.port)
    parser.add_argument("--print-config", action="store_true")
    args = parser.parse_args(argv)
    if args.print_config:
        print(json.dumps({"host": args.host, "port": args.port, "data_dir": CONFIG.data_dir}, indent=2))
        return 0
    server = build_server(args.host, args.port)
    print(
        "Boone Control Centre %s on http://%s:%d (data: %s)"
        % (TOOL_VERSION, args.host, args.port, CONFIG.data_dir)
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
