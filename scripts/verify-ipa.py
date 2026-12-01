#!/usr/bin/env python3
"""Verify the archive and app bundle of a Boone-built device IPA."""

import argparse
import hashlib
import plistlib
import re
import stat
import zipfile
from pathlib import Path


APP_ROOT = re.compile(r"Payload/[^/]+\.app/")


def verify(path: Path) -> dict:
    size = path.stat().st_size
    if not size:
        raise ValueError("IPA is empty")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        by_name = {entry.filename: entry for entry in entries}
        if len(entries) != len(by_name):
            raise ValueError("IPA contains duplicate ZIP entries")
        roots = {
            match.group(0)
            for name in by_name
            if (match := APP_ROOT.match(name))
        }
        if len(roots) != 1:
            raise ValueError("IPA must contain one Payload/<Name>.app bundle")
        root = roots.pop()
        plist = by_name.get(root + "Info.plist")
        if plist is None or plist.is_dir() or not 0 < plist.file_size <= 1024 * 1024:
            raise ValueError("app Info.plist is missing, empty, or too large")
        info = plistlib.loads(archive.read(plist))
        executable = info.get("CFBundleExecutable") if isinstance(info, dict) else None
        if not isinstance(executable, str) or not executable or executable in {".", ".."} or "/" in executable or "\\" in executable:
            raise ValueError("Info.plist has no valid CFBundleExecutable basename")
        binary = by_name.get(root + executable)
        if binary is None or binary.is_dir() or binary.file_size <= 0:
            raise ValueError("app executable is missing or empty")
        mode = binary.external_attr >> 16
        if binary.create_system != 3 or not stat.S_ISREG(mode) or not mode & 0o111:
            raise ValueError("app executable is not a regular executable file")
        bad = archive.testzip()
        if bad is not None:
            raise ValueError(f"ZIP integrity check failed for {bad!r}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"filename": path.name, "bytes": size, "app": root, "executable": executable, "sha256": digest.hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ipa", type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.ipa)
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, plistlib.InvalidFileException) as error:
        parser.exit(1, f"IPA verification failed: {error}\n")
    for key, value in result.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
