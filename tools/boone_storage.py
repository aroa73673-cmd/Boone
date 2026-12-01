#!/usr/bin/env python3
"""Private, expiring storage for uploaded IPA files.

Design decisions, and why:

*   **Uploads are never public.** Files live under a private root outside any
    web-served directory. The server hands out opaque identifiers; there is no
    URL that maps to a filesystem path.
*   **Identifiers are generated, never supplied.** An upload id is a random
    128-bit hex string. Because the id is never taken from a request, path
    traversal through the id is impossible by construction.
*   **Every write is verified.** The streaming writer hashes as it copies and
    the finalise step refuses the upload when the caller's SHA-256 disagrees.
*   **Expiry is enforced on read as well as on sweep.** A record whose expiry
    has passed is treated as gone even before the sweeper deletes it, so a
    missed sweep cannot resurrect a stale file.
*   **Deletion is best-effort but audited.** ``sweep`` removes expired records
    and reports what it removed, so a cron job or the server's own timer can
    call it and log the result.

Standard library only.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
CHUNK = 1024 * 1024


class StorageError(Exception):
    """A storage operation failed."""


class UploadNotFound(StorageError):
    """No upload exists for that id (or it has expired)."""


class UploadRejected(StorageError):
    """The upload violates a limit or a verification check."""


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse_iso(value: str) -> datetime.datetime:
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


@dataclass
class UploadRecord:
    upload_id: str
    filename: str
    declared_size: int
    created_at: str
    expires_at: str
    state: str = "pending"  # pending | complete | failed
    sha256: Optional[str] = None
    size_bytes: int = 0
    verified: bool = False
    error: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "upload_id": self.upload_id,
            "filename": self.filename,
            "declared_size": self.declared_size,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "state": self.state,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "verified": self.verified,
            "error": self.error,
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UploadRecord":
        return cls(
            upload_id=data["upload_id"],
            filename=data.get("filename", "upload.ipa"),
            declared_size=int(data.get("declared_size", 0)),
            created_at=data.get("created_at", _iso(_now())),
            expires_at=data.get("expires_at", _iso(_now())),
            state=data.get("state", "pending"),
            sha256=data.get("sha256"),
            size_bytes=int(data.get("size_bytes", 0)),
            verified=bool(data.get("verified", False)),
            error=data.get("error"),
            extra=data.get("extra") or {},
        )


class UploadStore:
    """Filesystem-backed, expiring, private upload store."""

    def __init__(
        self,
        root: str,
        max_bytes: int = 500 * 1024 * 1024,
        ttl_seconds: int = 24 * 60 * 60,
        keep_reports: bool = True,
    ) -> None:
        self.root = os.path.abspath(root)
        self.max_bytes = int(max_bytes)
        self.ttl_seconds = int(ttl_seconds)
        self.keep_reports = bool(keep_reports)
        self._uploads = os.path.join(self.root, "uploads")
        self._reports = os.path.join(self.root, "reports")
        os.makedirs(self._uploads, mode=0o700, exist_ok=True)
        os.makedirs(self._reports, mode=0o700, exist_ok=True)

    # -- paths ------------------------------------------------------------

    def _record_dir(self, upload_id: str) -> str:
        if not ID_PATTERN.match(upload_id or ""):
            raise UploadNotFound("invalid upload id")
        return os.path.join(self._uploads, upload_id)

    def _record_path(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "record.json")

    def _blob_path(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "blob.ipa")

    def blob_path(self, upload_id: str) -> str:
        """Return the path to a completed upload's blob, or raise."""
        record = self.get(upload_id)
        if record.state != "complete":
            raise UploadRejected("upload %s is not complete" % upload_id)
        path = self._blob_path(upload_id)
        if not os.path.isfile(path):
            raise UploadNotFound("blob for %s is missing" % upload_id)
        return path

    # -- record persistence ----------------------------------------------

    def _save(self, record: UploadRecord) -> None:
        directory = self._record_dir(record.upload_id)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        temporary = self._record_path(record.upload_id) + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(record.as_dict(), handle, indent=2)
        os.replace(temporary, self._record_path(record.upload_id))

    def _load(self, upload_id: str) -> UploadRecord:
        path = self._record_path(upload_id)
        if not os.path.isfile(path):
            raise UploadNotFound("no upload with id %s" % upload_id)
        with open(path, "r", encoding="utf-8") as handle:
            return UploadRecord.from_dict(json.load(handle))

    # -- lifecycle --------------------------------------------------------

    def create(
        self,
        filename: str,
        declared_size: int,
        ttl_seconds: Optional[int] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> UploadRecord:
        """Reserve an upload slot. The caller then streams into ``target``."""
        if declared_size is not None and declared_size > self.max_bytes:
            raise UploadRejected(
                "declared size %d exceeds the %d byte limit"
                % (declared_size, self.max_bytes)
            )
        if declared_size is not None and declared_size < 0:
            raise UploadRejected("declared size cannot be negative")
        upload_id = uuid.uuid4().hex
        created = _now()
        ttl = self.ttl_seconds if ttl_seconds is None else int(ttl_seconds)
        record = UploadRecord(
            upload_id=upload_id,
            filename=os.path.basename(filename or "upload.ipa"),
            declared_size=int(declared_size or 0),
            created_at=_iso(created),
            expires_at=_iso(created + datetime.timedelta(seconds=ttl)),
            extra=extra or {},
        )
        os.makedirs(self._record_dir(upload_id), mode=0o700, exist_ok=True)
        self._save(record)
        return record

    def write_stream(
        self,
        upload_id: str,
        chunks: Iterable[bytes],
        expected_sha256: Optional[str] = None,
    ) -> UploadRecord:
        """Stream bytes to the blob, hashing and enforcing the size limit."""
        record = self.get(upload_id)
        if record.state == "complete":
            raise UploadRejected("upload %s is already complete" % upload_id)
        target = self._blob_path(upload_id)
        temporary = target + ".part"
        digest = hashlib.sha256()
        written = 0
        try:
            with open(temporary, "wb") as handle:
                for chunk in chunks:
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > self.max_bytes:
                        raise UploadRejected(
                            "upload exceeded the %d byte limit" % self.max_bytes
                        )
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            record.state = "failed"
            record.error = "stream write failed"
            self._save(record)
            raise

        actual = digest.hexdigest()
        if expected_sha256 and expected_sha256.lower() != actual:
            record.state = "failed"
            record.sha256 = actual
            record.size_bytes = written
            record.error = "SHA-256 mismatch"
            self._save(record)
            try:
                os.unlink(target)
            except OSError:
                pass
            raise UploadRejected(
                "SHA-256 mismatch: expected %s, received %s"
                % (expected_sha256.lower(), actual)
            )
        record.state = "complete"
        record.sha256 = actual
        record.size_bytes = written
        record.verified = True
        self._save(record)
        return record

    def finalize(self, upload_id: str, expected_sha256: Optional[str] = None) -> UploadRecord:
        """Verify an already-written blob and mark the record complete."""
        record = self.get(upload_id)
        path = self._blob_path(upload_id)
        if not os.path.isfile(path):
            raise UploadNotFound("no blob for upload %s" % upload_id)
        digest = hashlib.sha256()
        size = 0
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(CHUNK), b""):
                digest.update(chunk)
                size += len(chunk)
        actual = digest.hexdigest()
        if expected_sha256 and expected_sha256.lower() != actual:
            record.state = "failed"
            record.error = "SHA-256 mismatch"
            record.sha256 = actual
            record.size_bytes = size
            self._save(record)
            raise UploadRejected("SHA-256 mismatch")
        record.state = "complete"
        record.sha256 = actual
        record.size_bytes = size
        record.verified = True
        self._save(record)
        return record

    def get(self, upload_id: str) -> UploadRecord:
        record = self._load(upload_id)
        if _parse_iso(record.expires_at) < _now():
            raise UploadNotFound("upload %s has expired" % upload_id)
        return record

    def delete(self, upload_id: str) -> bool:
        directory = self._record_dir(upload_id)
        if not os.path.isdir(directory):
            return False
        shutil.rmtree(directory, ignore_errors=True)
        return True

    # -- reports ----------------------------------------------------------

    def save_report(self, report_id: str, payload: Dict[str, Any]) -> str:
        if not ID_PATTERN.match(report_id or ""):
            raise StorageError("invalid report id")
        path = os.path.join(self._reports, report_id + ".json")
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, default=str)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
        return path

    def load_report(self, report_id: str) -> Dict[str, Any]:
        if not ID_PATTERN.match(report_id or ""):
            raise UploadNotFound("invalid report id")
        path = os.path.join(self._reports, report_id + ".json")
        if not os.path.isfile(path):
            raise UploadNotFound("no report with id %s" % report_id)
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    # -- maintenance ------------------------------------------------------

    def sweep(self) -> Dict[str, Any]:
        """Delete expired uploads and reports. Returns what was removed."""
        removed: List[str] = []
        kept = 0
        now = _now()
        for name in os.listdir(self._uploads):
            directory = os.path.join(self._uploads, name)
            record_path = os.path.join(directory, "record.json")
            if not os.path.isfile(record_path):
                shutil.rmtree(directory, ignore_errors=True)
                removed.append(name)
                continue
            try:
                with open(record_path, "r", encoding="utf-8") as handle:
                    record = UploadRecord.from_dict(json.load(handle))
                expired = _parse_iso(record.expires_at) < now
            except Exception:
                expired = True
            if expired:
                shutil.rmtree(directory, ignore_errors=True)
                removed.append(name)
            else:
                kept += 1
        if not self.keep_reports:
            shutil.rmtree(self._reports, ignore_errors=True)
            os.makedirs(self._reports, mode=0o700, exist_ok=True)
        return {
            "removed_uploads": removed,
            "removed_count": len(removed),
            "kept": kept,
            "swept_at": _iso(now),
        }

    def stats(self) -> Dict[str, Any]:
        uploads = 0
        total = 0
        for name in os.listdir(self._uploads):
            record_path = os.path.join(self._uploads, name, "record.json")
            if not os.path.isfile(record_path):
                continue
            uploads += 1
            blob = os.path.join(self._uploads, name, "blob.ipa")
            if os.path.isfile(blob):
                total += os.path.getsize(blob)
        reports = 0
        if os.path.isdir(self._reports):
            reports = len([name for name in os.listdir(self._reports) if name.endswith(".json")])
        return {
            "uploads": uploads,
            "bytes_stored": total,
            "reports": reports,
            "max_bytes_per_upload": self.max_bytes,
            "ttl_seconds": self.ttl_seconds,
        }
