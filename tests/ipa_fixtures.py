"""Builders for synthetic IPA fixtures used by the analyzer tests.

Everything here is generated from bytes: real Mach-O/fat headers, a real entitlements
SuperBlob, a binary plist Info.plist and a CMS-shaped provisioning profile. The
tests therefore exercise the same code paths as a genuine app, without committing
any proprietary binary to the repository.
"""

from __future__ import annotations

import datetime
import plistlib
import struct
import zipfile
from typing import Any, Iterable, Optional, Sequence

MH_MAGIC_64 = 0xFEEDFACF
MH_MAGIC = 0xFEEDFACE
FAT_MAGIC = 0xCAFEBABE

CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
SUBTYPE_ARM64 = 0
SUBTYPE_ARM64E = 2
SUBTYPE_X86_64 = 3

LC_CODE_SIGNATURE = 0x1D
CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_ENTITLEMENTS = 0xFADE1001


def entitlements_blob(entitlements: dict) -> bytes:
    """Build a CodeDirectory style SuperBlob with one entitlements blob."""
    inner = plistlib.dumps(entitlements, fmt=plistlib.FMT_BINARY)
    index = struct.pack(">III", CSMAGIC_ENTITLEMENTS, 12, 8)
    return struct.pack(">III", CSMAGIC_EMBEDDED_SIGNATURE, 12 + len(index) + len(inner), 1) + index + inner


def macho(filetype: int = 2, cputype: int = CPU_ARM64, subtype: int = SUBTYPE_ARM64, entitlements: dict | None = None, swift: bool = False, objc: bool = False) -> bytes:
    """Build a minimal but well-formed Mach-O image."""
    cmd = b""
    if entitlements is not None:
        cmd = struct.pack(">IIII", LC_CODE_SIGNATURE, 12, 0, 0)
    if swift:
        cmd += b"\\00" * 4 + b"__swift5_types"
    if objc:
        cmd += b"\\00" * 4 + b"__objc_classlist"
    header = struct.pack(">IiiIIII", MH_MAGIC_64, cputype, subtype, filetype, 1, len(cmd), 0) + struct.pack(">I", 0)
    return header + cmd


def fat_macho(slices: Sequence[tuple]):
    """Build a universal binary from (cputype, subtype, image) triples."""
    payload = b"""
    offset = 8 + 20 * len(slices)
    for cputype, subtype, image in slices:
        payload += struct.pack(">iiIII", cputype, subtype, offset, len(image), 12) + image
        offset += len(image)
    return struct.pack(">II", FAT_MAGIC, len(slices)) + payload


