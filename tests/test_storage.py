"""Tests for boone_storage: upload lifecycle, hashing, limits and expiry."""

from __future__ import annotations

import datetime
import hashlib
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_storage as storage  # noqa: E402


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = storage.UploadStore(self._tmp.name)

    def _upload(self, payload: bytes, filename: str = "app.ipa", expected: str | None = None):
        record = self.store.create(filename=filename, declared_size=len(payload))
        self.store.write_stream(record.upload_id, [payload], expected_sha256=expected)
        return self.store.get(record.upload_id)

    def test_upload_roundtrip_and_sha256(self) -> None:
        payload = b"PK\x03\x04" + b"x" * 4096
        digest = hashlib.sha256(payload).hexdigest()
        record = self._upload(payload, expected=digest)
        self.assertEqual(record.sha256, digest)
        self.assertEqual(record.size_bytes, len(payload))
        self.assertTrue(record.verified)
        path = self.store.blob_path(record.upload_id)
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), payload)

    def test_sha256_mismatch_is_refused(self) -> None:
        with self.assertRaises(storage.UploadRejected):
            self._upload(b"data", expected="0" * 64)

    def test_size_limit_is_enforced_while_streaming(self) -> None:
        store = storage.UploadStore(self._tmp.name + "/tiny", max_bytes=16)
        record = store.create(filename="big.ipa", declared_size=4)
        with self.assertRaises(storage.UploadRejected):
            store.write_stream(record.upload_id, [b"x" * 64])

    def test_declared_size_limit_is_enforced(self) -> None:
        store = storage.UploadStore(self._tmp.name + "/tiny2", max_bytes=16)
        with self.assertRaises(storage.UploadRejected):
            store.create(filename="big.ipa", declared_size=600 * 1024 * 1024)

    def test_unknown_upload_is_refused(self) -> None:
        with self.assertRaises(storage.UploadNotFound):
            self.store.get("0" * 32)

    def test_expiry_is_enforced_on_read(self) -> None:
        store = storage.UploadStore(self._tmp.name + "/exp", ttl_seconds=60)
        record = store.create(filename="old.ipa", declared_size=1)
        store.write_stream(record.upload_id, [b"x"])
        later = storage._now() + datetime.timedelta(seconds=120)
        with mock.patch.object(storage, "_now", return_value=later):
            with self.assertRaises(storage.UploadNotFound):
                store.get(record.upload_id)

    def test_sweep_removes_expired(self) -> None:
        store = storage.UploadStore(self._tmp.name + "/sweep", ttl_seconds=60)
        record = store.create(filename="old.ipa", declared_size=1)
        store.write_stream(record.upload_id, [b"x"])
        later = storage._now() + datetime.timedelta(seconds=120)
        with mock.patch.object(storage, "_now", return_value=later):
            result = store.sweep()
        self.assertGreaterEqual(result["removed_count"], 1)
        self.assertFalse(os.path.isdir(os.path.join(store._uploads, record.upload_id)))

    def test_delete_removes_the_upload(self) -> None:
        record = self._upload(b"gone")
        self.store.delete(record.upload_id)
        with self.assertRaises(storage.UploadNotFound):
            self.store.get(record.upload_id)

    def test_stats_reports_uploads(self) -> None:
        self._upload(b"abc")
        stats = self.store.stats()
        self.assertGreaterEqual(stats["uploads"], 1)

    def test_report_round_trip(self) -> None:
        record = self._upload(b"abc")
        self.store.save_report(record.upload_id, {"ok": True})
        self.assertEqual(self.store.load_report(record.upload_id), {"ok": True})


if __name__ == "__main__":
    unittest.main()
