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

# Only an iOS device app executable is proof of a build. The ZIP entry being
# non-empty and executable is not enough: a shell script, an Intel-only slice,
# an arm64 dylib, or an arm64 macOS or iOS Simulator executable would pass a
# weaker check. The arm64 image must be MH_EXECUTE and declare the iOS device
# platform in LC_BUILD_VERSION (or the older LC_VERSION_MIN_IPHONEOS).
MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM_64 = 0xCFFAEDFE
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF
CPU_ARM64 = 0x0100000C
MH_EXECUTE = 2
MH_HEADER_64 = 32
LC_VERSION_MIN_IPHONEOS = 0x25
LC_BUILD_VERSION = 0x32
PLATFORM_IOS = 2
FAT_HEADER = 8
MAX_EXECUTABLE = 512 * 1024 * 1024


def _thin_problem(image: bytes) -> str:
    """Return why ``image`` is not an arm64 iOS executable, or '' when it is."""
    if len(image) < MH_HEADER_64:
        return "app executable is not a Mach-O image (header is truncated)"
    if struct.unpack("<I", image[:4])[0] == MH_MAGIC_64:
        endian = "<"
    elif struct.unpack(">I", image[:4])[0] == MH_CIGAM_64:
        endian = ">"
    else:
        return "app executable is not a Mach-O image"
    cputype, _subtype, filetype, ncmds, sizeofcmds = struct.unpack(endian + "IIIII", image[4:24])
    if cputype != CPU_ARM64:
        return "app executable is not an arm64 Mach-O image"
    if filetype != MH_EXECUTE:
        return "app executable is not a Mach-O executable (MH_EXECUTE)"
    end = MH_HEADER_64 + sizeofcmds
    if end > len(image):
        return "app executable Mach-O load commands are truncated"
    offset = MH_HEADER_64
    platforms = []
    for _ in range(ncmds):
        if offset + 8 > end:
            return "app executable Mach-O load commands are truncated"
        cmd, cmdsize = struct.unpack(endian + "II", image[offset:offset + 8])
        if cmdsize < 8 or offset + cmdsize > end:
            return "app executable Mach-O load command is malformed"
        if cmd == LC_BUILD_VERSION and cmdsize >= 12:
            platforms.append(struct.unpack(endian + "I", image[offset + 8:offset + 12])[0])
        elif cmd == LC_VERSION_MIN_IPHONEOS:
            platforms.append(PLATFORM_IOS)
        offset += cmdsize
    if PLATFORM_IOS not in platforms:
        found = ", ".join(str(p) for p in platforms) or "none"
        return f"app executable is not built for iOS devices (platform: {found})"
    return ""


def _macho_problem(image: bytes) -> str:
    """Return why ``image`` is not an arm64 iOS executable, or '' when it is."""
    if len(image) < FAT_HEADER:
        return "app executable is not a Mach-O image (header is truncated)"
    magic = struct.unpack(">I", image[:4])[0]
    if magic not in (FAT_MAGIC, FAT_MAGIC_64):
        return _thin_problem(image)
    count = struct.unpack(">I", image[4:8])[0]
    if count == 0 or count > 64:
        return "app executable is a fat Mach-O with no usable slices"
    entry_size = 20 if magic == FAT_MAGIC else 32
    if len(image) < FAT_HEADER + count * entry_size:
        return "app executable fat Mach-O header is truncated"
    for index in range(count):
        entry = FAT_HEADER + index * entry_size
        if magic == FAT_MAGIC:
            cputype, _subtype, offset, size = struct.unpack(">IIII", image[entry:entry + 16])
        else:
            cputype, _subtype, offset, size = struct.unpack(">IIQQ", image[entry:entry + 24])
        if cputype != CPU_ARM64:
            continue
        if offset + size > len(image):
            return "app executable fat Mach-O arm64 slice is truncated"
        return _thin_problem(image[offset:offset + size])
    return "app executable fat Mach-O has no arm64 slice"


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
        if binary.file_size > MAX_EXECUTABLE:
            raise ValueError("app executable is too large to verify")
        mode = binary.external_attr >> 16
        if binary.create_system != 3 or not stat.S_ISREG(mode) or not mode & 0o111:
            raise ValueError("app executable is not a regular executable file")
        with archive.open(binary) as handle:
            image = handle.read(MAX_EXECUTABLE + 1)
        problem = _macho_problem(image)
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
