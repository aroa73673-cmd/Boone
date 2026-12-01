# Private IPA storage

`tools/boone_storage.py` stores uploaded IPAs on the machine running the Control
Centre. It is intentionally small: no database, no object-store SDK, no vendor.

## Why local disk first

Uploading a proprietary IPA to a third-party bucket is a privacy decision, not a
default. A 500 MiB upload works fine on local disk, and the operator keeps
control of where it is. The `UploadStore` boundary is narrow enough to swap for
S3/R2 later without touching the HTTP layer.

## Behaviour

| Concern | Implementation |
| --- | --- |
| Identity | `upload_id` is 16 random bytes hex, generated server-side; clients cannot supply one |
| Naming | `data/uploads/<id>/blob.ipa` plus `record.json`; no original filename reaches the filesystem |
| Permissions | store directory `0o700`, blob `0o600`, record `0o600` |
| Integrity | SHA-256 computed while streaming; `X-Expected-SHA256` mismatch deletes the partial file and raises `UploadRejected` |
| Atomicity | writes go to `blob.part`, `fsync`, then `os.replace` |
| Limits | `max_bytes` (default 500 MiB) enforced on both the declared size and the streamed byte count |
| Expiry | every record carries `expires_at`; `get()` refuses expired records even before the sweeper runs |
| Cleanup | `sweep()` deletes expired records and returns `{removed_uploads, removed_bytes, checked}` |
| Reports | JSON reports sit beside the blob as `report.json`, same lifetime |
| Deletion | `delete()` removes the directory tree; a second delete returns `False` |

## API

```python
store = UploadStore("./data", max_bytes=500 * 1024 * 1024, ttl_seconds=86400)
record = store.create(filename="App.ipa", declared_size=12_345_678)
store.write_stream(record.upload_id, chunks, expected_sha256="…")
store.get(record.upload_id).sha256
store.save_report(record.upload_id, report)
store.sweep()
```

Errors are explicit: `UploadNotFound` (404) and `UploadRejected` (400/413).

## What is never done

* The original filename is never used as a path component.
* Nothing is written outside the store root; IDs are matched against
  `^[0-9a-f]{32}$` before any path is built.
* No blob is ever moved into the repository, so it cannot be committed.
* No secret is written to `record.json`.

## Expiry and the sweeper

Expiry is enforced twice: authoritatively on read, and physically by the
sweeper. The Control Centre calls `sweep()` from the Dashboard button and can be
called from cron:

```sh
BOONE_DATA_DIR=/var/lib/boone python3 -c \
  'import sys; sys.path.insert(0,"tools"); import boone_storage as s; print(s.UploadStore("/var/lib/boone").sweep())'
```

`tests/test_storage.py` covers the round trip, digest mismatch, both size
limits, unknown and traversal-style IDs, expiry on read, sweeping, deletion,
report round-trip, stats, and a dropped connection leaving no completed blob.
