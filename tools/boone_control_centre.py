#!/usr/bin/env python3
"""Boone Control Centre - production HTTP API and web UI server.

Design rules:
* Every route executes real storage, inspection, workspace, AI, or macOS/Xcode
  build operations. Nothing is simulated.
* Uploaded blobs, workspaces, logs, and build artifacts live in ``BOONE_DATA_DIR``
  with ``0o700``/``0o600`` permissions, never inside the Git repository.
* All ``/api/*`` routes (except ``/api/health``) require bearer-token auth when
  ``BOONE_CONTROL_TOKEN`` (or ``BOONE_WORKER_TOKEN`` for worker routes) is set.
* All uploads and downloads stream in 1 MiB buffers — never loading multi-hundred
  megabyte or multi-gigabyte files into RAM.
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Iterator, Optional

TOOL_VERSION = "2.0.0"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")
WEB_DIR = os.path.join(REPO_ROOT, "web")
for _d in (TOOLS_DIR, SCRIPTS_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import boone_ai  # noqa: E402
import boone_analyzer  # noqa: E402
import boone_builds  # noqa: E402
import boone_reconstruct  # noqa: E402
import boone_storage  # noqa: E402
import boone_workspace  # noqa: E402
import registry_lib  # noqa: E402

MIB = 1024 * 1024
GIB = 1024 * MIB
DEFAULT_MAX_BYTES = 2 * GIB
UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
PROJECT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
BUILD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SESSION_COOKIE = "boone_token"
STREAM_CHUNK = 1024 * 1024


class Config:
    def __init__(self) -> None:
        self.host = os.environ.get("BOONE_HOST", "127.0.0.1")
        self.port = int(os.environ.get("BOONE_PORT", "8787"))
        self.data_dir = os.environ.get(
            "BOONE_DATA_DIR", os.path.join(REPO_ROOT, ".boone-data")
        )
        self.token = os.environ.get("BOONE_CONTROL_TOKEN", "")
        self.worker_token = os.environ.get("BOONE_WORKER_TOKEN", "")
        self.max_bytes = int(os.environ.get("BOONE_MAX_BYTES", str(DEFAULT_MAX_BYTES)))
        self.max_total_bytes = int(os.environ.get("BOONE_MAX_TOTAL_BYTES", "0"))
        self.min_free_bytes = int(
            os.environ.get("BOONE_MIN_FREE_BYTES", str(boone_storage.DEFAULT_MIN_FREE_BYTES))
        )
        self.ttl_hours = float(os.environ.get("BOONE_TTL_HOURS", "24"))
        self.request_timeout = float(os.environ.get("BOONE_REQUEST_TIMEOUT", "600"))
        self.github_token = os.environ.get("GITHUB_TOKEN", "")
        self.github_repository = os.environ.get("GITHUB_REPOSITORY", "")
        self.workflow_file = os.environ.get("BOONE_WORKFLOW", "ios-build.yml")
        self.workspace_workflow = os.environ.get("BOONE_WORKSPACE_WORKFLOW", "workspace-build.yml")
        self.workflow_ref = os.environ.get("BOONE_WORKFLOW_REF", "main")
        self.transfer_secret = os.environ.get("BOONE_TRANSFER_SECRET", "")
        self.public_url = os.environ.get("BOONE_PUBLIC_URL", "")
        self.settings_path = os.path.join(self.data_dir, "settings.json")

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
        payload.setdefault("default_export_method", "ad-hoc")
        payload.setdefault("default_build_unsigned", True)
        return payload

    def save_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {
            "ai_provider",
            "ai_model",
            "ollama_host",
            "ttl_hours",
            "default_export_method",
            "default_build_unsigned",
        }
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
            if key == "default_export_method" and value not in (
                "ad-hoc",
                "development",
                "app-store-connect",
            ):
                continue
            if key == "default_build_unsigned":
                value = bool(value)
            payload[key] = value
        os.makedirs(self.data_dir, mode=0o700, exist_ok=True)
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.chmod(self.settings_path, 0o600)
        return payload


CONFIG = Config()
STORE = boone_storage.UploadStore(
    CONFIG.data_dir,
    max_bytes=CONFIG.max_bytes,
    ttl_seconds=int(CONFIG.ttl_hours * 3600),
    max_total_bytes=CONFIG.max_total_bytes,
    min_free_bytes=CONFIG.min_free_bytes,
)
WORKSPACE = boone_workspace.WorkspaceManager(CONFIG.data_dir)
BUILDS = boone_builds.BuildManager(
    CONFIG.data_dir,
    github_token=CONFIG.github_token,
    github_repository=CONFIG.github_repository,
    workflow_file=CONFIG.workflow_file,
    workspace_workflow=CONFIG.workspace_workflow,
    workflow_ref=CONFIG.workflow_ref,
    transfer_secret=CONFIG.transfer_secret,
    public_url=CONFIG.public_url,
)
PROJECTS_DIR = os.path.join(CONFIG.data_dir, "projects")
LOCK = threading.Lock()


class Problem(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# ------------------------------------------------------------------ Helpers


def _map_workspace_error(err: boone_workspace.WorkspaceError) -> Problem:
    if isinstance(err, boone_workspace.WorkspaceNotFound):
        return Problem(404, str(err))
    return Problem(400, str(err))


def load_report_or_404(report_id: str) -> Dict[str, Any]:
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


def list_runs() -> Dict[str, Any]:
    """Return real build jobs plus live GitHub Actions workflow runs when configured."""
    jobs = BUILDS.list_jobs(refresh=False)
    if not BUILDS.github_configured():
        return {
            "github_configured": False,
            "dispatch_available": False,
            "runs": [],
            "jobs": jobs,
            "repository": None,
        }
    repo = CONFIG.github_repository
    runs = []
    try:
        payload = BUILDS._gh_request("/repos/%s/actions/runs?per_page=10" % repo)
        for run in (payload.get("workflow_runs") or [])[:10]:
            runs.append(
                {
                    "id": run.get("id"),
                    "name": run.get("name"),
                    "run_number": run.get("run_number"),
                    "status": run.get("status"),
                    "conclusion": run.get("conclusion"),
                    "created_at": run.get("created_at"),
                    "html_url": run.get("html_url"),
                    "artifacts": [],
                }
            )
    except boone_builds.BuildError as err:
        raise Problem(err.status, err.message) from err
    return {
        "github_configured": True,
        "dispatch_available": True,
        "repository": repo,
        "runs": runs,
        "jobs": jobs,
    }


# ------------------------------------------------------------------- Routes


def route_health() -> Dict[str, Any]:
    settings = CONFIG.settings()
    stats = STORE.stats()
    return {
        "ok": True,
        "version": TOOL_VERSION,
        "analyzer_version": getattr(boone_analyzer, "TOOL_VERSION", "unknown"),
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "github_configured": BUILDS.github_configured(),
        "ai_provider": boone_ai.configured_provider(settings),
        "auth_required": bool(CONFIG.token),
        "max_bytes": CONFIG.max_bytes,
        "default_chunk_size": boone_storage.DEFAULT_CHUNK_SIZE,
        "disk_free_bytes": stats.get("disk_free_bytes", 0),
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
        "github_configured": BUILDS.github_configured(),
        "auth_required": bool(CONFIG.token),
        "ttl_hours": settings.get("ttl_hours", CONFIG.ttl_hours),
        "max_bytes": CONFIG.max_bytes,
        "default_chunk_size": boone_storage.DEFAULT_CHUNK_SIZE,
        "ai_provider": boone_ai.configured_provider(settings),
        "ai_model": settings.get("ai_model") or "",
        "ollama_host": settings.get("ollama_host") or "",
        "default_export_method": settings.get("default_export_method", "ad-hoc"),
        "default_build_unsigned": settings.get("default_build_unsigned", True),
    }


def route_catalog() -> Dict[str, Any]:
    reg_path = os.path.join(REPO_ROOT, "apps", "registry.json")
    reg = registry_lib.load(reg_path)
    items = [registry_lib.normalise(app) for app in registry_lib.apps(reg)]
    return {
        "default_app": reg.get("default_app"),
        "allowed_runners": reg.get("allowed_runners", []),
        "apps": items,
    }


def route_signing() -> Dict[str, Any]:
    required = [
        "CERT_P12_BASE64",
        "CERT_PASSWORD",
        "PROVISIONING_PROFILE_BASE64",
        "TEAM_ID",
        "BUNDLE_ID",
    ]
    optional = ["PROFILE_NAME", "BOONE_TRANSFER_SECRET"]
    present: Dict[str, bool] = {}
    gh_error: Optional[str] = None
    if BUILDS.github_configured():
        try:
            resp = BUILDS._gh_request(
                "/repos/%s/actions/secrets" % CONFIG.github_repository
            )
            names = {s.get("name") for s in (resp.get("secrets") or [])}
            for k in required + optional:
                present[k] = k in names
        except boone_builds.BuildError as err:
            gh_error = err.message
            for k in required + optional:
                present[k] = False
    else:
        for k in required + optional:
            present[k] = bool(os.environ.get(k))

    missing = [k for k in required if not present.get(k)]
    return {
        "github_configured": BUILDS.github_configured(),
        "signed_ready": len(missing) == 0,
        "unsigned_available": True,
        "secrets_present": present,
        "missing_secrets": missing,
        "check_error": gh_error,
        "note": (
            "Unsigned IPAs are exported without signing credentials and cannot be installed directly on stock iOS devices until re-signed with your certificate and provisioning profile. "
            "Signed exports require all five Apple signing secrets in GitHub Actions or on your macOS worker."
        ),
    }


def route_create_upload(payload: Dict[str, Any]) -> Dict[str, Any]:
    filename = str(payload.get("filename") or "upload.ipa")
    size = payload.get("size")
    try:
        size = int(size) if size is not None else 0
    except (TypeError, ValueError):
        raise Problem(400, "size must be an integer")
    chunk_size = payload.get("chunk_size")
    if chunk_size is not None:
        try:
            chunk_size = int(chunk_size)
        except (TypeError, ValueError):
            raise Problem(400, "chunk_size must be an integer")
    ttl_hours = payload.get("ttl_hours")
    ttl_seconds = None
    if ttl_hours is not None:
        try:
            ttl_seconds = int(max(1.0, min(720.0, float(ttl_hours))) * 3600)
        except (TypeError, ValueError):
            ttl_seconds = None
    expected_sha = payload.get("expected_sha256")
    kind = str(payload.get("kind") or "auto")
    try:
        record = STORE.create(
            filename=filename,
            declared_size=size if size > 0 else None,
            ttl_seconds=ttl_seconds,
            chunk_size=chunk_size,
            expected_sha256=str(expected_sha) if expected_sha else None,
            kind=kind,
        )
    except boone_storage.InsufficientStorage as err:
        raise Problem(507, str(err)) from err
    except boone_storage.UploadRejected as err:
        raise Problem(400, str(err)) from err
    return {
        "upload_id": record.upload_id,
        "upload_url": "/api/uploads/%s" % record.upload_id,
        "chunk_url_template": "/api/uploads/%s/chunks/{index}" % record.upload_id,
        "finalize_url": "/api/uploads/%s/finalize" % record.upload_id,
        "chunk_size": record.chunk_size,
        "total_chunks": record.total_chunks,
        "expires_at": record.expires_at,
        "max_bytes": CONFIG.max_bytes,
    }


def route_receive_upload(upload_id: str, stream: Iterator[bytes], expected: str) -> Dict[str, Any]:
    try:
        record = STORE.write_stream(upload_id, stream, expected_sha256=expected or None)
    except boone_storage.UploadNotFound as error:
        raise Problem(404, str(error)) from error
    except boone_storage.InsufficientStorage as error:
        raise Problem(507, str(error)) from error
    except boone_storage.UploadRejected as error:
        raise Problem(400, str(error)) from error
    return {
        "upload_id": record.upload_id,
        "sha256": record.sha256,
        "size_bytes": record.size_bytes,
        "verified": record.verified,
        "expires_at": record.expires_at,
    }


def route_receive_chunk(
    upload_id: str, index: int, stream: Iterator[bytes], length: int, expected_sha: str
) -> Dict[str, Any]:
    try:
        record = STORE.write_chunk(
            upload_id, index, stream, chunk_length=length, expected_chunk_sha256=expected_sha or None
        )
    except boone_storage.UploadNotFound as error:
        raise Problem(404, str(error)) from error
    except boone_storage.InsufficientStorage as error:
        raise Problem(507, str(error)) from error
    except boone_storage.UploadRejected as error:
        raise Problem(400, str(error)) from error
    return {
        "upload_id": record.upload_id,
        "chunk_index": index,
        "state": record.state,
        "received_bytes": record.received_bytes,
        "received_chunks": sorted(int(k) for k in record.received_chunks.keys()),
        "total_chunks": record.total_chunks,
    }


def route_finalize_upload(upload_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    expected = str(payload.get("expected_sha256") or "").strip().lower() or None
    try:
        record = STORE.finalize_chunks(upload_id, expected_sha256=expected)
    except boone_storage.UploadNotFound as error:
        raise Problem(404, str(error)) from error
    except boone_storage.UploadRejected as error:
        raise Problem(400, str(error)) from error
    return record.public_dict()


def route_analyze(upload_id: str) -> Dict[str, Any]:
    if not UPLOAD_ID_RE.match(upload_id):
        raise Problem(400, "invalid upload id")
    try:
        path = STORE.blob_path(upload_id)
    except (boone_storage.UploadNotFound, boone_storage.UploadRejected) as error:
        raise Problem(404, str(error)) from error
    try:
        report = boone_analyzer.analyze_package(path)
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


def route_ai_explain(payload: Dict[str, Any]) -> Dict[str, Any]:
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


class BooneHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


class Handler(BaseHTTPRequestHandler):
    server_version = "BooneControlCentre/" + TOOL_VERSION
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        super().setup()
        try:
            self.connection.settimeout(CONFIG.request_timeout)
        except OSError:
            pass

    def log_message(self, fmt: str, *args: Any) -> None:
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
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_file_stream(
        self,
        file_path: str,
        content_type: str,
        download_name: Optional[str] = None,
    ) -> None:
        if not os.path.isfile(file_path):
            raise Problem(404, "file not found")
        size = os.path.getsize(file_path)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if download_name:
            safe_name = os.path.basename(download_name).replace('"', "")
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % safe_name)
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(file_path, "rb") as handle:
            while True:
                block = handle.read(STREAM_CHUNK)
                if not block:
                    break
                self.wfile.write(block)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, default=str).encode("utf-8"))

    def _problem(self, problem: Problem) -> None:
        self._json(problem.status, {"error": problem.message})

    def _cookie_token(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE:
                return urllib.parse.unquote(value)
        return ""

    def _authorised(self, path: str) -> bool:
        if path == "/api/health":
            return True
        if path.startswith("/api/worker/"):
            expected_str = CONFIG.worker_token or CONFIG.token
            if not expected_str:
                return True
            header = self.headers.get("Authorization", "")
            if header.startswith("Bearer "):
                return hmac.compare_digest(
                    header[7:].encode("utf-8"), expected_str.encode("utf-8")
                )
            return False
        if not CONFIG.token:
            return True
        expected = CONFIG.token.encode("utf-8")
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            if hmac.compare_digest(header[7:].encode("utf-8"), expected):
                self._authenticated_browser = True
                return True
            return False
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

    def _body_stream(self, length: int) -> Iterator[bytes]:
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(STREAM_CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
        if remaining:
            raise Problem(
                400,
                "truncated upload: received %d of %d bytes" % (length - remaining, length),
            )

    # -- verbs ---------------------------------------------------------
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path in STATIC_FILES:
                name, content_type = STATIC_FILES[path]
                full = os.path.join(WEB_DIR, name)
                if not os.path.isfile(full):
                    raise Problem(404, "UI asset missing: %s" % name)
                with open(full, "rb") as handle:
                    body = handle.read()
                headers = {
                    "Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:"
                }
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
            if path == "/api/catalog":
                self._json(200, route_catalog())
                return
            if path == "/api/signing":
                self._json(200, route_signing())
                return
            if path == "/api/uploads":
                self._json(200, {"uploads": [r.public_dict() for r in STORE.list_uploads()]})
                return
            if path == "/api/builds":
                self._json(200, list_runs())
                return

            m_build = re.match(r"^/api/builds/([0-9a-f]{32})$", path)
            if m_build:
                refresh = query.get("refresh", ["1"])[0] != "0"
                self._json(200, BUILDS.get_job(m_build.group(1), refresh=refresh))
                return

            m_logs = re.match(r"^/api/builds/([0-9a-f]{32})/logs$", path)
            if m_logs:
                logs = BUILDS.get_logs(m_logs.group(1))
                self._json(200, {"build_id": m_logs.group(1), "logs": logs})
                return

            m_art = re.match(r"^/api/builds/([0-9a-f]{32})/artifacts/([^/]+)$", path)
            if m_art:
                fpath = BUILDS.artifact_path(m_art.group(1), m_art.group(2))
                ctype = "application/octet-stream" if fpath.endswith(".ipa") else "application/json"
                self._send_file_stream(fpath, ctype, download_name=os.path.basename(fpath))
                return

            m_wbundle = re.match(r"^/api/worker/jobs/([0-9a-f]{32})/bundle$", path)
            if m_wbundle:
                bpath = BUILDS.worker_bundle_path(m_wbundle.group(1))
                self._send_file_stream(bpath, "application/zip", download_name="workspace.zip")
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
                self._json(200, record.public_dict())
                return

            project = re.match(r"^/api/projects/([0-9a-f]{32})\.zip$", path)
            if project:
                project_id = project.group(1)
                archive = os.path.join(PROJECTS_DIR, project_id + ".zip")
                if not os.path.isfile(archive):
                    raise Problem(404, "project not found")
                self._send_file_stream(
                    archive, "application/zip", download_name="boone-%s.zip" % project_id
                )
                return

            # Workspace GET routes
            if path == "/api/workspace/projects":
                self._json(200, {"projects": WORKSPACE.list_projects()})
                return
            m_ws = re.match(r"^/api/workspace/projects/([0-9a-f]{32})$", path)
            if m_ws:
                self._json(200, WORKSPACE.get_project(m_ws.group(1)))
                return
            m_ws_files = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/files$", path)
            if m_ws_files:
                self._json(200, {"files": WORKSPACE.list_files(m_ws_files.group(1))})
                return
            m_ws_file = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/file$", path)
            if m_ws_file:
                rel = (query.get("path") or [""])[0]
                self._json(200, WORKSPACE.read_file(m_ws_file.group(1), rel))
                return
            m_ws_audit = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/audit$", path)
            if m_ws_audit:
                self._json(200, {"audit": WORKSPACE.get_audit_log(m_ws_audit.group(1))})
                return
            m_ws_out = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/output/([^/]+)$", path)
            if m_ws_out:
                pid, fname = m_ws_out.group(1), os.path.basename(m_ws_out.group(2))
                WORKSPACE.get_project(pid)
                fpath = os.path.join(WORKSPACE._output_dir(pid), fname)
                self._send_file_stream(fpath, "application/octet-stream", download_name=fname)
                return
            m_ws_zip = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/bundle\.zip$", path)
            if m_ws_zip:
                pid = m_ws_zip.group(1)
                fd, tmp = tempfile.mkstemp(prefix="ws-bundle-", suffix=".zip", dir=WORKSPACE._output_dir(pid))
                os.close(fd)
                try:
                    WORKSPACE.export_project_zip(pid, tmp)
                    self._send_file_stream(tmp, "application/zip", download_name="workspace-%s.zip" % pid[:8])
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                return

            raise Problem(404, "unknown route")
        except Problem as problem:
            self._problem(problem)
        except boone_builds.BuildError as err:
            self._problem(Problem(err.status, err.message))
        except boone_workspace.WorkspaceError as err:
            self._problem(_map_workspace_error(err))
        except Exception as error:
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
            m_fin = re.match(r"^/api/uploads/([0-9a-f]{32})/finalize$", path)
            if m_fin:
                self._json(200, route_finalize_upload(m_fin.group(1), self._body_json()))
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

            # Workspace POST routes
            if path == "/api/workspace/projects/import":
                payload = self._body_json()
                uid = str(payload.get("upload_id") or "")
                if not UPLOAD_ID_RE.match(uid):
                    raise Problem(400, "invalid upload_id")
                proj = WORKSPACE.import_upload(STORE, uid, name=payload.get("name"))
                self._json(201, proj)
                return
            if path == "/api/workspace/projects":
                payload = self._body_json()
                spec = payload.get("spec") if "spec" in payload else payload
                proj = WORKSPACE.create_from_spec(spec)
                self._json(201, proj)
                return
            m_ws_cfg = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/config$", path)
            if m_ws_cfg:
                p = self._body_json()
                updated = WORKSPACE.update_config(
                    m_ws_cfg.group(1),
                    display_name=p.get("display_name"),
                    bundle_id=p.get("bundle_id"),
                    version=p.get("version"),
                    build_number=p.get("build_number"),
                    min_ios=p.get("min_ios"),
                    build_settings=p.get("build_settings"),
                    actor="user",
                )
                self._json(200, updated)
                return
            m_ws_asset = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/asset$", path)
            if m_ws_asset:
                p = self._body_json()
                rel = str(p.get("path") or "")
                b64 = str(p.get("content_base64") or "")
                try:
                    raw = base64.b64decode(b64, validate=True)
                except Exception as exc:
                    raise Problem(400, "invalid base64 asset data") from exc
                self._json(200, WORKSPACE.replace_asset(m_ws_asset.group(1), rel, raw, actor="user"))
                return
            m_ws_patch = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/patch-ipa$", path)
            if m_ws_patch:
                p = self._body_json()
                res = WORKSPACE.patch_ipa(
                    m_ws_patch.group(1),
                    display_name=p.get("display_name"),
                    bundle_id=p.get("bundle_id"),
                    version=p.get("version"),
                    build_number=p.get("build_number"),
                    actor="user",
                )
                res["download_path"] = "/api/workspace/projects/%s/output/%s" % (
                    m_ws_patch.group(1),
                    res["filename"],
                )
                self._json(200, res)
                return
            m_ws_snap = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/snapshots$", path)
            if m_ws_snap:
                p = self._body_json()
                snap = WORKSPACE.create_snapshot(
                    m_ws_snap.group(1), label=str(p.get("label") or "manual"), actor="user"
                )
                self._json(201, snap)
                return
            m_ws_rest = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/restore$", path)
            if m_ws_rest:
                p = self._body_json()
                restored = WORKSPACE.restore_snapshot(
                    m_ws_rest.group(1), str(p.get("snapshot_id") or ""), actor="user"
                )
                self._json(200, restored)
                return

            # AI routes
            if path == "/api/ai/explain":
                self._json(200, route_ai_explain(self._body_json()))
                return
            if path == "/api/ai/propose":
                p = self._body_json()
                pid = str(p.get("project_id") or "")
                goal = str(p.get("goal") or "Inspect project and check build readiness.")
                if not PROJECT_ID_RE.match(pid):
                    raise Problem(400, "invalid project_id")
                try:
                    prop = boone_ai.inspect_and_propose(WORKSPACE, pid, goal, CONFIG.settings())
                except boone_ai.AIError as exc:
                    raise Problem(502, str(exc)) from exc
                self._json(200, prop)
                return
            if path == "/api/ai/apply":
                p = self._body_json()
                pid = str(p.get("project_id") or "")
                prop_id = str(p.get("proposal_id") or "")
                approved = bool(p.get("approved", False))
                if not PROJECT_ID_RE.match(pid):
                    raise Problem(400, "invalid project_id")
                try:
                    res = boone_ai.apply_proposal(WORKSPACE, pid, prop_id, approved=approved)
                except boone_ai.AIError as exc:
                    raise Problem(400, str(exc)) from exc
                self._json(200, res)
                return
            if path == "/api/ai/diagnose":
                p = self._body_json()
                log_text = str(p.get("log_text") or "")
                build_id = str(p.get("build_id") or "")
                if build_id and not log_text:
                    log_text = BUILDS.get_logs(build_id)
                pid = str(p.get("project_id") or "")
                meta = WORKSPACE.get_project(pid) if pid and PROJECT_ID_RE.match(pid) else None
                try:
                    diag = boone_ai.diagnose_build_log(log_text, meta, CONFIG.settings())
                except boone_ai.AIError as exc:
                    raise Problem(502, str(exc)) from exc
                self._json(200, diag)
                return

            # Builds POST routes
            if path == "/api/builds":
                p = self._body_json()
                target_type = str(p.get("target_type") or ("workspace" if p.get("project_id") else "registry"))
                job = BUILDS.create_build(
                    target_type=target_type,
                    app_slug=str(p.get("app_slug") or p.get("app") or "boone"),
                    project_id=p.get("project_id"),
                    workspace_mgr=WORKSPACE,
                    lane=str(p.get("lane") or "build"),
                    scheme=str(p.get("scheme") or ""),
                    configuration=str(p.get("configuration") or "Release"),
                    build_unsigned=bool(p.get("build_unsigned", True)),
                    build_signed=bool(p.get("build_signed", False)),
                    export_method=str(p.get("export_method") or "ad-hoc"),
                    backend=str(p.get("backend") or "github_actions"),
                    notes=str(p.get("notes") or ""),
                )
                self._json(202, job)
                return
            m_cancel = re.match(r"^/api/builds/([0-9a-f]{32})/cancel$", path)
            if m_cancel:
                self._json(200, BUILDS.cancel_job(m_cancel.group(1)))
                return

            # Worker POST routes
            if path == "/api/worker/jobs/claim":
                p = self._body_json()
                job = BUILDS.claim_worker_job(str(p.get("worker_name") or "macos-worker"))
                self._json(200, {"job": job})
                return
            m_wlog = re.match(r"^/api/worker/jobs/([0-9a-f]{32})/logs$", path)
            if m_wlog:
                p = self._body_json()
                BUILDS.append_worker_logs(m_wlog.group(1), str(p.get("text") or ""))
                self._json(200, {"ok": True})
                return
            m_wcomp = re.match(r"^/api/worker/jobs/([0-9a-f]{32})/complete$", path)
            if m_wcomp:
                p = self._body_json()
                job = BUILDS.complete_worker_job(
                    m_wcomp.group(1),
                    success=bool(p.get("success")),
                    xcode_version=str(p.get("xcode_version") or ""),
                    failure_reason=p.get("failure_reason"),
                    provenance=p.get("provenance"),
                )
                self._json(200, job)
                return

            if path == "/api/settings":
                saved = CONFIG.save_settings(self._body_json())
                self._json(200, {"saved": True, "settings": saved})
                return
            raise Problem(404, "unknown route")
        except Problem as problem:
            self._problem(problem)
        except boone_builds.BuildError as err:
            self._problem(Problem(err.status, err.message))
        except boone_workspace.WorkspaceError as err:
            self._problem(_map_workspace_error(err))
        except boone_storage.InsufficientStorage as err:
            self._problem(Problem(507, str(err)))
        except boone_storage.UploadRejected as error:
            self._problem(Problem(400, str(error)))
        except Exception as error:
            sys.stderr.write("boone: unhandled POST error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))

    def do_PUT(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not path.startswith("/api"):
                raise Problem(404, "not found")
            if not self._authorised(path):
                raise Problem(401, "missing or invalid control token")

            m_ws_file = re.match(r"^/api/workspace/projects/([0-9a-f]{32})/file$", path)
            if m_ws_file:
                p = self._body_json()
                rel = str(p.get("path") or "")
                content = p.get("content")
                if not isinstance(content, str):
                    raise Problem(400, "content must be a string")
                res = WORKSPACE.write_file(
                    m_ws_file.group(1),
                    rel,
                    content,
                    actor="user",
                    reason=str(p.get("reason") or ""),
                )
                self._json(200, res)
                return

            m_wart = re.match(r"^/api/worker/jobs/([0-9a-f]{32})/artifact/([^/]+)$", path)
            if m_wart:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    raise Problem(400, "invalid Content-Length")
                if length <= 0:
                    raise Problem(400, "empty artifact")
                entry = BUILDS.store_worker_artifact(
                    m_wart.group(1), m_wart.group(2), self.rfile, length
                )
                self._json(200, entry)
                return

            m_chunk = re.match(r"^/api/uploads/([0-9a-f]{32})/chunks/([0-9]+)$", path)
            if m_chunk:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    raise Problem(400, "invalid Content-Length")
                if length <= 0:
                    raise Problem(400, "empty chunk")
                if length > boone_storage.MAX_CHUNK_SIZE:
                    raise Problem(413, "chunk exceeds maximum chunk size")
                expected_chunk = (self.headers.get("X-Chunk-SHA256") or "").strip().lower()
                if expected_chunk and not re.match(r"^[0-9a-f]{64}$", expected_chunk):
                    raise Problem(400, "X-Chunk-SHA256 must be 64 hex characters")
                result = route_receive_chunk(
                    m_chunk.group(1),
                    int(m_chunk.group(2)),
                    self._body_stream(length),
                    length,
                    expected_chunk,
                )
                self._json(200, result)
                return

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

            result = route_receive_upload(match.group(1), self._body_stream(length), expected)
            self._json(200, result)
        except Problem as problem:
            self._problem(problem)
        except boone_builds.BuildError as err:
            self._problem(Problem(err.status, err.message))
        except boone_workspace.WorkspaceError as err:
            self._problem(_map_workspace_error(err))
        except Exception as error:
            sys.stderr.write("boone: unhandled PUT error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))

    def do_DELETE(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not path.startswith("/api"):
                raise Problem(404, "not found")
            if not self._authorised(path):
                raise Problem(401, "missing or invalid control token")
            match = re.match(r"^/api/uploads/([0-9a-f]{32})$", path)
            if match:
                deleted = STORE.delete(match.group(1))
                self._json(200 if deleted else 404, {"deleted": deleted})
                return
            m_ws = re.match(r"^/api/workspace/projects/([0-9a-f]{32})$", path)
            if m_ws:
                deleted = WORKSPACE.delete_project(m_ws.group(1))
                self._json(200 if deleted else 404, {"deleted": deleted})
                return
            raise Problem(404, "unknown route")
        except Problem as problem:
            self._problem(problem)
        except Exception as error:
            sys.stderr.write("boone: unhandled DELETE error: %r\n" % (error,))
            self._problem(Problem(500, "internal error"))


def build_server(host: Optional[str] = None, port: Optional[int] = None) -> BooneHTTPServer:
    os.makedirs(CONFIG.data_dir, mode=0o700, exist_ok=True)
    os.makedirs(PROJECTS_DIR, mode=0o700, exist_ok=True)
    return BooneHTTPServer(
        (CONFIG.host if host is None else host, CONFIG.port if port is None else port), Handler
    )


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Boone Control Centre server")
    parser.add_argument("--host", default=CONFIG.host)
    parser.add_argument("--port", type=int, default=CONFIG.port)
    parser.add_argument("--print-config", action="store_true")
    args = parser.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost", "::1") and not CONFIG.token:
        sys.stderr.write(
            "refusing to bind %s without BOONE_CONTROL_TOKEN\n" % args.host
        )
        return 2
    if args.print_config:
        print(
            json.dumps(
                {
                    "host": args.host,
                    "port": args.port,
                    "data_dir": CONFIG.data_dir,
                    "max_bytes": CONFIG.max_bytes,
                },
                indent=2,
            )
        )
        return 0
    server = build_server(args.host, args.port)
    print(
        "Boone Control Centre %s on http://%s:%d (data: %s, max_bytes: %d)"
        % (TOOL_VERSION, args.host, args.port, CONFIG.data_dir, CONFIG.max_bytes)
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
