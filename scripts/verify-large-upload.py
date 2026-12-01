#!/usr/bin/env python3
"""End-to-end verification of chunked large uploads against a live Control Centre.

Creates deterministic files of the requested sizes (default 350 MiB and 500 MiB),
uploads them with the same chunked protocol the iPhone client uses, verifies the
server-side SHA-256, exercises interrupt/resume, and prints a machine-readable
JSON summary.

Usage:
  BOONE_CONTROL_TOKEN=... python3 scripts/verify-large-upload.py \
      --base-url http://127.0.0.1:8787 \
      --sizes 367001600,524288000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Dict, Iterable, List, Optional, Tuple

MIB = 1024 * 1024
DEFAULT_CHUNK = 8 * MIB


def _request(
    base: str,
    method: str,
    path: str,
    token: str,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 600,
) -> Tuple[int, bytes]:
    url = base.rstrip("/") + path
    req = urllib.request.Request(url, data=body, method=method)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def _json_request(base: str, method: str, path: str, token: str, payload: dict) -> Tuple[int, dict]:
    raw = json.dumps(payload).encode("utf-8")
    status, body = _request(
        base,
        method,
        path,
        token,
        body=raw,
        headers={"Content-Type": "application/json"},
    )
    try:
        data = json.loads(body.decode("utf-8") or "{}")
    except ValueError:
        data = {"raw": body.decode("utf-8", errors="replace")[:500]}
    return status, data


def generate_file(path: str, size: int, seed: bytes = b"BooneLargeUpload") -> str:
    """Write ``size`` bytes with constant memory; return hex SHA-256."""
    digest = hashlib.sha256()
    block = hashlib.sha256(seed + str(size).encode()).digest()
    written = 0
    with open(path, "wb") as handle:
        while written < size:
            block = hashlib.sha256(block + seed).digest() * 4096  # 128 KiB
            chunk = block[: min(len(block), size - written)]
            handle.write(chunk)
            digest.update(chunk)
            written += len(chunk)
    return digest.hexdigest()


def upload_file(
    base: str,
    token: str,
    path: str,
    digest: str,
    size: int,
    chunk_size: int,
    interrupt_after_chunks: Optional[int] = None,
    existing_upload_id: Optional[str] = None,
) -> dict:
    if existing_upload_id:
        status, record = _json_request(base, "GET", "/api/uploads/" + existing_upload_id, token, {})
        if status != 200:
            raise RuntimeError("resume status failed: %s %s" % (status, record))
        upload_id = existing_upload_id
        chunk_size = int(record.get("chunk_size") or chunk_size)
        total_chunks = int(record.get("total_chunks") or 0)
        received = set(record.get("received_chunks") or [])
    else:
        status, created = _json_request(
            base,
            "POST",
            "/api/uploads",
            token,
            {
                "filename": os.path.basename(path),
                "size": size,
                "chunk_size": chunk_size,
                "ttl_hours": 2,
                "expected_sha256": digest,
            },
        )
        if status not in (200, 201):
            raise RuntimeError("create upload failed: %s %s" % (status, created))
        upload_id = created["upload_id"]
        chunk_size = int(created.get("chunk_size") or chunk_size)
        total_chunks = int(created.get("total_chunks") or math.ceil(size / chunk_size))
        received = set()

    uploaded_chunks = 0
    with open(path, "rb") as handle:
        for index in range(total_chunks):
            if index in received:
                handle.seek(chunk_size, os.SEEK_CUR)
                continue
            expected_len = (
                size - index * chunk_size
                if index == total_chunks - 1
                else chunk_size
            )
            data = handle.read(expected_len)
            chunk_sha = hashlib.sha256(data).hexdigest()
            status, body = _request(
                base,
                "PUT",
                "/api/uploads/%s/chunks/%d" % (upload_id, index),
                token,
                body=data,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(data)),
                    "X-Chunk-SHA256": chunk_sha,
                },
            )
            if status >= 400:
                raise RuntimeError(
                    "chunk %d failed: %s %s"
                    % (index, status, body.decode("utf-8", errors="replace")[:300])
                )
            uploaded_chunks += 1
            if interrupt_after_chunks is not None and uploaded_chunks >= interrupt_after_chunks:
                return {
                    "interrupted": True,
                    "upload_id": upload_id,
                    "uploaded_chunks": uploaded_chunks,
                    "total_chunks": total_chunks,
                }

    status, final = _json_request(
        base,
        "POST",
        "/api/uploads/%s/finalize" % upload_id,
        token,
        {"expected_sha256": digest},
    )
    if status != 200:
        raise RuntimeError("finalize failed: %s %s" % (status, final))
    return {
        "interrupted": False,
        "upload_id": upload_id,
        "record": final,
        "uploaded_chunks": uploaded_chunks,
        "total_chunks": total_chunks,
    }


def verify_size(
    base: str,
    token: str,
    size: int,
    work_dir: str,
    chunk_size: int,
    test_resume: bool,
) -> dict:
    label = "%d" % size
    path = os.path.join(work_dir, "upload-%s.bin" % label)
    started = time.time()
    digest = generate_file(path, size)
    gen_seconds = time.time() - started

    result: dict = {
        "size_bytes": size,
        "size_mib": round(size / MIB, 2),
        "local_sha256": digest,
        "generate_seconds": round(gen_seconds, 2),
        "chunk_size": chunk_size,
    }

    if test_resume:
        interrupted = upload_file(
            base,
            token,
            path,
            digest,
            size,
            chunk_size,
            interrupt_after_chunks=2,
        )
        result["interrupt"] = interrupted
        completed = upload_file(
            base,
            token,
            path,
            digest,
            size,
            chunk_size,
            existing_upload_id=interrupted["upload_id"],
        )
    else:
        completed = upload_file(base, token, path, digest, size, chunk_size)

    record = completed["record"]
    result["upload_id"] = completed["upload_id"]
    result["server_sha256"] = record.get("sha256")
    result["verified"] = bool(record.get("verified"))
    result["state"] = record.get("state")
    result["sha256_match"] = record.get("sha256") == digest
    result["upload_seconds"] = round(time.time() - started - gen_seconds, 2)
    result["ok"] = (
        result["sha256_match"]
        and result["verified"]
        and result["state"] == "complete"
        and int(record.get("size_bytes") or 0) == size
    )

    # Cleanup remote + local to free disk
    _request(base, "DELETE", "/api/uploads/" + completed["upload_id"], token)
    try:
        os.unlink(path)
    except OSError:
        pass
    return result


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("BOONE_PUBLIC_URL", "http://127.0.0.1:8787"))
    parser.add_argument("--token", default=os.environ.get("BOONE_CONTROL_TOKEN", ""))
    parser.add_argument(
        "--sizes",
        default="%d,%d" % (350 * MIB, 500 * MIB),
        help="Comma-separated byte sizes to test",
    )
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK)
    parser.add_argument("--work-dir", default="")
    parser.add_argument("--skip-resume", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)

    sizes: List[int] = [int(part.strip()) for part in args.sizes.split(",") if part.strip()]
    work = args.work_dir or tempfile.mkdtemp(prefix="boone-large-upload-")
    os.makedirs(work, mode=0o700, exist_ok=True)

    status, health = _json_request(args.base_url, "GET", "/api/health", args.token, {})
    if status != 200 or not health.get("ok"):
        print(json.dumps({"ok": False, "error": "health check failed", "status": status, "body": health}, indent=2))
        return 2

    max_bytes = int(health.get("max_bytes") or 0)
    report = {
        "ok": True,
        "base_url": args.base_url,
        "health": health,
        "tested_maximum_bytes": 0,
        "results": [],
    }
    for size in sizes:
        if max_bytes and size > max_bytes:
            report["results"].append(
                {
                    "size_bytes": size,
                    "ok": False,
                    "skipped": True,
                    "reason": "requested size exceeds server max_bytes=%d" % max_bytes,
                }
            )
            report["ok"] = False
            continue
        try:
            result = verify_size(
                args.base_url,
                args.token,
                size,
                work,
                args.chunk_size,
                test_resume=not args.skip_resume,
            )
        except Exception as exc:
            result = {"size_bytes": size, "ok": False, "error": str(exc)}
            report["ok"] = False
        report["results"].append(result)
        if result.get("ok"):
            report["tested_maximum_bytes"] = max(report["tested_maximum_bytes"], size)
        else:
            report["ok"] = False

    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
