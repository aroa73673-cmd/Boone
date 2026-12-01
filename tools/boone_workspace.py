#!/usr/bin/env python3
"""Isolated project workspace for inspection, modification, snapshots and audit logs."""

from __future__ import annotations

import datetime
import difflib
import hashlib
import json
import os
import plistlib
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
from typing import Any, Dict, List, Optional

import boone_analyzer  # noqa: E402
import boone_reconstruct  # noqa: E402
import boone_storage  # noqa: E402

PROJECT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SNAPSHOT_ID_RE = re.compile(r"^snap-[0-9]{4}$")
BUNDLE_ID_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$"
)
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
MIN_IOS_RE = re.compile(r"^[0-9]{1,2}(\.[0-9]{1,2}){0,2}$")
SETTING_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
SAFE_ASSET_EXTS = (".png", ".jpg", ".jpeg", ".pdf", ".svg", ".json", ".plist", ".strings")
MAX_TEXT_READ_BYTES = 1024 * 1024
MAX_WORKSPACE_EXTRACT_BYTES = 4 * 1024 * 1024 * 1024


class WorkspaceError(Exception):
    """Base workspace error."""


class WorkspaceNotFound(WorkspaceError):
    """Project or snapshot not found."""


class WorkspaceInvalid(WorkspaceError):
    """Invalid input, unsafe path, or unsupported operation."""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: str, payload: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".ws-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, default=str)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _safe_rel_path(root: str, rel_path: str) -> str:
    if not rel_path or "\x00" in rel_path:
        raise WorkspaceInvalid("invalid relative path")
    cleaned = rel_path.replace("\\", "/").lstrip("/")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        raise WorkspaceInvalid("path traversal is not permitted: %r" % rel_path)
    real_root = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(real_root, *parts))
    if candidate != real_root and not candidate.startswith(real_root + os.sep):
        raise WorkspaceInvalid("path escapes workspace root")
    return candidate


def _detect_project_layout(files_dir: str) -> Dict[str, Any]:
    xcodeprojs: List[str] = []
    workspaces: List[str] = []
    schemes: List[str] = []
    info_plists: List[str] = []
    pbx_meta: Dict[str, Any] = {}

    for root, dirs, files in os.walk(files_dir):
        dirs.sort()
        files.sort()
        rel_dir = os.path.relpath(root, files_dir)
        for dname in list(dirs):
            rel = os.path.join(rel_dir, dname) if rel_dir != "." else dname
            if dname.endswith(".xcworkspace") and ".xcodeproj" not in rel:
                workspaces.append(rel.replace("\\", "/"))
            elif dname.endswith(".xcodeproj"):
                xcodeprojs.append(rel.replace("\\", "/"))
        for fname in files:
            rel = os.path.join(rel_dir, fname) if rel_dir != "." else fname
            rel_norm = rel.replace("\\", "/")
            if fname.endswith(".xcscheme"):
                schemes.append(fname[:-9])
            elif fname == "Info.plist" and "/Pods/" not in rel_norm and ".xcodeproj/" not in rel_norm:
                info_plists.append(rel_norm)

    xcodeprojs.sort(key=lambda p: (p.count("/"), len(p)))
    workspaces.sort(key=lambda p: (p.count("/"), len(p)))
    info_plists.sort(key=lambda p: (p.count("/"), len(p)))

    if xcodeprojs:
        pbx_file = os.path.join(files_dir, xcodeprojs[0], "project.pbxproj")
        if os.path.isfile(pbx_file):
            with open(pbx_file, "r", encoding="utf-8", errors="replace") as handle:
                pbx_meta = boone_analyzer._parse_pbxproj_summary(handle.read())

    scheme = (schemes or pbx_meta.get("targets") or [""])[0]
    return {
        "project_path": xcodeprojs[0] if xcodeprojs else "",
        "workspace_path": workspaces[0] if workspaces else "",
        "scheme": scheme,
        "schemes": sorted(set(schemes or pbx_meta.get("targets") or [])),
        "info_plists": info_plists,
        "bundle_id": (pbx_meta.get("bundle_ids") or [""])[0],
        "version": (pbx_meta.get("versions") or [""])[0],
        "build_number": (pbx_meta.get("builds") or [""])[0],
        "min_ios": (pbx_meta.get("min_ios") or [""])[0],
        "display_name": (pbx_meta.get("product_names") or pbx_meta.get("targets") or [""])[0],
    }


