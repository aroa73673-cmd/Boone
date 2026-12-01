#!/usr/bin/env python3
"""Real build job manager for registered apps and uploaded/modified workspaces."""

from __future__ import annotations

import datetime
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from typing import Any, Dict, List, Optional

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import registry_lib  # noqa: E402

BUILD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
GITHUB_API = "https://api.github.com"
CHUNK = 1024 * 1024


class BuildError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: str, data: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".job-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, default=str)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


class BuildManager:
    """Manages persistent build jobs, GitHub Actions sync, Mac worker queue, logs and artifacts."""

    def __init__(
        self,
        data_dir: str,
        github_token: str = "",
        github_repository: str = "",
        workflow_file: str = "ios-build.yml",
        workspace_workflow: str = "workspace-build.yml",
        workflow_ref: str = "main",
        transfer_secret: str = "",
        public_url: str = "",
    ) -> None:
        self.root = os.path.abspath(data_dir)
        self.builds_dir = os.path.join(self.root, "builds")
        os.makedirs(self.builds_dir, mode=0o700, exist_ok=True)
        self.github_token = github_token
        self.github_repository = github_repository
        self.workflow_file = workflow_file
        self.workspace_workflow = workspace_workflow
        self.workflow_ref = workflow_ref
        self.transfer_secret = transfer_secret
        self.public_url = public_url.rstrip("/")
        self._lock = threading.RLock()

    def _job_dir(self, build_id: str) -> str:
        if not BUILD_ID_RE.fullmatch(build_id or ""):
            raise BuildError(400, "invalid build_id")
        return os.path.join(self.builds_dir, build_id)

    def _job_path(self, build_id: str) -> str:
        return os.path.join(self._job_dir(build_id), "job.json")

    def _log_path(self, build_id: str) -> str:
        return os.path.join(self._job_dir(build_id), "build.log")

    def _artifacts_dir(self, build_id: str) -> str:
        return os.path.join(self._job_dir(build_id), "artifacts")

    def _bundle_path(self, build_id: str) -> str:
        return os.path.join(self._job_dir(build_id), "bundle.zip")

    def _load(self, build_id: str) -> Dict[str, Any]:
        path = self._job_path(build_id)
        if not os.path.isfile(path):
            raise BuildError(404, "build %s not found" % build_id)
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _save(self, job: Dict[str, Any]) -> None:
        job["updated_at"] = _now_iso()
        _atomic_json(self._job_path(job["build_id"]), job)

    def github_configured(self) -> bool:
        return bool(self.github_token and self.github_repository)

    # ---------------------------------------------------------------- GitHub

    def _gh_request(
        self,
        path: str,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
        accept: str = "application/vnd.github+json",
    ) -> Any:
        if not self.github_configured():
            raise BuildError(503, "GitHub is not configured on this server")
        url = path if path.startswith("http") else (GITHUB_API + path)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", accept)
        req.add_header("Authorization", "Bearer " + self.github_token)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "Boone-Control-Centre")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "json" in ctype or raw.startswith((b"{", b"[")):
                    return json.loads(raw.decode("utf-8")) if raw else {}
                return raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace")[:400]
            raise BuildError(502, "GitHub returned HTTP %s: %s" % (err.code, detail)) from err
        except (urllib.error.URLError, TimeoutError) as err:
            raise BuildError(502, "GitHub unreachable: %s" % err) from err

    def _gh_stream_download(self, url: str, dest_path: str) -> int:
        """Stream a potentially large binary response (following 302 redirect) to disk."""
        req = urllib.request.Request(url, method="GET")
        req.add_header("Authorization", "Bearer " + self.github_token)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("User-Agent", "Boone-Control-Centre")

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        target_url = url
        send_auth = True
        try:
            resp = opener.open(req, timeout=30)
        except urllib.error.HTTPError as err:
            if err.code in (301, 302, 303, 307, 308):
                target_url = err.headers.get("Location") or ""
                # Azure/S3 presigned URLs reject Authorization header
                send_auth = False
                err.close()
            else:
                raise BuildError(502, "GitHub download failed HTTP %s" % err.code) from err

        if not send_auth:
            req2 = urllib.request.Request(target_url, method="GET")
            req2.add_header("User-Agent", "Boone-Control-Centre")
            resp = urllib.request.urlopen(req2, timeout=300)

        total = 0
        with resp, open(dest_path, "wb") as out:
            while True:
                block = resp.read(CHUNK)
                if not block:
                    break
                out.write(block)
                total += len(block)
        os.chmod(dest_path, 0o600)
        return total

    def _gh_stream_upload_release_asset(
        self, upload_url_template: str, asset_name: str, file_path: str
    ) -> Dict[str, Any]:
        """Stream a file in 1 MiB chunks to a GitHub Release upload URL (zero full-file RAM)."""
        base_url = upload_url_template.split("{", 1)[0]
        parsed = urllib.parse.urlparse(base_url)
        query = urllib.parse.urlencode({"name": asset_name})
        full_path = "%s?%s" % (parsed.path, query)
        size = os.path.getsize(file_path)

        conn = http.client.HTTPSConnection(parsed.netloc, timeout=600)
        try:
            conn.putrequest("POST", full_path)
            conn.putheader("Authorization", "Bearer " + self.github_token)
            conn.putheader("Accept", "application/vnd.github+json")
            conn.putheader("Content-Type", "application/octet-stream")
            conn.putheader("Content-Length", str(size))
            conn.putheader("User-Agent", "Boone-Control-Centre")
            conn.endheaders()
            with open(file_path, "rb") as handle:
                while True:
                    block = handle.read(CHUNK)
                    if not block:
                        break
                    conn.send(block)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", "replace")
            if resp.status >= 300:
                raise BuildError(502, "GitHub asset upload failed HTTP %s: %s" % (resp.status, body[:300]))
            return json.loads(body)
        finally:
            conn.close()

    # ------------------------------------------------------------ Create/Start

    def create_build(
        self,
        *,
        target_type: str = "registry",
        app_slug: str = "boone",
        project_id: Optional[str] = None,
        workspace_mgr: Optional[Any] = None,
        lane: str = "build",
        scheme: str = "",
        configuration: str = "Release",
        build_unsigned: bool = True,
        build_signed: bool = False,
        export_method: str = "ad-hoc",
        backend: str = "github_actions",
        notes: str = "",
    ) -> Dict[str, Any]:
        if target_type not in ("registry", "workspace"):
            raise BuildError(400, "target_type must be 'registry' or 'workspace'")
        if backend not in ("github_actions", "macos_worker"):
            raise BuildError(400, "backend must be 'github_actions' or 'macos_worker'")
        if not build_unsigned and not build_signed:
            raise BuildError(400, "at least one of build_unsigned or build_signed must be true")
        if export_method not in ("ad-hoc", "development", "app-store-connect"):
            raise BuildError(400, "invalid export_method")

        build_id = uuid.uuid4().hex
        jdir = self._job_dir(build_id)
        os.makedirs(jdir, mode=0o700, exist_ok=True)
        os.makedirs(self._artifacts_dir(build_id), mode=0o700, exist_ok=True)

        try:
            if target_type == "registry":
                if backend != "github_actions":
                    raise BuildError(400, "registry apps build on github_actions")
                if not self.github_configured():
                    raise BuildError(503, "GitHub is not configured on this server")
                reg_path = os.path.join(REPO_ROOT, "apps", "registry.json")
                reg = registry_lib.load(reg_path)
                view = registry_lib.resolve(reg, app_slug or reg.get("default_app", "boone"))
                if lane not in ("build", "test-only", "package-only"):
                    raise BuildError(400, "invalid lane")

                created_at = _now_iso()
                job: Dict[str, Any] = {
                    "build_id": build_id,
                    "target_type": "registry",
                    "app_slug": view["slug"],
                    "app_name": view["name"],
                    "project_id": None,
                    "bundle_id": view["bundle_id"],
                    "scheme": view["scheme"],
                    "configuration": view["configuration"],
                    "lane": lane,
                    "build_unsigned": bool(build_unsigned),
                    "build_signed": bool(build_signed),
                    "export_method": export_method,
                    "backend": "github_actions",
                    "status": "queued",
                    "created_at": created_at,
                    "started_at": None,
                    "finished_at": None,
                    "xcode_version": view.get("xcode_major", "26"),
                    "runner": view.get("runner", "macos-26"),
                    "github_run_id": None,
                    "github_run_number": None,
                    "github_run_url": None,
                    "workflow": self.workflow_file,
                    "failure_reason": None,
                    "artifacts": [],
                    "provenance": None,
                    "notes": notes,
                }
                self._save(job)
                try:
                    self._dispatch_registry_workflow(job)
                except BuildError as err:
                    job["status"] = "failed"
                    job["failure_reason"] = err.message
                    job["finished_at"] = _now_iso()
                    self._save(job)
                    raise
                return self._load(build_id)

            # target_type == "workspace"
            if not workspace_mgr or not project_id:
                raise BuildError(400, "project_id is required for workspace build")
            try:
                meta = workspace_mgr.get_project(project_id)
            except Exception as err:
                # Normalize workspace lookup failures into BuildError for HTTP mapping.
                message = str(err)
                status = 404 if "not found" in message.lower() else 400
                raise BuildError(status, message) from err
            if not (meta.get("capabilities") or {}).get("rebuildable"):
                raise BuildError(
                    400,
                    "project %s (%s) is not rebuildable with Xcode (%s)"
                    % (
                        meta.get("name"),
                        meta.get("package_kind"),
                        "; ".join((meta.get("capabilities") or {}).get("limitations") or ["no Xcode project"]),
                    ),
                )
            bundle_zip = self._bundle_path(build_id)
            export_info = workspace_mgr.export_project_zip(project_id, bundle_zip)

            job = {
                "build_id": build_id,
                "target_type": "workspace",
                "app_slug": "workspace-" + project_id[:8],
                "app_name": meta.get("display_name") or meta.get("name") or "WorkspaceApp",
                "project_id": project_id,
                "bundle_id": meta.get("bundle_id") or "",
                "scheme": scheme or meta.get("scheme") or "",
                "configuration": configuration or "Release",
                "lane": "build",
                "build_unsigned": bool(build_unsigned),
                "build_signed": bool(build_signed),
                "export_method": export_method,
                "backend": backend,
                "status": "queued",
                "created_at": _now_iso(),
                "started_at": None,
                "finished_at": None,
                "xcode_version": "26",
                "runner": "macos-worker" if backend == "macos_worker" else "macos-26",
                "bundle_sha256": export_info["sha256"],
                "bundle_bytes": export_info["size_bytes"],
                "github_run_id": None,
                "github_run_number": None,
                "github_run_url": None,
                "workflow": self.workspace_workflow if backend == "github_actions" else "macos_worker",
                "release_tag": None,
                "release_id": None,
                "failure_reason": None,
                "artifacts": [],
                "provenance": None,
                "notes": notes,
            }
            self._save(job)
            if backend == "github_actions":
                try:
                    self._dispatch_workspace_workflow(job, bundle_zip)
                except BuildError as err:
                    job["status"] = "failed"
                    job["failure_reason"] = err.message
                    job["finished_at"] = _now_iso()
                    self._save(job)
                    raise
            return self._load(build_id)
        except Exception:
            if not os.path.isfile(self._job_path(build_id)):
                shutil.rmtree(jdir, ignore_errors=True)
            raise

    def _dispatch_registry_workflow(self, job: Dict[str, Any]) -> None:
        before_runs = self._gh_request(
            "/repos/%s/actions/workflows/%s/runs?per_page=5"
            % (self.github_repository, self.workflow_file)
        )
        known_ids = {r.get("id") for r in (before_runs.get("workflow_runs") or [])}
        inputs = {
            "app": job["app_slug"],
            "lane": job["lane"],
            "build_unsigned": "true" if job["build_unsigned"] else "false",
            "build_signed": "true" if job["build_signed"] else "false",
            "export_method": job["export_method"],
        }
        self._gh_request(
            "/repos/%s/actions/workflows/%s/dispatches"
            % (self.github_repository, self.workflow_file),
            method="POST",
            payload={"ref": self.workflow_ref, "inputs": inputs},
        )
        self._correlate_github_run(job, self.workflow_file, known_ids)
        self._save(job)

    def _dispatch_workspace_workflow(self, job: Dict[str, Any], bundle_zip: str) -> None:
        if not self.github_configured():
            raise BuildError(503, "GitHub is not configured on this server; use macos_worker backend instead")
        if not self.public_url and not self.transfer_secret:
            raise BuildError(
                503,
                "BOONE_TRANSFER_SECRET is required to encrypt a workspace bundle "
                "before it is staged on GitHub. Set it on the server and as an "
                "Actions secret, or set BOONE_PUBLIC_URL so the runner downloads "
                "the bundle directly.",
            )

        before_runs = self._gh_request(
            "/repos/%s/actions/workflows/%s/runs?per_page=5"
            % (self.github_repository, self.workspace_workflow)
        )
        known_ids = {r.get("id") for r in (before_runs.get("workflow_runs") or [])}

        release_id = None
        if self.public_url:
            transport = "direct_url"
            bundle_url = "%s/api/worker/jobs/%s/bundle" % (self.public_url, job["build_id"])
            release_tag = ""
        else:
            transport = "github_draft"
            bundle_url = ""
            release_tag = "boone-stage-%s" % job["build_id"][:12]
            release = self._gh_request(
                "/repos/%s/releases" % self.github_repository,
                method="POST",
                payload={
                    "tag_name": release_tag,
                    "name": "Boone ephemeral workspace stage " + job["build_id"][:8],
                    "body": "Temporary draft release for build %s; deleted automatically." % job["build_id"],
                    "draft": True,
                    "prerelease": True,
                },
            )
            release_id = release.get("id")
            upload_path = bundle_zip
            asset_name = "workspace.zip"
            enc_path = bundle_zip + ".enc"
            try:
                env = dict(os.environ, TRANSFER_SECRET=self.transfer_secret)
                subprocess.run(
                    [
                        "openssl",
                        "enc",
                        "-aes-256-cbc",
                        "-pbkdf2",
                        "-iter",
                        "100000",
                        "-in",
                        bundle_zip,
                        "-out",
                        enc_path,
                        "-pass",
                        "env:TRANSFER_SECRET",
                    ],
                    check=True,
                    env=env,
                    capture_output=True,
                )
                upload_path = enc_path
                asset_name = "workspace.zip.enc"
                self._gh_stream_upload_release_asset(
                    release["upload_url"], asset_name, upload_path
                )
            except BuildError:
                self._delete_ephemeral_release(release_id, release_tag)
                raise
            except Exception as err:
                self._delete_ephemeral_release(release_id, release_tag)
                raise BuildError(
                    500, "failed to encrypt or upload workspace bundle: %s" % err
                ) from err
            finally:
                if os.path.exists(enc_path):
                    os.unlink(enc_path)
            job["release_tag"] = release_tag
        job["release_id"] = release_id

        inputs = {
            "build_id": job["build_id"],
            "transport": transport,
            "bundle_url": bundle_url,
            "release_tag": release_tag,
            "bundle_id": job.get("bundle_id") or "",
            "scheme": job.get("scheme") or "",
            "configuration": job.get("configuration") or "Release",
            # workflow_dispatch boolean inputs are consumed as the strings
            # "true" / "false" by shell steps. Do not send JSON booleans.
            "build_unsigned": "true" if job["build_unsigned"] else "false",
            "build_signed": "true" if job["build_signed"] else "false",
            "export_method": job["export_method"],
        }
        try:
            self._gh_request(
                "/repos/%s/actions/workflows/%s/dispatches"
                % (self.github_repository, self.workspace_workflow),
                method="POST",
                payload={"ref": self.workflow_ref, "inputs": inputs},
            )
        except BuildError:
            if release_id:
                self._delete_ephemeral_release(release_id, release_tag)
            raise
        self._correlate_github_run(job, self.workspace_workflow, known_ids)
        self._save(job)

    def _delete_ephemeral_release(self, release_id: Optional[int], release_tag: str) -> None:
        if release_id:
            try:
                self._gh_request(
                    "/repos/%s/releases/%s" % (self.github_repository, release_id),
                    method="DELETE",
                )
            except BuildError:
                pass
        if release_tag:
            try:
                self._gh_request(
                    "/repos/%s/git/refs/tags/%s" % (self.github_repository, release_tag),
                    method="DELETE",
                )
            except BuildError:
                pass

    def _cleanup_ephemeral_release(self, job: Dict[str, Any]) -> None:
        tag = job.get("release_tag")
        if not tag:
            return
        self._delete_ephemeral_release(job.get("release_id"), tag)
        job["release_tag"] = None
        job["release_id"] = None

    def _correlate_github_run(
        self, job: Dict[str, Any], workflow_file: str, known_ids: set
    ) -> None:
        import time

        for _ in range(4):
            runs_resp = self._gh_request(
                "/repos/%s/actions/workflows/%s/runs?per_page=8"
                % (self.github_repository, workflow_file)
            )
            for run in runs_resp.get("workflow_runs") or []:
                if run.get("id") not in known_ids:
                    job["github_run_id"] = run.get("id")
                    job["github_run_number"] = run.get("run_number")
                    job["github_run_url"] = run.get("html_url")
                    return
            time.sleep(1.0)

    # ------------------------------------------------------------ Sync & Query

    def list_jobs(self, refresh: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            jobs: List[Dict[str, Any]] = []
            for name in os.listdir(self.builds_dir):
                if not BUILD_ID_RE.fullmatch(name):
                    continue
                try:
                    job = self._load(name)
                    if refresh and job.get("status") in ("queued", "running") and job.get("backend") == "github_actions":
                        job = self.refresh_job(name)
                    jobs.append(job)
                except Exception:
                    continue
            jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
            return jobs

    def get_job(self, build_id: str, refresh: bool = False) -> Dict[str, Any]:
        with self._lock:
            job = self._load(build_id)
            if refresh and job.get("backend") == "github_actions" and job.get("status") in ("queued", "running"):
                return self.refresh_job(build_id)
            return job

    def refresh_job(self, build_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._load(build_id)
            if job.get("backend") != "github_actions" or not self.github_configured():
                return job

            if not job.get("github_run_id"):
                # Attempt late correlation
                runs_resp = self._gh_request(
                    "/repos/%s/actions/workflows/%s/runs?per_page=10"
                    % (self.github_repository, job.get("workflow") or self.workflow_file)
                )
                for run in runs_resp.get("workflow_runs") or []:
                    if run.get("created_at", "") >= job.get("created_at", "")[:19]:
                        job["github_run_id"] = run.get("id")
                        job["github_run_number"] = run.get("run_number")
                        job["github_run_url"] = run.get("html_url")
                        break
            if not job.get("github_run_id"):
                return job

            run_id = job["github_run_id"]
            run = self._gh_request("/repos/%s/actions/runs/%s" % (self.github_repository, run_id))
            gh_status = run.get("status")
            conclusion = run.get("conclusion")
            job["github_run_url"] = run.get("html_url") or job.get("github_run_url")
            job["github_run_number"] = run.get("run_number") or job.get("github_run_number")
            if run.get("run_started_at"):
                job["started_at"] = run.get("run_started_at")

            # Fetch jobs summary for Xcode / runner info and failure details
            jobs_resp = self._gh_request("/repos/%s/actions/runs/%s/jobs" % (self.github_repository, run_id))
            gh_jobs = jobs_resp.get("jobs") or []
            job["steps"] = [
                {
                    "name": gjob.get("name"),
                    "status": gjob.get("status"),
                    "conclusion": gjob.get("conclusion"),
                    "runner_name": gjob.get("runner_name"),
                }
                for gjob in gh_jobs
            ]
            for gjob in gh_jobs:
                labels = gjob.get("labels") or []
                if labels:
                    job["runner"] = labels[0]

            if gh_status in ("queued", "waiting", "pending", "requested"):
                job["status"] = "queued"
            elif gh_status == "in_progress":
                job["status"] = "running"
            elif gh_status == "completed":
                job["finished_at"] = run.get("updated_at") or _now_iso()
                if conclusion == "cancelled":
                    job["status"] = "cancelled"
                    job["failure_reason"] = "GitHub Actions run was cancelled."
                elif conclusion == "success":
                    self._sync_github_artifacts_and_logs(job, run_id, gh_jobs)
                else:
                    job["status"] = "failed"
                    failed_names = [g.get("name") for g in gh_jobs if g.get("conclusion") not in ("success", "skipped", None)]
                    job["failure_reason"] = "GitHub Actions concluded '%s' (%s)." % (
                        conclusion,
                        ", ".join(failed_names) if failed_names else "check logs",
                    )
                    self._fetch_github_logs(job, run_id, gh_jobs)
                self._cleanup_ephemeral_release(job)
            self._save(job)
            return job

    def _fetch_github_logs(self, job: Dict[str, Any], run_id: int, gh_jobs: List[Dict[str, Any]]) -> None:
        log_path = self._log_path(job["build_id"])
        lines: List[str] = []
        for gjob in gh_jobs:
            jid = gjob.get("id")
            if not jid:
                continue
            try:
                text = self._gh_request(
                    "/repos/%s/actions/jobs/%s/logs" % (self.github_repository, jid),
                    accept="*/*",
                )
                if isinstance(text, str):
                    lines.append("=== %s ===\n%s" % (gjob.get("name"), text))
            except BuildError:
                pass
        if lines:
            with open(log_path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines))
            os.chmod(log_path, 0o600)

    def _sync_github_artifacts_and_logs(
        self, job: Dict[str, Any], run_id: int, gh_jobs: List[Dict[str, Any]]
    ) -> None:
        self._fetch_github_logs(job, run_id, gh_jobs)
        arts_resp = self._gh_request("/repos/%s/actions/runs/%s/artifacts" % (self.github_repository, run_id))
        arts = arts_resp.get("artifacts") or []
        art_dir = self._artifacts_dir(job["build_id"])
        stored_artifacts: List[Dict[str, Any]] = []
        verified_ipa = False

        verify_script = os.path.join(SCRIPTS_DIR, "verify-ipa.py")
        for art in arts:
            aname = art.get("name") or "artifact"
            dl_url = art.get("archive_download_url")
            if not dl_url:
                continue
            tmp_zip = os.path.join(art_dir, "dl-%s.zip" % uuid.uuid4().hex[:8])
            try:
                self._gh_stream_download(dl_url, tmp_zip)
                with zipfile.ZipFile(tmp_zip, "r") as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        base = os.path.basename(info.filename)
                        if not base:
                            continue
                        dest = os.path.join(art_dir, base)
                        with zf.open(info, "r") as src, open(dest, "wb") as dst:
                            shutil.copyfileobj(src, dst, length=CHUNK)
                        os.chmod(dest, 0o600)
                        if base == "build.log" and not os.path.isfile(self._log_path(job["build_id"])):
                            shutil.copyfile(dest, self._log_path(job["build_id"]))
                        elif base == "provenance.json":
                            try:
                                with open(dest, "r", encoding="utf-8") as ph:
                                    prov = json.load(ph)
                                job["provenance"] = prov
                                xcode = (prov.get("toolchain") or {}).get("xcode")
                                if xcode:
                                    job["xcode_version"] = xcode
                            except Exception:
                                pass
                        elif base.endswith(".ipa"):
                            proc = subprocess.run(
                                [sys.executable, verify_script, dest],
                                capture_output=True,
                                text=True,
                            )
                            is_valid = proc.returncode == 0
                            sha = _sha256_file(dest)
                            if is_valid:
                                verified_ipa = True
                            stored_artifacts.append(
                                {
                                    "name": base,
                                    "size_bytes": os.path.getsize(dest),
                                    "sha256": sha,
                                    "signed": "signed" in base and "unsigned" not in base,
                                    "verified": is_valid,
                                    "download_path": "/api/builds/%s/artifacts/%s" % (job["build_id"], base),
                                }
                            )
            finally:
                if os.path.exists(tmp_zip):
                    os.unlink(tmp_zip)

        job["artifacts"] = stored_artifacts
        if job.get("lane") == "test-only":
            job["status"] = "succeeded"
        elif verified_ipa:
            job["status"] = "succeeded"
        else:
            job["status"] = "failed"
            job["failure_reason"] = "Workflow completed, but no verified IPA artifact was produced."

    # ------------------------------------------------------------ Actions

    def cancel_job(self, build_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._load(build_id)
            if job.get("status") in ("succeeded", "failed", "cancelled"):
                return job
            if job.get("backend") == "github_actions" and job.get("github_run_id") and self.github_configured():
                self._gh_request(
                    "/repos/%s/actions/runs/%s/cancel"
                    % (self.github_repository, job["github_run_id"]),
                    method="POST",
                )
            job["status"] = "cancelled"
            job["finished_at"] = _now_iso()
            job["failure_reason"] = "Cancelled by user."
            if job.get("release_tag") and self.github_configured():
                self._cleanup_ephemeral_release(job)
            self._save(job)
            return job

    def get_logs(self, build_id: str) -> str:
        with self._lock:
            job = self._load(build_id)
            path = self._log_path(build_id)
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    return handle.read()
            if job.get("backend") == "github_actions" and job.get("github_run_id") and self.github_configured():
                jobs_resp = self._gh_request(
                    "/repos/%s/actions/runs/%s/jobs"
                    % (self.github_repository, job["github_run_id"])
                )
                self._fetch_github_logs(job, job["github_run_id"], jobs_resp.get("jobs") or [])
                if os.path.isfile(path):
                    with open(path, "r", encoding="utf-8", errors="replace") as handle:
                        return handle.read()
            return ""

    def artifact_path(self, build_id: str, filename: str) -> str:
        clean = os.path.basename(filename or "")
        if not clean or clean != filename or clean in (".", ".."):
            raise BuildError(400, "invalid artifact filename")
        with self._lock:
            self._load(build_id)
            path = os.path.join(self._artifacts_dir(build_id), clean)
            if not os.path.isfile(path):
                raise BuildError(404, "artifact %s not found" % clean)
            return path

    # ------------------------------------------------------------ Mac Worker API

    def claim_worker_job(self, worker_name: str = "macos-worker") -> Optional[Dict[str, Any]]:
        with self._lock:
            for name in sorted(os.listdir(self.builds_dir)):
                if not BUILD_ID_RE.fullmatch(name):
                    continue
                job = self._load(name)
                if job.get("backend") == "macos_worker" and job.get("status") == "queued":
                    job["status"] = "running"
                    job["started_at"] = _now_iso()
                    job["runner"] = worker_name
                    self._save(job)
                    return job
            return None

    def worker_bundle_path(self, build_id: str) -> str:
        with self._lock:
            self._load(build_id)
            path = self._bundle_path(build_id)
            if not os.path.isfile(path):
                raise BuildError(404, "source bundle not found for build %s" % build_id)
            return path

    def append_worker_logs(self, build_id: str, text: str) -> None:
        with self._lock:
            self._load(build_id)
            path = self._log_path(build_id)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(text)
            os.chmod(path, 0o600)

    def store_worker_artifact(self, build_id: str, filename: str, stream: Any, length: int) -> Dict[str, Any]:
        clean = os.path.basename(filename or "output.ipa")
        if not clean or clean != filename:
            raise BuildError(400, "invalid artifact name")
        with self._lock:
            job = self._load(build_id)
            dest = os.path.join(self._artifacts_dir(build_id), clean)
            tmp = dest + ".part"
            digest = hashlib.sha256()
            written = 0
            with open(tmp, "wb") as handle:
                while written < length:
                    block = stream.read(min(CHUNK, length - written))
                    if not block:
                        break
                    digest.update(block)
                    handle.write(block)
                    written += len(block)
            if written != length:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise BuildError(400, "truncated artifact upload")
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
            sha = digest.hexdigest()
            verified = True
            if clean.endswith(".ipa"):
                proc = subprocess.run(
                    [sys.executable, os.path.join(SCRIPTS_DIR, "verify-ipa.py"), dest],
                    capture_output=True,
                    text=True,
                )
                verified = proc.returncode == 0
                entry = {
                    "name": clean,
                    "size_bytes": written,
                    "sha256": sha,
                    "signed": "signed" in clean and "unsigned" not in clean,
                    "verified": verified,
                    "download_path": "/api/builds/%s/artifacts/%s" % (build_id, clean),
                }
                artifacts = [a for a in (job.get("artifacts") or []) if a.get("name") != clean]
                artifacts.append(entry)
                job["artifacts"] = artifacts
                self._save(job)
                return entry
            return {"name": clean, "size_bytes": written, "sha256": sha}

    def complete_worker_job(
        self,
        build_id: str,
        success: bool,
        xcode_version: str = "",
        failure_reason: Optional[str] = None,
        provenance: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            job = self._load(build_id)
            if job.get("status") == "cancelled":
                return job
            job["finished_at"] = _now_iso()
            if xcode_version:
                job["xcode_version"] = xcode_version
            if provenance:
                job["provenance"] = provenance
            has_verified_ipa = any(a.get("verified") for a in (job.get("artifacts") or []))
            if success and has_verified_ipa:
                job["status"] = "succeeded"
                job["failure_reason"] = None
            else:
                job["status"] = "failed"
                job["failure_reason"] = failure_reason or (
                    "Build finished without a verified IPA artifact." if success else "Xcode build failed."
                )
            self._save(job)
            return job
