#!/usr/bin/env python3
"""Standalone macOS Xcode worker daemon for Boone.

Runs on any real macOS machine with Xcode installed, polls the Boone Control
Centre over HTTPS, streams workspace bundles down (any size), runs
``scripts/build-workspace.sh``, streams logs, and uploads verified IPAs back.

Usage:
    export BOONE_WORKER_TOKEN=...
    python3 tools/boone_macos_worker.py --server https://boone.example.com --name mac-mini
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import boone_analyzer  # noqa: E402

CHUNK = 1024 * 1024


def _api_json(server: str, token: str, path: str, method: str = "GET", payload: Optional[dict] = None) -> Any:
    url = server.rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _stream_download(server: str, token: str, path: str, dest: str) -> None:
    req = urllib.request.Request(server.rstrip("/") + path, method="GET")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=600) as resp, open(dest, "wb") as out:
        while True:
            block = resp.read(CHUNK)
            if not block:
                break
            out.write(block)


def _stream_upload_file(server: str, token: str, path: str, file_path: str) -> None:
    parsed = urllib.parse.urlparse(server.rstrip("/") + path)
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    size = os.path.getsize(file_path)
    conn = conn_cls(parsed.netloc, timeout=600)
    try:
        conn.putrequest("PUT", parsed.path)
        if token:
            conn.putheader("Authorization", "Bearer " + token)
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("Content-Length", str(size))
        conn.endheaders()
        with open(file_path, "rb") as handle:
            while True:
                block = handle.read(CHUNK)
                if not block:
                    break
                conn.send(block)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", "replace")
        if resp.status >= 300:
            raise RuntimeError("upload failed HTTP %s: %s" % (resp.status, body))
    finally:
        conn.close()


def process_one(server: str, token: str, worker_name: str) -> bool:
    claimed = _api_json(
        server, token, "/api/worker/jobs/claim", method="POST", payload={"worker_name": worker_name}
    )
    job = claimed.get("job")
    if not job:
        return False
    build_id = job["build_id"]
    print("[%s] Claimed build %s (%s)" % (worker_name, build_id, job.get("app_name")))

    with tempfile.TemporaryDirectory(prefix="boone-worker-") as tmp:
        bundle_zip = os.path.join(tmp, "bundle.zip")
        src_dir = os.path.join(tmp, "src")
        out_dir = os.path.join(tmp, "out")
        _stream_download(server, token, "/api/worker/jobs/%s/bundle" % build_id, bundle_zip)
        boone_analyzer.safe_extract_zip(bundle_zip, src_dir, reject_high_ratio=False)

        cmd = [
            os.path.join(REPO_ROOT, "scripts", "build-workspace.sh"),
            "--project-dir",
            src_dir,
            "--output-dir",
            out_dir,
            "--configuration",
            job.get("configuration") or "Release",
        ]
        if job.get("scheme"):
            cmd.extend(["--scheme", job["scheme"]])
        if job.get("build_signed"):
            cmd.extend(["--signed", "--export-method", job.get("export_method") or "ad-hoc"])
        else:
            cmd.append("--unsigned")

        proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
        log_file = os.path.join(out_dir, "build.log")
        log_text = ""
        if os.path.isfile(log_file):
            with open(log_file, "r", encoding="utf-8", errors="replace") as h:
                log_text = h.read()
        else:
            log_text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        _api_json(
            server,
            token,
            "/api/worker/jobs/%s/logs" % build_id,
            method="POST",
            payload={"text": log_text},
        )

        prov = None
        xcode_ver = ""
        prov_path = os.path.join(out_dir, "provenance.json")
        if os.path.isfile(prov_path):
            with open(prov_path, "r", encoding="utf-8") as h:
                prov = json.load(h)
                xcode_ver = (prov.get("toolchain") or {}).get("xcode", "")

        if proc.returncode == 0 and os.path.isdir(out_dir):
            for fname in sorted(os.listdir(out_dir)):
                if fname.endswith(".ipa"):
                    _stream_upload_file(
                        server,
                        token,
                        "/api/worker/jobs/%s/artifact/%s" % (build_id, fname),
                        os.path.join(out_dir, fname),
                    )

        _api_json(
            server,
            token,
            "/api/worker/jobs/%s/complete" % build_id,
            method="POST",
            payload={
                "success": proc.returncode == 0,
                "xcode_version": xcode_ver,
                "failure_reason": None if proc.returncode == 0 else "xcodebuild exited with code %d" % proc.returncode,
                "provenance": prov,
            },
        )
        print("[%s] Completed build %s (rc=%d)" % (worker_name, build_id, proc.returncode))
    return True


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Boone standalone macOS Xcode worker")
    parser.add_argument("--server", required=True, help="Boone Control Centre base URL")
    parser.add_argument("--token", default=os.environ.get("BOONE_WORKER_TOKEN") or os.environ.get("BOONE_CONTROL_TOKEN") or "")
    parser.add_argument("--name", default=platform.node() or "macos-worker")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)

    if platform.system() != "Darwin":
        print("ERROR: boone_macos_worker.py must run on macOS with Xcode installed.", file=sys.stderr)
        return 1

    while True:
        try:
            did_work = process_one(args.server, args.token, args.name)
            if args.once:
                return 0
            if not did_work:
                time.sleep(args.interval)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print("Worker error: %s" % exc, file=sys.stderr)
            if args.once:
                return 1
            time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
