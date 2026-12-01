"""Regression tests for report retention and digest-independent upload size checks."""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import boone_storage as storage


class UploadLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = storage.UploadStore(temp.name)

    def completed_report(self):
        record = self.store.create("Demo.ipa", 4, ttl_seconds=60)
        self.store.write_stream(record.upload_id, [b"data"])
        path = self.store.save_report(record.upload_id, {"ok": True})
        self.assertEqual(self.store.load_report(record.upload_id), {"ok": True})
        return record.upload_id, Path(path)

    def test_expired_report_is_unreadable_before_sweep_and_removed_after(self):
        upload_id, path = self.completed_report()
        later = storage._now() + datetime.timedelta(minutes=2)
        with mock.patch.object(storage, "_now", return_value=later):
            self.assertTrue(path.is_file())
            with self.assertRaises(storage.UploadNotFound):
                self.store.load_report(upload_id)
            self.assertIn(upload_id, self.store.sweep()["removed_uploads"])
        self.assertFalse(path.exists())

    def test_delete_removes_report_and_prevents_recreation(self):
        upload_id, path = self.completed_report()
        self.assertTrue(self.store.delete(upload_id))
        self.assertFalse(path.exists())
        with self.assertRaises(storage.UploadNotFound):
            self.store.load_report(upload_id)
        with self.assertRaises(storage.UploadNotFound):
            self.store.save_report(upload_id, {"ok": True})
        self.assertFalse(self.store.delete(upload_id))

    def test_partial_and_oversize_uploads_fail_without_digest_and_can_retry(self):
        for bad in (b"abc", b"abcde"):
            with self.subTest(payload=bad):
                record = self.store.create("Demo.ipa", 4)
                with self.assertRaisesRegex(storage.UploadRejected, "size mismatch"):
                    self.store.write_stream(record.upload_id, [bad])
                self.assertEqual(self.store.get(record.upload_id).state, "failed")
                directory = Path(self.store._record_dir(record.upload_id))
                self.assertEqual({p.name for p in directory.iterdir()}, {"record.json"})
                result = self.store.write_stream(record.upload_id, [b"da", b"ta"])
                self.assertEqual((result.state, result.size_bytes), ("complete", 4))
