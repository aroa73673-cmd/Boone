# Private IPA / project storage

`tools/boone_storage.py` stores uploaded IPAs and project ZIPs on the machine
running the Control Centre. It is intentionally small: no database, no
object-store SDK, no vendor.

## Why local disk first

Uploading a proprietary IPA to a third-party bucket is a privacy decision, not a
default. Multi-hundred-megabyte and multi-gigabyte uploads work on local disk
when free space and `BOONE_MAX_BYTES` allow it, and the operator keeps control
of where the bytes live. The `UploadStore` boundary is narrow enough to swap for
S3/R2 later without touching the HTTP layer.

## Behaviour

| Concern | Implementation |
| --- | --- |
| Identity | `upload_id` is 16 random bytes hex, generated server-side; clients cannot supply one |
| Naming | `data/uploads/<id>/blob.ipa` plus `record.json`; no original filename reaches the filesystem |
| Permissions | store directory `0o700`, blob/chunk `0o600`, record `0o600` |
| Streaming | single-PUT path writes through 1 MiB buffers; never loads the whole file into RAM |
| Chunked / resumable | `create(..., chunk_size=…)` → `write_chunk` → `finalize_chunks`; missing chunks are reported; duplicates are safe |
| Integrity | whole-file SHA-256 on finalize; optional per-chunk `X-Chunk-SHA256`; mismatch rejects without publishing a complete blob |
| Atomicity | chunks and blobs write to `.part`, `fsync`, then `os.replace` |
| Limits | `max_bytes` default **2 GiB** (`BOONE_MAX_BYTES`); also enforced on declared size and streamed byte count |
| Capacity | optional `max_total_bytes` quota + `min_free_bytes` free-disk reserve (`InsufficientStorage` / HTTP 507) |
| Expiry | every record carries `expires_at`; `get()` refuses expired records even before the sweeper runs |
| Cleanup | `sweep()` deletes expired uploads/reports and stale `.part` files |
| Reports | JSON inspection reports live under `reports/<id>.json`, same lifetime |
| Deletion | `delete()` removes the directory tree; a second delete returns `False` |

## API

```python
store = UploadStore("./data", max_bytes=2 * 1024 * 1024 * 1024, ttl_seconds=86400)

# Single-stream upload
record = store.create(filename="App.ipa", declared_size=12_345_678)
store.write_stream(record.upload_id, chunks, expected_sha256="…")

# Chunked / resumable upload (iPhone path)
record = store.create(filename="Game.zip", declared_size=size, chunk_size=8 * 1024 * 1024, expected_sha256="…")
store.write_chunk(record.upload_id, index, [piece], len(piece), expected_chunk_sha256="…")
store.finalize_chunks(record.upload_id, expected_sha256="…")

store.get(record.upload_id).sha256
store.save_report(record.upload_id, report)
store.sweep()
```

Errors are explicit: `UploadNotFound` (404), `UploadRejected` (400/413), and
`InsufficientStorage` (507).

## HTTP surface (Control Centre)

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/api/uploads` | create slot; returns `upload_id`, chunk URLs, `max_bytes` |
| `PUT` | `/api/uploads/{id}` | single-stream body with optional `X-Expected-SHA256` |
| `PUT` | `/api/uploads/{id}/chunks/{n}` | chunk body + optional `X-Chunk-SHA256` |
| `POST` | `/api/uploads/{id}/finalize` | assemble + verify SHA-256 atomically |
| `GET` | `/api/uploads/{id}` | status, received/missing chunks, bytes |
| `DELETE` | `/api/uploads/{id}` | remove incomplete or complete upload |
| `POST` | `/api/sweep` | expire cleanup |

Reverse proxies must allow ≥ `BOONE_MAX_BYTES`, disable request buffering, and
keep timeouts ≥ 600s. See `deploy/nginx-boone.conf` and `deploy/Caddyfile`.

## Verified large uploads

Use the live verifier (requires a running Control Centre and free disk):

```sh
BOONE_CONTROL_TOKEN=… python3 scripts/verify-large-upload.py \
  --base-url http://127.0.0.1:8787 \
  --sizes $((350*1024*1024)),$((500*1024*1024))
```

Do not claim a size is supported until this script (or an equivalent real upload)
reports `sha256_match: true` for that size on the target host.

Measured on 2026-12-01 against Control Centre `2.0.0` with
`BOONE_MAX_BYTES=2147483648`, through a streaming reverse proxy that enforces
the same 2560 MiB body cap and 1 MiB relay as `deploy/nginx-boone.conf`
(nginx and Caddy were not installed on that host):

| Size | Result |
| --- | --- |
| 350 MiB | SHA-256 match after an interrupt at chunk 2 and a resume |
| 500 MiB | SHA-256 match after an interrupt at chunk 2 and a resume |
| 1024 MiB | SHA-256 match after an interrupt at chunk 2 and a resume |
| 2048 MiB | SHA-256 match (the configured maximum) |
| 3072 MiB | Rejected at slot creation, before any chunk was stored |

During the 1024 MiB run the Control Centre process RSS stayed at about 23 MiB
and the proxy at about 14 MiB. A host with less free disk than
`2 * file size + BOONE_MIN_FREE_BYTES` rejects the upload with HTTP 507.

## What is never done

* The original filename is never used as a path component.
* Nothing is written outside the store root; IDs are matched against
  `^[0-9a-f]{32}$` before any path is built.
* No blob is ever moved into the repository, so it cannot be committed.
* No secret is written to `record.json`.
* Incomplete uploads are never presented as verified/complete.

## Expiry and the sweeper

Expiry is enforced twice: authoritatively on read, and physically by the
sweeper. The Control Centre exposes `/api/sweep` and can be called from cron:

```sh
BOONE_DATA_DIR=/var/lib/boone python3 -c \
  'import sys; sys.path.insert(0,"tools"); import boone_storage as s; print(s.UploadStore("/var/lib/boone").sweep())'
```

`tests/test_storage.py` covers the single-stream round trip and limits.
`tests/test_chunked_upload.py` covers resume, duplicate chunks, bad checksums,
missing finalize, quota, and expiry. `scripts/verify-large-upload.py` is the
proof for 350 MiB / 500 MiB (and larger) against a live server.
