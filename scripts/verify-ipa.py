#!/usr/bin/env python3
"""Verify the archive and app bundle of a Boone-built device IPA."""

import argparse
import hashlib
import plistlib
import re
import stat
import struct
import zipfile
from pathlib import Path


APP_ROOT = re.compile(r"Payload/[^/]+\.app/")

# A file called an app executable is only proof of a build when its bytes are a
# Mach-O image for Apple silicon. The ZIP entry being non-empty and executable
# is not enough: a shell script, a text file or an Intel-only slice would pass.
MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM_64 = 0xCFFAEDFE
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF
CPU_ARM64 = 0x0100000C
FAT_HEADER = 8


def _macho_problem(header: bytes) -> str:
    """Return why ``header`` is not an arm64 Mach-O image, or '' when it is."""
    if len(header) < FAT_HEADER:
        return "app executable is not a Mach-O image (header is truncated)"
    big_endian = struct.unpack(">I", header[:4])[0]
    little_endian = struct.unpack("<I", header[:4])[0]
    if little_endian == MH_MAGIC_64:
        cputype = struct.unpack("<I", header[4:8])[0]
        return "" if cputype == CPU_ARM64 else "app executable is not an arm64 Mach-O image"
    if big_endian == MH_CIGAM_64:
        cputype = struct.unpack(">I", header[4:8])[0]
        return "" if cputype == CPU_ARM64 else "app executable is not an arm64 Mach-O image"
    if big_endian in (FAT_MAGIC, FAT_MAGIC_64):
        count = struct.unpack(">I", header[4:8])[0]
        if count == 0 or count > 64:
            return "app executable is a fat Mach-O with no usable slices"
        entry_size = 20 if big_endian == FAT_MAGIC else 32
        needed = FAT_HEADER + count * entry_size
        if len(header) < needed:
            return "app executable fat Mach-O header is truncated"
        for index in range(count):
            offset = FAT_HEADER + index * entry_size
            if struct.unpack(">I", header[offset:offset + 4])[0] == CPU_ARM64:
                return ""
        return "app executable fat Mach-O has no arm64 slice"
    return "app executable is not a Mach-O image"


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
        with archive.open(binary) as handle:
            header = handle.read(4096)
        problem = _macho_problem(header)
        if problem:
            raise ValueError(problem)
        # The full CRC/truncation scan comes after the cheap structural checks.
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
