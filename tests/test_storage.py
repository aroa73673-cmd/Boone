"""Tests for boone_storage: upload lifecycle, hashing, limits and expiry."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_storage as storage  # noqa: E402


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = storage.UploadStore(self._tmp.name)

    def _upload(self, payload: bytes, filename: str = "app.ipa") -> dict:
        record = self.store.create(filename=filename, size=len(payload))
        return self.store.write(record["upload_id"], payload)

    def test_upload_round_trip(self) -> None:
        data = b"PK\x03\x04" + b"x" * 4096
        record = self._upload(data)
        self.assertEqual(record["size"], len(data))
        self.assertEqual(record["sha256"], hashlib.sha256(data).hexdigest())

    def test_digest_mismatch_is_rejected(self) -> None:
        record = self.store.create(filename="a.ipa", size=4)
        with self.assertRaises(storage.DigestMismatch):
            self.store.write(record["upload_id"], b"abcd", expected_sha256="0" * 64)

    def test_declared_size_limit(self) -> None:
        with self.assertRaises(storage.UploadTooLarge):
            self.store.create(filename="big.ipa", size=600 * 1024 * 1024)

    def test_written_size_limit(self) -> None:
        record = self.store.create(filename="big.ipa", size=4)
        with self.assertRaises(storage.UploadTooLarge):
            self.store.write(record["upload_id"], b"x" * (600 * 1024 * 1024))

    def test_expiry_on_read(self) -> None:
        record = self.store.create(filename="e.ipa", size=1, ttl_seconds=0)
        self.store.write(record["upload_id"], b"x")
        with self.assertRaises(storage.UploadExpired):
            self.store.get(record["upload_id"])

    def test_sweep_removes_expired(self) -> None:
        record = self.store.create(filename="e.ipa", size=1, ttl_seconds=0)
        self.store.write(record["upload_id"], b"x")
        removed = self.store.sweep()
        self.assertGreaterEqual(removed, 1)

    def test_delete(self) -> None:
        record = self._upload(b"abc")
        self.store.delete(record["upload_id"])
        with self.assertRaises(storage.UploadNotFound):
            self.store.get(record["upload_id"])

    def test_stats(self) -> None:
        self._upload(b"abc")
        stats = self.store.stats()
        self.assertGreaterEqual(stats["uploads"], 1)

    def test_report_round_trip(self) -> None:
        record = self._upload(b"abc")
        self.store.save_report(record["upload_id"], {"ok": True})
        self.assertEqual(self.store.load_report(record["upload_id"]), {"ok": True})


if __name__ == "__main__":
    unittest.main()
