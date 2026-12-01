#!/usr/bin/env python3
"""Private filesystem storage for expiring IPA/project uploads and their reports."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional

ID_PATTERN = re.compile(r"[0-9a-f]{32}")
CHUNK = 1024 * 1024
GIB = 1024 * 1024 * 1024
DEFAULT_MAX_BYTES = 2 * GIB
DEFAULT_CHUNK_SIZE = 8 * CHUNK
MIN_CHUNK_SIZE = 1024
MAX_CHUNK_SIZE = 64 * CHUNK
DEFAULT_MIN_FREE_BYTES = 128 * CHUNK


class StorageError(Exception):
    """A storage operation failed."""


class UploadNotFound(StorageError):
    """An upload or report is missing or expired."""


class UploadRejected(StorageError):
    """The upload violates a limit or an integrity check."""


class InsufficientStorage(UploadRejected):
    """Available disk space or configured storage quota is insufficient."""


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
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        _unlink(temporary)


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _valid_sha256(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    if not cleaned:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", cleaned):
        raise UploadRejected("SHA-256 must be 64 hexadecimal characters")
    return cleaned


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
    chunk_size: int = 0
    total_chunks: int = 0
    received_chunks: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    expected_sha256: Optional[str] = None
    kind: str = "auto"
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def received_bytes(self) -> int:
        if self.state == "complete":
            return self.size_bytes
        return sum(int(entry.get("size", 0)) for entry in self.received_chunks.values())

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def public_dict(self) -> Dict[str, Any]:
        indices = sorted(int(k) for k in self.received_chunks.keys())
        missing = (
            [i for i in range(self.total_chunks) if str(i) not in self.received_chunks]
            if self.total_chunks > 0 and self.state != "complete"
            else []
        )
        return {
            "upload_id": self.upload_id,
            "filename": self.filename,
            "declared_size": self.declared_size,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "state": self.state,
            "sha256": self.sha256,
            "expected_sha256": self.expected_sha256,
            "size_bytes": self.size_bytes,
            "received_bytes": self.received_bytes,
            "verified": self.verified,
            "error": self.error,
            "chunk_size": self.chunk_size,
            "total_chunks": self.total_chunks,
            "received_chunks": indices,
            "missing_chunks": missing,
            "kind": self.kind,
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
            chunk_size=int(data.get("chunk_size", 0)),
            total_chunks=int(data.get("total_chunks", 0)),
            received_chunks=dict(data.get("received_chunks") or {}),
            expected_sha256=data.get("expected_sha256"),
            kind=str(data.get("kind") or "auto"),
            extra=data.get("extra") or {},
        )


class UploadStore:
    """Serialize mutations so an upload or report cannot outlive deletion."""

    def __init__(
        self,
        root: str,
        max_bytes: int = DEFAULT_MAX_BYTES,
        ttl_seconds: int = 86400,
        keep_reports: bool = True,
        max_total_bytes: int = 0,
        min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
    ) -> None:
        self.root = os.path.abspath(root)
        self.max_bytes = int(max_bytes)
        self.ttl_seconds = int(ttl_seconds)
        self.keep_reports = bool(keep_reports)
        self.max_total_bytes = int(max_total_bytes)
        self.min_free_bytes = int(min_free_bytes)
        self._uploads = os.path.join(self.root, "uploads")
        self._reports = os.path.join(self.root, "reports")
        self._lock = threading.RLock()
        self._upload_locks: Dict[str, threading.RLock] = {}
        for path in (self.root, self._uploads, self._reports):
            os.makedirs(path, mode=0o700, exist_ok=True)

    def _lock_for(self, upload_id: str) -> threading.RLock:
        with self._lock:
            lock = self._upload_locks.get(upload_id)
            if lock is None:
                lock = threading.RLock()
                self._upload_locks[upload_id] = lock
            return lock

    def _record_dir(self, upload_id: str) -> str:
        if not ID_PATTERN.fullmatch(upload_id or ""):
            raise UploadNotFound("invalid upload id")
        return os.path.join(self._uploads, upload_id)

    def _record_path(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "record.json")

    def _blob_path(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "blob.ipa")

    def _chunks_dir(self, upload_id: str) -> str:
        return os.path.join(self._record_dir(upload_id), "chunks")

    def _chunk_path(self, upload_id: str, index: int) -> str:
        return os.path.join(self._chunks_dir(upload_id), "%08d.bin" % index)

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

    def _used_bytes(self) -> int:
        total = 0
        if not os.path.isdir(self._uploads):
            return 0
        for name in os.listdir(self._uploads):
            if not ID_PATTERN.fullmatch(name):
                continue
            blob = self._blob_path(name)
            if os.path.isfile(blob):
                total += os.path.getsize(blob)
            chunks_dir = self._chunks_dir(name)
            if os.path.isdir(chunks_dir):
                for cname in os.listdir(chunks_dir):
                    cpath = os.path.join(chunks_dir, cname)
                    if os.path.isfile(cpath):
                        total += os.path.getsize(cpath)
        return total

    def check_capacity(self, needed_bytes: int) -> None:
        if needed_bytes <= 0:
            return
        with self._lock:
            if self.max_total_bytes > 0:
                used = self._used_bytes()
                if used + needed_bytes > self.max_total_bytes:
                    raise InsufficientStorage(
                        "storage quota exceeded: used %d + requested %d > quota %d bytes"
                        % (used, needed_bytes, self.max_total_bytes)
                    )
            self._require_free_disk(needed_bytes)

    def _require_free_disk(self, needed_bytes: int) -> None:
        """Refuse when free space cannot hold ``needed_bytes`` plus the reserve.

        Chunked uploads call this with ``2 * declared_size`` because the chunk
        files and the assembled blob exist at the same time until finalize.
        """
        if needed_bytes <= 0:
            return
        usage = shutil.disk_usage(self.root)
        if usage.free < needed_bytes + self.min_free_bytes:
            raise InsufficientStorage(
                "insufficient disk space: %d bytes free, need %d bytes (+ %d reserve)"
                % (usage.free, needed_bytes, self.min_free_bytes)
            )

    def get(self, upload_id: str) -> UploadRecord:
        with self._lock_for(upload_id):
            record = self._load(upload_id)
            if _parse_iso(record.expires_at) <= _now():
                raise UploadNotFound("upload %s has expired" % upload_id)
            return record

    def list_uploads(self, include_expired: bool = False) -> List[UploadRecord]:
        with self._lock:
            items: List[UploadRecord] = []
            now = _now()
            for name in os.listdir(self._uploads):
                if not ID_PATTERN.fullmatch(name):
                    continue
                try:
                    record = self._load(name)
                except (StorageError, ValueError, KeyError):
                    continue
                if not include_expired and _parse_iso(record.expires_at) <= now:
                    continue
                items.append(record)
            items.sort(key=lambda r: r.created_at, reverse=True)
            return items

    def blob_path(self, upload_id: str) -> str:
        with self._lock_for(upload_id):
            record = self.get(upload_id)
            if record.state != "complete":
                raise UploadRejected("upload %s is not complete" % upload_id)
            path = self._blob_path(upload_id)
            if not os.path.isfile(path):
                raise UploadNotFound("blob for %s is missing" % upload_id)
            return path

    def create(
        self,
        filename: str,
        declared_size: Optional[int],
        ttl_seconds: Optional[int] = None,
        chunk_size: Optional[int] = None,
        expected_sha256: Optional[str] = None,
        kind: str = "auto",
        extra: Optional[Dict[str, Any]] = None,
    ) -> UploadRecord:
        size = int(declared_size or 0)
        if size < 0:
            raise UploadRejected("declared size cannot be negative")
        if size > self.max_bytes:
            raise UploadRejected(
                "declared size %d exceeds the %d byte limit" % (size, self.max_bytes)
            )
        expected = _valid_sha256(expected_sha256)
        self.check_capacity(size)

        resolved_chunk_size = 0
        total_chunks = 0
        if chunk_size is not None:
            cs = int(chunk_size)
            if cs < MIN_CHUNK_SIZE or cs > MAX_CHUNK_SIZE:
                raise UploadRejected(
                    "chunk_size must be between %d and %d bytes"
                    % (MIN_CHUNK_SIZE, MAX_CHUNK_SIZE)
                )
            resolved_chunk_size = cs
            if size > 0:
                total_chunks = int(math.ceil(size / cs))
                # Chunks stay on disk until the assembled blob is published.
                self._require_free_disk(size * 2)

        now = _now()
        ttl = self.ttl_seconds if ttl_seconds is None else int(ttl_seconds)
        clean_name = os.path.basename(filename or "upload.ipa") or "upload.ipa"
        record = UploadRecord(
            upload_id=uuid.uuid4().hex,
            filename=clean_name,
            declared_size=size,
            created_at=_iso(now),
            expires_at=_iso(now + datetime.timedelta(seconds=ttl)),
            chunk_size=resolved_chunk_size,
            total_chunks=total_chunks,
            expected_sha256=expected,
            kind=str(kind or "auto"),
            extra=extra or {},
        )
        with self._lock_for(record.upload_id):
            directory = self._record_dir(record.upload_id)
            os.mkdir(directory, mode=0o700)
            try:
                if total_chunks > 0:
                    os.mkdir(self._chunks_dir(record.upload_id), mode=0o700)
                self._save(record)
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise
        return record

    def _verify(
        self,
        record: UploadRecord,
        size: int,
        actual: str,
        expected_sha256: Optional[str],
    ) -> None:
        if size == 0:
            raise UploadRejected("empty upload")
        if size > self.max_bytes:
            raise UploadRejected("upload exceeded the %d byte limit" % self.max_bytes)
        if record.declared_size and size != record.declared_size:
            raise UploadRejected(
                "upload size mismatch: declared %d bytes, received %d"
                % (record.declared_size, size)
            )
        expected = _valid_sha256(expected_sha256) or record.expected_sha256
        if expected and not hmac.compare_digest(
            expected.lower().encode("utf-8"), actual.encode("ascii")
        ):
            raise UploadRejected(
                "SHA-256 mismatch: expected %s, received %s" % (expected, actual)
            )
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
        record.error = (
            str(error) if isinstance(error, UploadRejected) else "stream write failed"
        )
        self._save(record)

    def write_stream(
        self,
        upload_id: str,
        chunks: Iterable[bytes],
        expected_sha256: Optional[str] = None,
    ) -> UploadRecord:
        with self._lock_for(upload_id):
            record = self.get(upload_id)
            if record.state == "complete":
                raise UploadRejected("upload %s is already complete" % upload_id)
            if record.declared_size:
                self.check_capacity(record.declared_size)
            target = self._blob_path(upload_id)
            fd, temporary = tempfile.mkstemp(
                prefix="blob-", suffix=".part", dir=self._record_dir(upload_id)
            )
            digest = hashlib.sha256()
            size = 0
            published = False
            try:
                with os.fdopen(fd, "wb") as handle:
                    for chunk in chunks:
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise UploadRejected(
                                "upload exceeded the %d byte limit" % self.max_bytes
                            )
                        if record.declared_size and size > record.declared_size:
                            raise UploadRejected(
                                "upload size mismatch: exceeds declared %d bytes"
                                % record.declared_size
                            )
                        digest.update(chunk)
                        handle.write(chunk)
                    actual = digest.hexdigest()
                    self._verify(record, size, actual, expected_sha256)
                    handle.flush()
                    os.fsync(handle.fileno())
                self.get(upload_id)
                os.chmod(temporary, 0o600)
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

    def write_chunk(
        self,
        upload_id: str,
        chunk_index: int,
        chunks: Iterable[bytes],
        chunk_length: int,
        expected_chunk_sha256: Optional[str] = None,
    ) -> UploadRecord:
        expected_chunk = _valid_sha256(expected_chunk_sha256)
        with self._lock_for(upload_id):
            record = self.get(upload_id)
            if record.state == "complete":
                raise UploadRejected("upload %s is already complete" % upload_id)
            if record.chunk_size <= 0 or record.total_chunks <= 0:
                raise UploadRejected(
                    "upload %s was not initialized for chunked uploads" % upload_id
                )
            if chunk_index < 0 or chunk_index >= record.total_chunks:
                raise UploadRejected(
                    "chunk index %d out of range (0..%d)"
                    % (chunk_index, record.total_chunks - 1)
                )
            expected_len = (
                record.declared_size - chunk_index * record.chunk_size
                if chunk_index == record.total_chunks - 1 and record.declared_size > 0
                else record.chunk_size
            )
            if chunk_length <= 0 or chunk_length != expected_len:
                raise UploadRejected(
                    "chunk %d length %d does not match expected %d bytes"
                    % (chunk_index, chunk_length, expected_len)
                )
            chunks_dir = self._chunks_dir(upload_id)
            os.makedirs(chunks_dir, mode=0o700, exist_ok=True)
            target = self._chunk_path(upload_id, chunk_index)

            # Check storage capacity if this chunk isn't already stored at the same size
            existing = record.received_chunks.get(str(chunk_index))
            if not (existing and os.path.isfile(target)):
                self.check_capacity(chunk_length)

            fd, temporary = tempfile.mkstemp(
                prefix="chunk-%08d-" % chunk_index, suffix=".part", dir=chunks_dir
            )
            digest = hashlib.sha256()
            size = 0
            try:
                with os.fdopen(fd, "wb") as handle:
                    for piece in chunks:
                        size += len(piece)
                        if size > expected_len:
                            raise UploadRejected(
                                "chunk %d exceeded expected %d bytes"
                                % (chunk_index, expected_len)
                            )
                        digest.update(piece)
                        handle.write(piece)
                    if size != expected_len:
                        raise UploadRejected(
                            "chunk %d truncated: received %d of %d bytes"
                            % (chunk_index, size, expected_len)
                        )
                    actual = digest.hexdigest()
                    if expected_chunk and not hmac.compare_digest(
                        expected_chunk.encode("ascii"), actual.encode("ascii")
                    ):
                        raise UploadRejected(
                            "chunk %d SHA-256 mismatch: expected %s, received %s"
                            % (chunk_index, expected_chunk, actual)
                        )
                    handle.flush()
                    os.fsync(handle.fileno())
                record = self.get(upload_id)
                prior = record.received_chunks.get(str(chunk_index)) or {}
                prior_sha = str(prior.get("sha256") or "")
                if prior_sha and os.path.isfile(target):
                    if hmac.compare_digest(prior_sha.encode("ascii"), actual.encode("ascii")):
                        return record
                    raise UploadRejected(
                        "chunk %d conflicts with the stored chunk (different SHA-256)"
                        % chunk_index
                    )
                os.chmod(temporary, 0o600)
                os.replace(temporary, target)
                record.received_chunks[str(chunk_index)] = {
                    "size": size,
                    "sha256": actual,
                }
                if record.state in ("pending", "failed"):
                    record.state = "uploading"
                record.error = None
                self._save(record)
                return record
            finally:
                _unlink(temporary)

    def finalize_chunks(
        self, upload_id: str, expected_sha256: Optional[str] = None
    ) -> UploadRecord:
        expected = _valid_sha256(expected_sha256)
        with self._lock_for(upload_id):
            record = self.get(upload_id)
            if record.state == "complete":
                target_expected = expected or record.expected_sha256
                if target_expected and record.sha256 and not hmac.compare_digest(
                    target_expected.encode("ascii"), record.sha256.encode("ascii")
                ):
                    raise UploadRejected(
                        "SHA-256 mismatch: expected %s, stored %s"
                        % (target_expected, record.sha256)
                    )
                return record

            if record.total_chunks <= 0:
                raise UploadRejected(
                    "upload %s has no chunk plan; use single-stream PUT or finalize()"
                    % upload_id
                )

            missing = [
                i
                for i in range(record.total_chunks)
                if str(i) not in record.received_chunks
                or not os.path.isfile(self._chunk_path(upload_id, i))
            ]
            if missing:
                raise UploadRejected(
                    "cannot finalize upload %s: missing %d chunk(s), first missing: %s"
                    % (upload_id, len(missing), missing[:10])
                )

            target = self._blob_path(upload_id)
            fd, temporary = tempfile.mkstemp(
                prefix="blob-", suffix=".part", dir=self._record_dir(upload_id)
            )
            digest = hashlib.sha256()
            total_size = 0
            published = False
            try:
                with os.fdopen(fd, "wb") as out_handle:
                    for index in range(record.total_chunks):
                        chunk_file = self._chunk_path(upload_id, index)
                        with open(chunk_file, "rb") as in_handle:
                            for block in iter(lambda: in_handle.read(CHUNK), b""):
                                total_size += len(block)
                                if total_size > self.max_bytes:
                                    raise UploadRejected(
                                        "upload exceeded the %d byte limit"
                                        % self.max_bytes
                                    )
                                digest.update(block)
                                out_handle.write(block)
                    actual = digest.hexdigest()
                    self._verify(record, total_size, actual, expected)
                    out_handle.flush()
                    os.fsync(out_handle.fileno())
                self.get(upload_id)
                os.chmod(temporary, 0o600)
                os.replace(temporary, target)
                published = True
                shutil.rmtree(self._chunks_dir(upload_id), ignore_errors=True)
                return self._finish(record, total_size, actual)
            except Exception as error:
                if published:
                    _unlink(target)
                self._fail(record, error)
                raise
            finally:
                _unlink(temporary)

    def finalize(
        self, upload_id: str, expected_sha256: Optional[str] = None
    ) -> UploadRecord:
        with self._lock_for(upload_id):
            record = self.get(upload_id)
            if record.total_chunks > 0 and not os.path.isfile(self._blob_path(upload_id)):
                return self.finalize_chunks(upload_id, expected_sha256=expected_sha256)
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
                            raise UploadRejected(
                                "upload exceeded the %d byte limit" % self.max_bytes
                            )
                        digest.update(chunk)
                actual = digest.hexdigest()
                self._verify(record, size, actual, expected_sha256)
                os.chmod(path, 0o600)
                return self._finish(record, size, actual)
            except Exception as error:
                self._fail(record, error)
                raise

    def delete(self, upload_id: str) -> bool:
        with self._lock_for(upload_id):
            directory = self._record_dir(upload_id)
            _unlink(self._report_path(upload_id))
            if not os.path.isdir(directory):
                return False
            shutil.rmtree(directory)
            with self._lock:
                self._upload_locks.pop(upload_id, None)
            return True

    def save_report(self, report_id: str, payload: Dict[str, Any]) -> str:
        with self._lock_for(report_id):
            self.blob_path(report_id)
            path = self._report_path(report_id)
            _atomic_json(path, payload)
            return path

    def load_report(self, report_id: str) -> Dict[str, Any]:
        with self._lock_for(report_id):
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
        """Expire old uploads without holding the store lock across deletes.

        ``delete`` and chunk writes take the per-upload lock and then the store
        lock. Collecting candidates first keeps that order and avoids a deadlock
        when a sweep runs during a large upload.
        """
        now = _now()
        expired: List[str] = []
        kept = 0
        with self._lock:
            for name in os.listdir(self._uploads):
                if not ID_PATTERN.fullmatch(name):
                    continue
                try:
                    is_expired = _parse_iso(self._load(name).expires_at) <= now
                except (StorageError, ValueError, TypeError, KeyError):
                    is_expired = True
                if is_expired:
                    expired.append(name)
                else:
                    kept += 1
        removed: List[str] = []
        removed_bytes = 0
        for name in expired:
            dir_path = self._record_dir(name)
            for root_dir, _dirs, files in os.walk(dir_path):
                for fname in files:
                    try:
                        removed_bytes += os.path.getsize(os.path.join(root_dir, fname))
                    except OSError:
                        pass
            if self.delete(name):
                removed.append(name)
        with self._lock:
            for name in os.listdir(self._uploads):
                if not ID_PATTERN.fullmatch(name):
                    continue
                chunks_dir = self._chunks_dir(name)
                if not os.path.isdir(chunks_dir):
                    continue
                for fname in os.listdir(chunks_dir):
                    if not fname.endswith(".part"):
                        continue
                    fpath = os.path.join(chunks_dir, fname)
                    try:
                        if now.timestamp() - os.path.getmtime(fpath) > 3600:
                            _unlink(fpath)
                    except OSError:
                        pass
            for name in os.listdir(self._reports):
                if not name.endswith(".json") or not ID_PATTERN.fullmatch(name[:-5]):
                    continue
                upload_id = name[:-5]
                try:
                    keep = self.keep_reports and self._load(upload_id).state == "complete"
                    if keep and _parse_iso(self._load(upload_id).expires_at) <= now:
                        keep = False
                except (StorageError, ValueError, TypeError, KeyError):
                    keep = False
                if not keep:
                    _unlink(os.path.join(self._reports, name))
        return {
            "removed_uploads": removed,
            "removed_count": len(removed),
            "removed_bytes": removed_bytes,
            "kept": kept,
            "swept_at": _iso(now),
        }

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            uploads = total = incomplete = 0
            for name in os.listdir(self._uploads):
                if not ID_PATTERN.fullmatch(name) or not os.path.isfile(
                    self._record_path(name)
                ):
                    continue
                uploads += 1
                try:
                    rec = self._load(name)
                    if rec.state != "complete":
                        incomplete += 1
                except Exception:
                    pass
                blob = self._blob_path(name)
                if os.path.isfile(blob):
                    total += os.path.getsize(blob)
                chunks_dir = self._chunks_dir(name)
                if os.path.isdir(chunks_dir):
                    for cname in os.listdir(chunks_dir):
                        cpath = os.path.join(chunks_dir, cname)
                        if os.path.isfile(cpath):
                            total += os.path.getsize(cpath)
            reports = sum(
                name.endswith(".json") for name in os.listdir(self._reports)
            )
            disk = shutil.disk_usage(self.root)
            return {
                "uploads": uploads,
                "incomplete_uploads": incomplete,
                "bytes_stored": total,
                "reports": reports,
                "max_bytes_per_upload": self.max_bytes,
                "max_total_bytes": self.max_total_bytes,
                "min_free_bytes": self.min_free_bytes,
                "disk_free_bytes": disk.free,
                "disk_total_bytes": disk.total,
                "ttl_seconds": self.ttl_seconds,
            }
