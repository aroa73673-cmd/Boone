#!/usr/bin/env python3
"""Private filesystem storage for expiring IPA uploads and their reports."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, Optional

ID_PATTERN = re.compile(r"[0-9a-f]{32}")
CHUNK = 1024 * 1024


class StorageError(Exception):
    """A storage operation failed."""


class UploadNotFound(StorageError):
    """An upload or report is missing or expired."""


class UploadRejected(StorageError):
    """The upload violates a limit or an integrity check."""


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse_iso(value: str) -> datetime.datetime:
    parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


def _atomic_json(path: str, data: Dict[str, Any]) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".json-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, default=str)
        os.replace(temporary, path)
    finally:
        _unlink(temporary)


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


@dataclass
class UploadRecord:
    upload_id: str
    filename: str
    declared_size: int
    created_at: str
    expires_at: str
    state: str = "pending"
    sha256: Optional[str] = None
    size_bytes: int = 0
    verified: bool = False
    error: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UploadRecord":
        return cls(
            upload_id=data["upload_id"], filename=data.get("filename", "upload.ipa"),
            declared_size=int(data.get("declared_size", 0)),
            created_at=data.get("created_at", _iso(_now())),
            expires_at=data.get("expires_at", _iso(_now())),
            state=data.get("state", "pending"), sha256=data.get("sha256"),
            size_bytes=int(data.get("size_bytes", 0)), verified=bool(data.get("verified", False)),
            error=data.get("error"), extra=data.get("extra") or {},
        )


class UploadStore:
    """Serialize mutations so an upload or report cannot outlive deletion."""

    def __init__(self, root: str, max_bytes: int = 500 * CHUNK,
                 ttl_seconds: int = 86400, keep_reports: bool = True) -> None:
        self.root = os.path.abspath(root)
        self.max_bytes = int(max_bytes)
        self.ttl_seconds = int(ttl_seconds)
        self.keep_reports = bool(keep_reports)
        self._uploads = os.path.join(self.root, "uploads")
        self._reports = os.path.join(self.root, "reports")
        self._lock = threading.RLock()
        for path in (self.root, self._uploads, self._reports):
            os.makedirs(path, mode=0o700, exist_ok=True)

    def _record_dir(self, upload_id: str) -> str:
        if not ID_PATTERN.fullmatch(upload_id or ""):
            raise UploadNotFound("invalid upload id")
        return os.path.join(self._uploads, upload_id)

    def _record_path(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "record.json")

    def _blob_path(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "blob.ipa")

    def _report_path(self, upload_id: str) -> str:
        self._record_dir(upload_id)
        return os.path.join(self._reports, upload_id + ".json")

    def _save(self, record: UploadRecord) -> None:
        _atomic_json(self._record_path(record.upload_id), record.as_dict())

    def _load(self, upload_id: str) -> UploadRecord:
        try:
            with open(self._record_path(upload_id), encoding="utf-8") as handle:
                return UploadRecord.from_dict(json.load(handle))
        except FileNotFoundError as error:
            raise UploadNotFound("no upload with id %s" % upload_id) from error

    def get(self, upload_id: str) -> UploadRecord:
        with self._lock:
            record = self._load(upload_id)
            if _parse_iso(record.expires_at) <= _now():
                raise UploadNotFound("upload %s has expired" % upload_id)
            return record

    def blob_path(self, upload_id: str) -> str:
        with self._lock:
            record = self.get(upload_id)
            if record.state != "complete":
                raise UploadRejected("upload %s is not complete" % upload_id)
            path = self._blob_path(upload_id)
            if not os.path.isfile(path):
                raise UploadNotFound("blob for %s is missing" % upload_id)
            return path

    def create(self, filename: str, declared_size: Optional[int],
               ttl_seconds: Optional[int] = None,
               extra: Optional[Dict[str, Any]] = None) -> UploadRecord:
        size = int(declared_size or 0)
        if size < 0:
            raise UploadRejected("declared size cannot be negative")
        if size > self.max_bytes:
            raise UploadRejected("declared size %d exceeds the %d byte limit" % (size, self.max_bytes))
        now = _now()
        ttl = self.ttl_seconds if ttl_seconds is None else int(ttl_seconds)
        record = UploadRecord(
            uuid.uuid4().hex, os.path.basename(filename or "upload.ipa"), size,
            _iso(now), _iso(now + datetime.timedelta(seconds=ttl)), extra=extra or {},
        )
        with self._lock:
            directory = self._record_dir(record.upload_id)
            os.mkdir(directory, mode=0o700)
            try:
                self._save(record)
            except Exception:
                shutil.rmtree(directory)
                raise
        return record

    def _verify(self, record: UploadRecord, size: int, actual: str,
                expected_sha256: Optional[str]) -> None:
        if size == 0:
            raise UploadRejected("empty upload")
        if size > self.max_bytes:
            raise UploadRejected("upload exceeded the %d byte limit" % self.max_bytes)
        if record.declared_size and size != record.declared_size:
            raise UploadRejected("upload size mismatch: declared %d bytes, received %d" % (record.declared_size, size))
        if expected_sha256 and not hmac.compare_digest(expected_sha256.lower().encode("utf-8"), actual.encode("ascii")):
            raise UploadRejected("SHA-256 mismatch: expected %s, received %s" % (expected_sha256, actual))
        self.get(record.upload_id)

    def _finish(self, record: UploadRecord, size: int, digest: str) -> UploadRecord:
        record.state = "complete"
        record.sha256 = digest
        record.size_bytes = size
        record.verified = True
        record.error = None
        self._save(record)
        return record

    def _fail(self, record: UploadRecord, error: Exception) -> None:
        record.state = "failed"
        record.sha256 = None
        record.size_bytes = 0
        record.verified = False
        record.error = str(error) if isinstance(error, UploadRejected) else "stream write failed"
        self._save(record)

    def write_stream(self, upload_id: str, chunks: Iterable[bytes],
                     expected_sha256: Optional[str] = None) -> UploadRecord:
        with self._lock:
            record = self.get(upload_id)
            if record.state == "complete":
                raise UploadRejected("upload %s is already complete" % upload_id)
            target = self._blob_path(upload_id)
            fd, temporary = tempfile.mkstemp(prefix="blob-", suffix=".part", dir=self._record_dir(upload_id))
            digest = hashlib.sha256()
            size = 0
            published = False
            try:
                with os.fdopen(fd, "wb") as handle:
                    for chunk in chunks:
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise UploadRejected("upload exceeded the %d byte limit" % self.max_bytes)
                        if record.declared_size and size > record.declared_size:
                            raise UploadRejected("upload size mismatch: exceeds declared %d bytes" % record.declared_size)
                        digest.update(chunk)
                        handle.write(chunk)
                    actual = digest.hexdigest()
                    self._verify(record, size, actual, expected_sha256)
                    handle.flush()
                    os.fsync(handle.fileno())
                self.get(upload_id)
                os.replace(temporary, target)
                published = True
                return self._finish(record, size, actual)
            except Exception as error:
                if published:
                    _unlink(target)
                self._fail(record, error)
                raise
            finally:
                _unlink(temporary)

    def finalize(self, upload_id: str, expected_sha256: Optional[str] = None) -> UploadRecord:
        with self._lock:
            record = self.get(upload_id)
            path = self._blob_path(upload_id)
            if not os.path.isfile(path):
                raise UploadNotFound("no blob for upload %s" % upload_id)
            digest = hashlib.sha256()
            size = 0
            try:
                with open(path, "rb") as handle:
                    for chunk in iter(lambda: handle.read(CHUNK), b""):
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise UploadRejected("upload exceeded the %d byte limit" % self.max_bytes)
                        digest.update(chunk)
                actual = digest.hexdigest()
                self._verify(record, size, actual, expected_sha256)
                os.chmod(path, 0o600)
                return self._finish(record, size, actual)
            except Exception as error:
                self._fail(record, error)
                raise

    def delete(self, upload_id: str) -> bool:
        with self._lock:
            directory = self._record_dir(upload_id)
            _unlink(self._report_path(upload_id))
            if not os.path.isdir(directory):
                return False
            shutil.rmtree(directory)
            return True

    def save_report(self, report_id: str, payload: Dict[str, Any]) -> str:
        with self._lock:
            self.blob_path(report_id)
            path = self._report_path(report_id)
            _atomic_json(path, payload)
            return path

    def load_report(self, report_id: str) -> Dict[str, Any]:
        with self._lock:
            record = self.get(report_id)
            if record.state != "complete":
                raise UploadNotFound("no report with id %s" % report_id)
            try:
                with open(self._report_path(report_id), encoding="utf-8") as handle:
                    report = json.load(handle)
            except FileNotFoundError as error:
                raise UploadNotFound("no report with id %s" % report_id) from error
            self.get(report_id)
            return report

    def sweep(self) -> Dict[str, Any]:
        with self._lock:
            removed = []
            kept = 0
            now = _now()
            for name in os.listdir(self._uploads):
                if not ID_PATTERN.fullmatch(name):
                    continue
                try:
                    expired = _parse_iso(self._load(name).expires_at) <= now
                except (StorageError, ValueError, TypeError, KeyError):
                    expired = True
                if expired:
                    if self.delete(name):
                        removed.append(name)
                else:
                    kept += 1
            for name in os.listdir(self._reports):
                if not name.endswith(".json") or not ID_PATTERN.fullmatch(name[:-5]):
                    continue
                try:
                    keep = self.keep_reports and self.get(name[:-5]).state == "complete"
                except UploadNotFound:
                    keep = False
                if not keep:
                    _unlink(os.path.join(self._reports, name))
            return {"removed_uploads": removed, "removed_count": len(removed), "kept": kept, "swept_at": _iso(now)}

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            uploads = total = 0
            for name in os.listdir(self._uploads):
                if not ID_PATTERN.fullmatch(name) or not os.path.isfile(self._record_path(name)):
                    continue
                uploads += 1
                blob = self._blob_path(name)
                if os.path.isfile(blob):
                    total += os.path.getsize(blob)
            reports = sum(name.endswith(".json") for name in os.listdir(self._reports))
            return {"uploads": uploads, "bytes_stored": total, "reports": reports,
                    "max_bytes_per_upload": self.max_bytes, "ttl_seconds": self.ttl_seconds}