def _rewrite_pbxproj_setting(text: str, key: str, value: str) -> str:
    quoted = '"%s"' % value if re.search(r"[^A-Za-z0-9._-]", value) else value
    pattern = re.compile(r"(%s\s*=\s*)([^;\n]+)(;)" % re.escape(key))
    if pattern.search(text):
        return pattern.sub(lambda m: m.group(1) + quoted + m.group(3), text)
    # Insert into XCBuildConfiguration buildSettings blocks if absent
    insert_pat = re.compile(r"(isa = XCBuildConfiguration;\s*buildSettings = \{)")
    return insert_pat.sub(r"\1\n\t\t\t\t%s = %s;" % (key, quoted), text)


class WorkspaceManager:
    """Manages isolated editable project workspaces, snapshots, and audit trails."""

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)
        self.base_dir = os.path.join(self.root, "workspace")
        os.makedirs(self.base_dir, mode=0o700, exist_ok=True)
        self._lock = threading.RLock()

    def _project_dir(self, project_id: str) -> str:
        if not PROJECT_ID_RE.fullmatch(project_id or ""):
            raise WorkspaceInvalid("invalid project id")
        return os.path.join(self.base_dir, project_id)

    def _meta_path(self, project_id: str) -> str:
        return os.path.join(self._project_dir(project_id), "project.json")

    def _files_dir(self, project_id: str) -> str:
        return os.path.join(self._project_dir(project_id), "files")

    def _snapshots_dir(self, project_id: str) -> str:
        return os.path.join(self._project_dir(project_id), "snapshots")

    def _original_dir(self, project_id: str) -> str:
        return os.path.join(self._project_dir(project_id), "original")

    def _output_dir(self, project_id: str) -> str:
        return os.path.join(self._project_dir(project_id), "output")

    def _audit_path(self, project_id: str) -> str:
        return os.path.join(self._project_dir(project_id), "audit.jsonl")

    def _load_meta(self, project_id: str) -> Dict[str, Any]:
        path = self._meta_path(project_id)
        if not os.path.isfile(path):
            raise WorkspaceNotFound("workspace project %s not found" % project_id)
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _save_meta(self, project_id: str, meta: Dict[str, Any]) -> None:
        meta["updated_at"] = _now_iso()
        _atomic_json(self._meta_path(project_id), meta)

    def _append_audit(
        self,
        project_id: str,
        action: str,
        actor: str = "user",
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        entry = {
            "timestamp": _now_iso(),
            "action": action,
            "actor": actor,
            "details": details or {},
        }
        with open(self._audit_path(project_id), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, default=str) + "\n")
        os.chmod(self._audit_path(project_id), 0o600)

    def get_project(self, project_id: str) -> Dict[str, Any]:
        with self._lock:
            return self._load_meta(project_id)

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._lock:
            results: List[Dict[str, Any]] = []
            for name in os.listdir(self.base_dir):
                if not PROJECT_ID_RE.fullmatch(name):
                    continue
                try:
                    results.append(self._load_meta(name))
                except (OSError, ValueError, WorkspaceError):
                    continue
            results.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
            return results

    def delete_project(self, project_id: str) -> bool:
        with self._lock:
            pdir = self._project_dir(project_id)
            if not os.path.isdir(pdir):
                return False
            shutil.rmtree(pdir)
            return True

    def import_upload(
        self,
        store: boone_storage.UploadStore,
        upload_id: str,
        name: Optional[str] = None,
    ) -> Dict[str, Any]:
        try:
            record = store.get(upload_id)
            blob_path = store.blob_path(upload_id)
        except boone_storage.StorageError as exc:
            raise WorkspaceNotFound(str(exc)) from exc

        try:
            report = boone_analyzer.analyze_package(blob_path)
        except boone_analyzer.UnsafeArchive as exc:
            raise WorkspaceInvalid("unsafe archive refused: %s" % exc) from exc
        except boone_analyzer.ArchiveError as exc:
            raise WorkspaceInvalid("unreadable archive: %s" % exc) from exc

        if (report.get("archive") or {}).get("safe") is False:
            raise WorkspaceInvalid("archive failed safety validation")

        project_id = uuid.uuid4().hex
        pdir = self._project_dir(project_id)
        files_dir = self._files_dir(project_id)
        orig_dir = self._original_dir(project_id)
        snaps_dir = self._snapshots_dir(project_id)
        out_dir = self._output_dir(project_id)

        with self._lock:
            for d in (pdir, files_dir, orig_dir, snaps_dir, out_dir):
                os.makedirs(d, mode=0o700, exist_ok=True)
            try:
                orig_copy = os.path.join(orig_dir, "original.bin")
                shutil.copyfile(blob_path, orig_copy)
                os.chmod(orig_copy, 0o400)

                capabilities = report.get("capabilities") or {}
                package_kind = report.get("package_kind", "unknown")
                if capabilities.get("source_available"):
                    boone_analyzer.safe_extract_zip(
                        blob_path,
                        files_dir,
                        max_total_bytes=MAX_WORKSPACE_EXTRACT_BYTES,
                        reject_high_ratio=True,
                    )
                    # Unwrap single top-level container directory if it holds the xcodeproj
                    top_entries = [
                        e for e in os.listdir(files_dir) if e != "__MACOSX"
                    ]
                    if len(top_entries) == 1:
                        only = os.path.join(files_dir, top_entries[0])
                        if os.path.isdir(only) and not only.endswith((".xcodeproj", ".xcworkspace")):
                            inner_items = os.listdir(only)
                            if any(
                                i.endswith((".xcodeproj", ".xcworkspace")) or i == "Package.swift"
                                for i in inner_items
                            ):
                                for item in inner_items:
                                    shutil.move(os.path.join(only, item), os.path.join(files_dir, item))
                                os.rmdir(only)

                layout = _detect_project_layout(files_dir) if capabilities.get("source_available") else {}
                app_info = report.get("app") or {}
                project_name = (
                    name
                    or app_info.get("display_name")
                    or app_info.get("bundle_name")
                    or layout.get("display_name")
                    or os.path.splitext(record.filename)[0]
                    or "ImportedProject"
                )
                meta: Dict[str, Any] = {
                    "project_id": project_id,
                    "name": project_name,
                    "source_upload_id": upload_id,
                    "source_filename": record.filename,
                    "source_sha256": record.sha256,
                    "source_size_bytes": record.size_bytes,
                    "package_kind": package_kind,
                    "capabilities": capabilities,
                    "bundle_id": app_info.get("bundle_id") or layout.get("bundle_id") or "",
                    "display_name": app_info.get("display_name") or app_info.get("bundle_name") or project_name,
                    "version": app_info.get("version") or layout.get("version") or "1.0.0",
                    "build_number": app_info.get("build") or layout.get("build_number") or "1",
                    "min_ios": app_info.get("minimum_version") or layout.get("min_ios") or "17.0",
                    "project_path": layout.get("project_path", ""),
                    "workspace_path": layout.get("workspace_path", ""),
                    "scheme": layout.get("scheme", ""),
                    "schemes": layout.get("schemes", []),
                    "info_plists": layout.get("info_plists", []),
                    "created_at": _now_iso(),
                    "updated_at": _now_iso(),
                    "snapshots": [],
                    "report_summary": {
                        "warnings": report.get("warnings", []),
                        "errors": report.get("errors", []),
                        "conclusions": report.get("conclusions", []),
                        "project": report.get("project", {}),
                    },
                }
                self._save_meta(project_id, meta)
                self._append_audit(
                    project_id,
                    "import_upload",
                    actor="user",
                    details={
                        "upload_id": upload_id,
                        "filename": record.filename,
                        "sha256": record.sha256,
                        "package_kind": package_kind,
                    },
                )
                if capabilities.get("source_available"):
                    self.create_snapshot(project_id, label="baseline-import", actor="system")
                return self._load_meta(project_id)
            except Exception:
                shutil.rmtree(pdir, ignore_errors=True)
                raise

    def create_from_spec(self, spec_dict: Dict[str, Any]) -> Dict[str, Any]:
        try:
            spec = boone_reconstruct.spec_from_dict(spec_dict)
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkspaceInvalid("invalid spec: %s" % exc) from exc

        project_id = uuid.uuid4().hex
        pdir = self._project_dir(project_id)
        files_dir = self._files_dir(project_id)
        orig_dir = self._original_dir(project_id)
        snaps_dir = self._snapshots_dir(project_id)
        out_dir = self._output_dir(project_id)

        with self._lock:
            for d in (pdir, files_dir, orig_dir, snaps_dir, out_dir):
                os.makedirs(d, mode=0o700, exist_ok=True)
            try:
                manifest = boone_reconstruct.generate(spec, files_dir)
                problems = boone_reconstruct.validate_project(files_dir)
                if problems:
                    raise WorkspaceInvalid("generated project invalid: %s" % "; ".join(problems))
                layout = _detect_project_layout(files_dir)
                meta: Dict[str, Any] = {
                    "project_id": project_id,
                    "name": spec.display,
                    "source_upload_id": None,
                    "source_filename": None,
                    "source_sha256": None,
                    "source_size_bytes": 0,
                    "package_kind": "xcode_project",
                    "capabilities": {
                        "source_available": True,
                        "rebuildable": True,
                        "inspect_only": False,
                        "patch_possible": True,
                        "limitations": [
                            "Clean-room generated SwiftUI project. Requires macOS Xcode runner to build an IPA."
                        ],
                    },
                    "bundle_id": spec.bundle_id,
                    "display_name": spec.display,
                    "version": "1.0.0",
                    "build_number": "1",
                    "min_ios": spec.minimum_ios,
                    "project_path": layout.get("project_path", ""),
                    "workspace_path": layout.get("workspace_path", ""),
                    "scheme": layout.get("scheme", manifest["module"]),
                    "schemes": layout.get("schemes", [manifest["module"]]),
                    "info_plists": layout.get("info_plists", []),
                    "created_at": _now_iso(),
                    "updated_at": _now_iso(),
                    "snapshots": [],
                    "report_summary": {"disclaimer": manifest["disclaimer"]},
                }
                self._save_meta(project_id, meta)
                self._append_audit(
                    project_id,
                    "create_from_spec",
                    actor="user",
                    details={"module": manifest["module"], "bundle_id": spec.bundle_id},
                )
                self.create_snapshot(project_id, label="baseline-generated", actor="system")
                return self._load_meta(project_id)
            except Exception:
                shutil.rmtree(pdir, ignore_errors=True)
                raise

    def list_files(self, project_id: str, max_entries: int = 2000) -> List[Dict[str, Any]]:
        with self._lock:
            self._load_meta(project_id)
            files_dir = self._files_dir(project_id)
            entries: List[Dict[str, Any]] = []
            if not os.path.isdir(files_dir):
                return entries
            for root, dirs, files in os.walk(files_dir):
                dirs.sort()
                files.sort()
                for fname in files:
                    full = os.path.join(root, fname)
                    rel = os.path.relpath(full, files_dir).replace("\\", "/")
                    ext = os.path.splitext(fname)[1].lower()
                    entries.append(
                        {
                            "path": rel,
                            "size_bytes": os.path.getsize(full),
                            "editable": ext
                            in (
                                ".swift",
                                ".m",
                                ".mm",
                                ".h",
                                ".c",
                                ".cpp",
                                ".plist",
                                ".pbxproj",
                                ".json",
                                ".yml",
                                ".yaml",
                                ".md",
                                ".txt",
                                ".strings",
                                ".entitlements",
                                ".xcconfig",
                            ),
                        }
                    )
                    if len(entries) >= max_entries:
                        return entries
            return entries

    def read_file(self, project_id: str, rel_path: str) -> Dict[str, Any]:
        with self._lock:
            self._load_meta(project_id)
            target = _safe_rel_path(self._files_dir(project_id), rel_path)
            if not os.path.isfile(target):
                raise WorkspaceNotFound("file not found: %s" % rel_path)
            size = os.path.getsize(target)
            if size > MAX_TEXT_READ_BYTES:
                raise WorkspaceInvalid(
                    "file %s (%d bytes) exceeds text read limit (%d bytes)"
                    % (rel_path, size, MAX_TEXT_READ_BYTES)
                )
            with open(target, "rb") as handle:
                raw = handle.read()
            if b"\x00" in raw[:4096]:
                raise WorkspaceInvalid("file %s appears to be binary" % rel_path)
            return {
                "path": rel_path.replace("\\", "/").lstrip("/"),
                "size_bytes": len(raw),
                "content": raw.decode("utf-8", "replace"),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }

    def write_file(
        self,
        project_id: str,
        rel_path: str,
        content: str,
        actor: str = "user",
        reason: str = "",
        auto_snapshot: bool = True,
    ) -> Dict[str, Any]:
        with self._lock:
            meta = self._load_meta(project_id)
            if not (meta.get("capabilities") or {}).get("source_available"):
                raise WorkspaceInvalid(
                    "this project has no editable source code; use metadata patching instead"
                )
            target = _safe_rel_path(self._files_dir(project_id), rel_path)
            if auto_snapshot:
                self.create_snapshot(project_id, label="before edit %s" % os.path.basename(rel_path), actor=actor)
                # create_snapshot persists its own metadata. Reload so this save cannot drop that entry.
                meta = self._load_meta(project_id)
            before = ""
            if os.path.isfile(target):
                with open(target, "r", encoding="utf-8", errors="replace") as handle:
                    before = handle.read()
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".edit-", dir=os.path.dirname(target))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content)
                os.chmod(tmp, 0o600)
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            diff_lines = list(
                difflib.unified_diff(
                    before.splitlines(),
                    content.splitlines(),
                    fromfile="a/" + rel_path,
                    tofile="b/" + rel_path,
                    lineterm="",
                )
            )
            self._save_meta(project_id, meta)
            self._append_audit(
                project_id,
                "write_file",
                actor=actor,
                details={
                    "path": rel_path,
                    "reason": reason,
                    "diff_lines": len(diff_lines),
                    "diff_preview": "\n".join(diff_lines[:60]),
                },
            )
            return {
                "path": rel_path,
                "size_bytes": len(content.encode("utf-8")),
                "diff_preview": "\n".join(diff_lines[:60]),
            }

    def update_config(
        self,
        project_id: str,
        display_name: Optional[str] = None,
        bundle_id: Optional[str] = None,
        version: Optional[str] = None,
        build_number: Optional[str] = None,
        min_ios: Optional[str] = None,
        build_settings: Optional[Dict[str, str]] = None,
        actor: str = "user",
    ) -> Dict[str, Any]:
        with self._lock:
            meta = self._load_meta(project_id)
            if not (meta.get("capabilities") or {}).get("source_available"):
                raise WorkspaceInvalid("no editable source project; use /patch-ipa for binary IPAs")
            if bundle_id is not None and not BUNDLE_ID_RE.fullmatch(bundle_id):
                raise WorkspaceInvalid("invalid bundle_id %r" % bundle_id)
            if version is not None and not VERSION_RE.fullmatch(version):
                raise WorkspaceInvalid("invalid version %r" % version)
            if build_number is not None and not VERSION_RE.fullmatch(build_number):
                raise WorkspaceInvalid("invalid build_number %r" % build_number)
            if min_ios is not None and not MIN_IOS_RE.fullmatch(min_ios):
                raise WorkspaceInvalid("invalid min_ios %r" % min_ios)
            if build_settings is not None:
                if not isinstance(build_settings, dict):
                    raise WorkspaceInvalid("build_settings must be an object")
                for k, v in build_settings.items():
                    if not SETTING_KEY_RE.fullmatch(str(k)):
                        raise WorkspaceInvalid("invalid build setting key %r" % k)
                    if any(ch in str(v) for ch in ("\n", "\r", ";", "{", "}")):
                        raise WorkspaceInvalid("unsafe character in build setting %s" % k)

            self.create_snapshot(project_id, label="before config update", actor=actor)
            meta = self._load_meta(project_id)
            files_dir = self._files_dir(project_id)
            changed_files: List[str] = []

            # Update Info.plist files
            for rel_plist in meta.get("info_plists") or []:
                full = _safe_rel_path(files_dir, rel_plist)
                if not os.path.isfile(full):
                    continue
                with open(full, "rb") as handle:
                    raw = handle.read()
                fmt = plistlib.FMT_BINARY if raw.startswith(b"bplist") else plistlib.FMT_XML
                data = plistlib.loads(raw)
                if not isinstance(data, dict):
                    continue
                if display_name is not None:
                    data["CFBundleDisplayName"] = display_name
                    data["CFBundleName"] = display_name
                if bundle_id is not None and not str(data.get("CFBundleIdentifier", "")).startswith("$("):
                    data["CFBundleIdentifier"] = bundle_id
                if version is not None and not str(data.get("CFBundleShortVersionString", "")).startswith("$("):
                    data["CFBundleShortVersionString"] = version
                if build_number is not None and not str(data.get("CFBundleVersion", "")).startswith("$("):
                    data["CFBundleVersion"] = build_number
                if min_ios is not None and "MinimumOSVersion" in data:
                    data["MinimumOSVersion"] = min_ios
                with open(full, "wb") as handle:
                    plistlib.dump(data, handle, fmt=fmt)
                changed_files.append(rel_plist)

            # Update project.pbxproj
            if meta.get("project_path"):
                pbx_rel = meta["project_path"].rstrip("/") + "/project.pbxproj"
                pbx_full = _safe_rel_path(files_dir, pbx_rel)
                if os.path.isfile(pbx_full):
                    with open(pbx_full, "r", encoding="utf-8", errors="replace") as handle:
                        pbx_text = handle.read()
                    if bundle_id is not None:
                        pbx_text = _rewrite_pbxproj_setting(pbx_text, "PRODUCT_BUNDLE_IDENTIFIER", bundle_id)
                    if version is not None:
                        pbx_text = _rewrite_pbxproj_setting(pbx_text, "MARKETING_VERSION", version)
                    if build_number is not None:
                        pbx_text = _rewrite_pbxproj_setting(pbx_text, "CURRENT_PROJECT_VERSION", build_number)
                    if min_ios is not None:
                        pbx_text = _rewrite_pbxproj_setting(pbx_text, "IPHONEOS_DEPLOYMENT_TARGET", min_ios)
                    if display_name is not None:
                        pbx_text = _rewrite_pbxproj_setting(pbx_text, "INFOPLIST_KEY_CFBundleDisplayName", display_name)
                    for k, v in (build_settings or {}).items():
                        pbx_text = _rewrite_pbxproj_setting(pbx_text, str(k), str(v))
                    with open(pbx_full, "w", encoding="utf-8") as handle:
                        handle.write(pbx_text)
                    changed_files.append(pbx_rel)

            if display_name is not None:
                meta["display_name"] = display_name
                meta["name"] = display_name
            if bundle_id is not None:
                meta["bundle_id"] = bundle_id
            if version is not None:
                meta["version"] = version
            if build_number is not None:
                meta["build_number"] = build_number
            if min_ios is not None:
                meta["min_ios"] = min_ios

            self._save_meta(project_id, meta)
            self._append_audit(
                project_id,
                "update_config",
                actor=actor,
                details={
                    "display_name": display_name,
                    "bundle_id": bundle_id,
                    "version": version,
                    "build_number": build_number,
                    "min_ios": min_ios,
                    "build_settings": build_settings or {},
                    "changed_files": changed_files,
                },
            )
            return meta

    def replace_asset(
        self,
        project_id: str,
        rel_path: str,
        content_bytes: bytes,
        actor: str = "user",
    ) -> Dict[str, Any]:
        with self._lock:
            meta = self._load_meta(project_id)
            if not (meta.get("capabilities") or {}).get("source_available"):
                raise WorkspaceInvalid("no editable source directory")
            ext = os.path.splitext(rel_path)[1].lower()
            if ext not in SAFE_ASSET_EXTS:
                raise WorkspaceInvalid("unsupported asset extension %r" % ext)
            target = _safe_rel_path(self._files_dir(project_id), rel_path)
            self.create_snapshot(project_id, label="before asset %s" % os.path.basename(rel_path), actor=actor)
            meta = self._load_meta(project_id)
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(content_bytes)
            os.chmod(target, 0o600)
            digest = hashlib.sha256(content_bytes).hexdigest()
            self._save_meta(project_id, meta)
            self._append_audit(
                project_id,
                "replace_asset",
                actor=actor,
                details={"path": rel_path, "size_bytes": len(content_bytes), "sha256": digest},
            )
            return {"path": rel_path, "size_bytes": len(content_bytes), "sha256": digest}

    def patch_ipa(
        self,
        project_id: str,
        display_name: Optional[str] = None,
        bundle_id: Optional[str] = None,
        version: Optional[str] = None,
        build_number: Optional[str] = None,
        actor: str = "user",
    ) -> Dict[str, Any]:
        with self._lock:
            meta = self._load_meta(project_id)
            if meta.get("package_kind") != "ipa":
                raise WorkspaceInvalid("patch_ipa applies only to IPA packages")
            orig_ipa = os.path.join(self._original_dir(project_id), "original.bin")
            if not os.path.isfile(orig_ipa):
                raise WorkspaceNotFound("original IPA missing")
            if bundle_id is not None and not BUNDLE_ID_RE.fullmatch(bundle_id):
                raise WorkspaceInvalid("invalid bundle_id %r" % bundle_id)

            boone_analyzer.inspect_archive(orig_ipa)
            out_dir = self._output_dir(project_id)
            os.makedirs(out_dir, mode=0o700, exist_ok=True)
            out_name = "patched-%s-unsigned.ipa" % datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
            out_path = os.path.join(out_dir, out_name)

            with zipfile.ZipFile(orig_ipa, "r") as zin, zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
                prefix = boone_analyzer._bundle_prefix([i.filename for i in zin.infolist()])
                if not prefix:
                    raise WorkspaceInvalid("no Payload/*.app in IPA")
                plist_name = prefix + "Info.plist"
                for info in zin.infolist():
                    if info.filename.startswith(prefix + "_CodeSignature/") or info.filename == prefix + "embedded.mobileprovision":
                        # Old signature/profile would be invalid after modifying Info.plist
                        continue
                    data = zin.read(info.filename)
                    if info.filename == plist_name:
                        fmt = plistlib.FMT_BINARY if data.startswith(b"bplist") else plistlib.FMT_XML
                        parsed = plistlib.loads(data)
                        if display_name is not None:
                            parsed["CFBundleDisplayName"] = display_name
                            parsed["CFBundleName"] = display_name
                        if bundle_id is not None:
                            parsed["CFBundleIdentifier"] = bundle_id
                        if version is not None:
                            parsed["CFBundleShortVersionString"] = version
                        if build_number is not None:
                            parsed["CFBundleVersion"] = build_number
                        data = plistlib.dumps(parsed, fmt=fmt)
                    zout.writestr(info, data)
            os.chmod(out_path, 0o600)

            digest = boone_analyzer._hash_file(out_path, "sha256")
            size = os.path.getsize(out_path)
            self._append_audit(
                project_id,
                "patch_ipa",
                actor=actor,
                details={
                    "output_file": out_name,
                    "sha256": digest,
                    "size_bytes": size,
                    "display_name": display_name,
                    "bundle_id": bundle_id,
                    "version": version,
                    "build_number": build_number,
                    "note": "Unsigned patched IPA; must be re-signed before iOS installation.",
                },
            )
            return {
                "filename": out_name,
                "path": out_path,
                "sha256": digest,
                "size_bytes": size,
                "signed": False,
                "note": "Patched IPA is unsigned (original code signature stripped after Info.plist modification). Re-sign before installing on iOS.",
            }

    def create_snapshot(
        self, project_id: str, label: str = "manual", actor: str = "user"
    ) -> Dict[str, Any]:
        with self._lock:
            meta = self._load_meta(project_id)
            snaps_dir = self._snapshots_dir(project_id)
            existing = meta.get("snapshots") or []
            n = len(existing) + 1
            while True:
                snap_id = "snap-%04d" % n
                target = os.path.join(snaps_dir, snap_id)
                if not os.path.exists(target):
                    break
                n += 1
            files_dir = self._files_dir(project_id)
            if os.path.isdir(files_dir):
                shutil.copytree(files_dir, target)
            else:
                os.makedirs(target, mode=0o700, exist_ok=True)
            entry = {
                "snapshot_id": snap_id,
                "label": str(label)[:120],
                "actor": actor,
                "created_at": _now_iso(),
            }
            existing.append(entry)
            meta["snapshots"] = existing
            self._save_meta(project_id, meta)
            self._append_audit(project_id, "create_snapshot", actor=actor, details=entry)
            return entry

    def restore_snapshot(
        self, project_id: str, snapshot_id: str, actor: str = "user"
    ) -> Dict[str, Any]:
        with self._lock:
            if not SNAPSHOT_ID_RE.fullmatch(snapshot_id or ""):
                raise WorkspaceInvalid("invalid snapshot id")
            meta = self._load_meta(project_id)
            snap_path = os.path.join(self._snapshots_dir(project_id), snapshot_id)
            if not os.path.isdir(snap_path):
                raise WorkspaceNotFound("snapshot %s not found" % snapshot_id)
            self.create_snapshot(project_id, label="before restore %s" % snapshot_id, actor=actor)
            meta = self._load_meta(project_id)
            files_dir = self._files_dir(project_id)
            shutil.rmtree(files_dir, ignore_errors=True)
            shutil.copytree(snap_path, files_dir)
            layout = _detect_project_layout(files_dir)
            meta["bundle_id"] = layout.get("bundle_id") or meta.get("bundle_id", "")
            meta["version"] = layout.get("version") or meta.get("version", "")
            meta["build_number"] = layout.get("build_number") or meta.get("build_number", "")
            meta["min_ios"] = layout.get("min_ios") or meta.get("min_ios", "")
            self._save_meta(project_id, meta)
            self._append_audit(
                project_id,
                "restore_snapshot",
                actor=actor,
                details={"snapshot_id": snapshot_id},
            )
            return meta

    def get_audit_log(self, project_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            self._load_meta(project_id)
            path = self._audit_path(project_id)
            if not os.path.isfile(path):
                return []
            items: List[Dict[str, Any]] = []
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line:
                        items.append(json.loads(line))
            return items

    def export_project_zip(self, project_id: str, dest_zip_path: str) -> Dict[str, Any]:
        with self._lock:
            meta = self._load_meta(project_id)
            files_dir = self._files_dir(project_id)
            if not os.path.isdir(files_dir) or not os.listdir(files_dir):
                raise WorkspaceInvalid("workspace has no source files to export")
            fd, tmp = tempfile.mkstemp(prefix="export-", suffix=".zip", dir=os.path.dirname(dest_zip_path))
            os.close(fd)
            count = 0
            try:
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                    for root, dirs, files in os.walk(files_dir):
                        dirs.sort()
                        files.sort()
                        for fname in files:
                            full = os.path.join(root, fname)
                            rel = os.path.relpath(full, files_dir).replace("\\", "/")
                            fsize = os.path.getsize(full)
                            comp = zipfile.ZIP_STORED if fsize > 1024 * 1024 else zipfile.ZIP_DEFLATED
                            zf.write(full, rel, compress_type=comp)
                            count += 1
                os.chmod(tmp, 0o600)
                os.replace(tmp, dest_zip_path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            digest = boone_analyzer._hash_file(dest_zip_path, "sha256")
            return {
                "project_id": project_id,
                "name": meta.get("name"),
                "file_count": count,
                "size_bytes": os.path.getsize(dest_zip_path),
                "sha256": digest,
            }
