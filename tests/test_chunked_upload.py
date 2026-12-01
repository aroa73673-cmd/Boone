"""Chunked/resumable upload lifecycle, integrity, and capacity checks."""

from __future__ import annotations

import hashlib
import math
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_storage as storage  # noqa: E402


class ChunkedUploadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = storage.UploadStore(self._tmp.name, max_bytes=64 * 1024)

    def _payload(self, size: int, seed: bytes = b"Boone") -> bytes:
        # Deterministic pseudo-random payload without loading patterns into a giant literal.
        out = bytearray()
        block = hashlib.sha256(seed).digest()
        while len(out) < size:
            block = hashlib.sha256(block + seed).digest()
            out.extend(block)
        return bytes(out[:size])

    def test_chunked_roundtrip_sha256(self) -> None:
        payload = self._payload(20_000)
        digest = hashlib.sha256(payload).hexdigest()
        chunk_size = 4096
        record = self.store.create(
            "big.bin",
            declared_size=len(payload),
            chunk_size=chunk_size,
            expected_sha256=digest,
        )
        total = int(math.ceil(len(payload) / chunk_size))
        self.assertEqual(record.total_chunks, total)

        for index in range(total):
            start = index * chunk_size
            piece = payload[start : start + chunk_size]
            piece_sha = hashlib.sha256(piece).hexdigest()
            updated = self.store.write_chunk(
                record.upload_id,
                index,
                [piece],
                len(piece),
                expected_chunk_sha256=piece_sha,
            )
            self.assertIn(str(index), updated.received_chunks)

        final = self.store.finalize_chunks(record.upload_id, expected_sha256=digest)
        self.assertEqual(final.state, "complete")
        self.assertTrue(final.verified)
        self.assertEqual(final.sha256, digest)
        with open(self.store.blob_path(record.upload_id), "rb") as handle:
            self.assertEqual(handle.read(), payload)

    def test_resume_skips_already_received_chunks(self) -> None:
        payload = self._payload(12_000, seed=b"resume")
        digest = hashlib.sha256(payload).hexdigest()
        chunk_size = 3000
        record = self.store.create(
            "resume.bin",
            declared_size=len(payload),
            chunk_size=chunk_size,
            expected_sha256=digest,
        )
        # Upload only even chunks first.
        for index in range(0, record.total_chunks, 2):
            start = index * chunk_size
            piece = payload[start : start + chunk_size]
            self.store.write_chunk(record.upload_id, index, [piece], len(piece))

        status = self.store.get(record.upload_id)
        self.assertEqual(status.state, "uploading")
        self.assertEqual(len(status.received_chunks), (record.total_chunks + 1) // 2)

        # Re-upload an existing chunk (duplicate) — must succeed idempotently.
        piece0 = payload[:chunk_size]
        self.store.write_chunk(record.upload_id, 0, [piece0], len(piece0))

        for index in range(1, record.total_chunks, 2):
            start = index * chunk_size
            piece = payload[start : start + chunk_size]
            self.store.write_chunk(record.upload_id, index, [piece], len(piece))

        final = self.store.finalize_chunks(record.upload_id, expected_sha256=digest)
        self.assertEqual(final.sha256, digest)

    def test_identical_duplicate_chunk_is_idempotent(self) -> None:
        payload = self._payload(6000, seed=b"dup")
        record = self.store.create("dup.bin", declared_size=len(payload), chunk_size=3000)
        piece = payload[:3000]
        digest = hashlib.sha256(piece).hexdigest()
        self.store.write_chunk(record.upload_id, 0, [piece], len(piece), expected_chunk_sha256=digest)
        again = self.store.write_chunk(
            record.upload_id, 0, [piece], len(piece), expected_chunk_sha256=digest
        )
        self.assertEqual(again.received_chunks["0"]["sha256"], digest)
        self.assertEqual(len(again.received_chunks), 1)

    def test_conflicting_duplicate_chunk_is_rejected(self) -> None:
        payload = self._payload(6000, seed=b"conflict")
        record = self.store.create("conflict.bin", declared_size=len(payload), chunk_size=3000)
        piece = payload[:3000]
        self.store.write_chunk(record.upload_id, 0, [piece], len(piece))
        other = payload[3000:6000]
        self.assertEqual(len(other), len(piece))
        with self.assertRaisesRegex(storage.UploadRejected, "conflicts"):
            self.store.write_chunk(record.upload_id, 0, [other], len(other))
        status = self.store.get(record.upload_id)
        self.assertEqual(status.received_chunks["0"]["sha256"], hashlib.sha256(piece).hexdigest())

    def test_chunked_create_requires_room_for_chunks_and_assembled_blob(self) -> None:
        store = storage.UploadStore(
            os.path.join(self._tmp.name, "disk"),
            max_bytes=10_000_000,
            min_free_bytes=0,
        )
        usage = type("Usage", (), {"total": 100_000, "used": 95_000, "free": 5_000})()
        with mock.patch.object(storage.shutil, "disk_usage", return_value=usage):
            with self.assertRaises(storage.InsufficientStorage):
                store.create("wide.bin", declared_size=4_096, chunk_size=1_024)

    def test_invalid_chunk_checksum_is_rejected(self) -> None:
        payload = self._payload(5000, seed=b"badchunk")
        record = self.store.create("bad.bin", declared_size=len(payload), chunk_size=2500)
        piece = payload[:2500]
        with self.assertRaises(storage.UploadRejected):
            self.store.write_chunk(
                record.upload_id,
                0,
                [piece],
                len(piece),
                expected_chunk_sha256="0" * 64,
            )
        status = self.store.get(record.upload_id)
        self.assertNotIn("0", status.received_chunks)

    def test_finalize_with_missing_chunk_fails(self) -> None:
        payload = self._payload(8000, seed=b"missing")
        record = self.store.create("miss.bin", declared_size=len(payload), chunk_size=2000)
        piece = payload[:2000]
        self.store.write_chunk(record.upload_id, 0, [piece], len(piece))
        with self.assertRaisesRegex(storage.UploadRejected, "missing"):
            self.store.finalize_chunks(record.upload_id)

    def test_oversized_declared_size_rejected(self) -> None:
        with self.assertRaises(storage.UploadRejected):
            self.store.create("huge.bin", declared_size=self.store.max_bytes + 1, chunk_size=4096)

    def test_insufficient_storage_quota(self) -> None:
        tiny = storage.UploadStore(
            self._tmp.name + "/quota",
            max_bytes=10_000,
            max_total_bytes=6_000,
        )
        payload = self._payload(5_000, seed=b"quota")
        with self.assertRaises(storage.InsufficientStorage):
            tiny.create("q.bin", declared_size=len(payload) + 2_000, chunk_size=1000)

    def test_expired_upload_cannot_accept_chunks(self) -> None:
        import datetime

        payload = self._payload(4000, seed=b"exp")
        store = storage.UploadStore(self._tmp.name + "/exp", max_bytes=64 * 1024, ttl_seconds=60)
        record = store.create("e.bin", declared_size=len(payload), chunk_size=2000)
        later = storage._now() + datetime.timedelta(seconds=120)
        with mock.patch.object(storage, "_now", return_value=later):
            with self.assertRaises(storage.UploadNotFound):
                store.write_chunk(record.upload_id, 0, [payload[:2000]], 2000)


if __name__ == "__main__":
    unittest.main()
