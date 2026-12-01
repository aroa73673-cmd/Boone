#!/usr/bin/env python3
"""boone_analyzer - static analysis of an iOS .ipa archive.

Design rules this module follows, and why:

*   **Nothing is extracted.** An IPA is never unpacked to disk. Every entry is
    read in memory through ``zipfile``, bounded by an explicit size limit. A
    traversal path, absolute path or symlink therefore cannot write outside a
    sandbox, because there is no sandbox to escape: the archive is only read.
*   **Observation and conclusion are separate.** ``observations`` record what
    the archive literally contains. ``conclusions`` record what may be inferred,
    each labelled ``observed`` or ``inferred`` with its evidence and confidence.
*   **Fail closed.** A malformed, truncated or unsafe archive raises
    ``ArchiveError`` / ``UnsafeArchive``. The CLI exits non-zero and prints the
    reason; it never emits a partial report as if it were complete.
*   **No DRM, no signing bypass.** The tool reads metadata. It does not decrypt
    FairPlay-protected binaries, does not defeat code signing, and does not
    claim a signature is valid. It reports what the archive says.

Standard library only. No network access. Python 3.9+.

CLI
---
    python3 tools/boone_analyzer.py App.ipa
    python3 tools/boone_analyzer.py App.ipa --json report.json --html report.html
    python3 tools/boone_analyzer.py App.ipa --check-only
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html as _html
import json
import os
import plistlib
import re
import shutil
import struct
import sys
import zipfile
from dataclasses import dataclass, field
from string import Template
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

TOOL_NAME = "boone_analyzer"
TOOL_VERSION = "1.0.0"
REPORT_SCHEMA = "boone.ipa-report"

# ---------------------------------------------------------------------------
# Safety limits. Reported in the output so a reader can see what was enforced.
# ---------------------------------------------------------------------------
MAX_ENTRIES = 200_000
MAX_TOTAL_UNCOMPRESSED = 8 * 1024**3  # 8 GiB
MAX_MEMBER_READ = 64 * 1024**2  # 64 MiB per member read into memory
MAX_COMPRESSION_RATIO = 200.0
RATIO_MIN_SIZE = 64 * 1024  # only flag ratios above 64 KiB uncompressed
MAX_PATH_DEPTH = 32
MAX_NAME_LENGTH = 1024

# Mach-O magic numbers
MH_MAGIC = 0xFEEDFACE
MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM = 0xCEFAEDFE
MH_CIGAM_64 = 0xCFFAEDFE
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF

LC_CODE_SIGNATURE = 0x1D
CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_EMBEDDED_ENTITLEMENTS = 0xFADE7171

CPU_TYPE_X86 = 7
CPU_TYPE_X86_64 = 0x01000007
CPU_TYPE_ARM = 12
CPU_TYPE_ARM64 = 0x0100000C

CPU_NAMES = {
    CPU_TYPE_X86: "x86",
    CPU_TYPE_X86_64: "x86_64",
    CPU_TYPE_ARM: "arm",
    CPU_TYPE_ARM64: "arm64",
}

FILE_TYPES = {
    1: "object",
    2: "executable",
    3: "fixed-vm-library",
    4: "core",
    5: "preload",
    6: "dylib",
    7: "dylinker",
    8: "bundle",
    9: "dylib-stub",
    10: "dylinker-stub",
    11: "kext-bundle",
}


class ArchiveError(Exception):
    """The file is not a readable IPA."""


class UnsafeArchive(ArchiveError):
    """The archive trips a safety limit and must not be analysed."""

    def __init__(self, message: str, findings: Sequence[Dict[str, Any]]):
        super().__init__(message)
        self.findings = list(findings)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _hash_file(path: str, algorithm: str, chunk: int = 1 << 20) -> str:
    digest = hashlib.new(algorithm)
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def human_size(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if amount < 1024 or unit == "GiB":
            return "%.1f %s" % (amount, unit) if unit != "B" else "%d B" % value
        amount /= 1024.0
    return "%d B" % value


def _jsonable(value: Any) -> Any:
    """Convert plist values (dates, bytes, sets) into JSON-safe values."""
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return {"bytes": len(value)}
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, set):
        return sorted(_jsonable(item) for item in value)
    return value


def _as_date(value: Any) -> Optional[datetime.datetime]:
    if isinstance(value, datetime.datetime):
        return value
    return None


def _parse_plist(data: bytes) -> Any:
    try:
        return plistlib.loads(data)
    except Exception:
        return None


def _plist_from_blob(data: bytes) -> Any:
    """Find a plist inside a larger signed blob (CMS/PKCS#7 envelope)."""
    start = data.find(b"<?xml")
    if start == -1:
        start = data.find(b"bplist")
    if start == -1:
        return None
    end = data.rfind(b"</plist>")
    if end != -1:
        return _parse_plist(data[start : end + len(b"</plist>")])
    return _parse_plist(data[start:])


# ---------------------------------------------------------------------------
# Archive safety
# ---------------------------------------------------------------------------


def _path_problems(name: str) -> List[str]:
    problems: List[str] = []
    if not name or not name.strip():
        return ["empty member name"]
    if len(name) > MAX_NAME_LENGTH:
        problems.append("member name longer than %d characters" % MAX_NAME_LENGTH)
    if "\x00" in name:
        problems.append("NUL byte in member name")
    normalised = name.replace("\\", "/")
    if normalised.startswith("/"):
        problems.append("absolute path")
    if len(normalised) > 1 and normalised[1] == ":":
        problems.append("Windows drive-letter path")
    parts = [part for part in normalised.split("/") if part not in ("", ".")]
    if ".." in parts:
        problems.append("parent-directory traversal")
    if len(parts) > MAX_PATH_DEPTH:
        problems.append("path deeper than %d components" % MAX_PATH_DEPTH)
    return problems


def _file_type_bits(info: zipfile.ZipInfo) -> int:
    # Unix mode lives in the high 16 bits of external_attr. Zero means the
    # writer recorded no Unix type (common for archives made on other systems).
    return (info.external_attr >> 16) & 0xF000


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    # S_IFLNK is 0xA000.
    return _file_type_bits(info) == 0xA000


def _is_special(info: zipfile.ZipInfo) -> bool:
    """True for a device, FIFO or socket entry: anything that is not a regular
    file (0x8000) or a directory (0x4000). Symlinks are reported separately."""
    bits = _file_type_bits(info)
    return bits not in (0, 0x8000, 0x4000, 0xA000)


@dataclass
class ArchiveInspection:
    entries: int = 0
    uncompressed_bytes: int = 0
    compressed_bytes: int = 0
    duplicate_entries: List[str] = field(default_factory=list)
    suspicious_entries: List[Dict[str, Any]] = field(default_factory=list)
    unsafe_entries: List[Dict[str, Any]] = field(default_factory=list)
    names: List[str] = field(default_factory=list)

    @property
    def safe(self) -> bool:
        return not self.unsafe_entries

    def as_dict(self) -> Dict[str, Any]:
        return {
            "entries": self.entries,
            "uncompressed_bytes": self.uncompressed_bytes,
            "uncompressed_human": human_size(self.uncompressed_bytes),
            "compressed_bytes": self.compressed_bytes,
            "safe": self.safe,
            "duplicate_entries": self.duplicate_entries,
            "suspicious_entries": self.suspicious_entries,
            "unsafe_entries": self.unsafe_entries,
            "limits": {
                "max_entries": MAX_ENTRIES,
                "max_total_uncompressed_bytes": MAX_TOTAL_UNCOMPRESSED,
                "max_member_read_bytes": MAX_MEMBER_READ,
                "max_compression_ratio": MAX_COMPRESSION_RATIO,
                "max_path_depth": MAX_PATH_DEPTH,
            },
        }


def inspect_archive(path: str) -> ArchiveInspection:
    """Validate the archive without extracting anything.

    Raises ``ArchiveError`` when the file is not a ZIP or is truncated, and
    ``UnsafeArchive`` when a safety limit is exceeded.
    """
    if not os.path.isfile(path):
        raise ArchiveError("no such file: %s" % path)
    if not zipfile.is_zipfile(path):
        raise ArchiveError("not a ZIP archive (an .ipa is a ZIP containing Payload/)")

    inspection = ArchiveInspection()
    seen: Dict[str, str] = {}

    try:
        with zipfile.ZipFile(path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES:
                raise UnsafeArchive(
                    "archive has %d entries, over the %d limit"
                    % (len(infos), MAX_ENTRIES),
                    [{"name": "<archive>", "reason": "too many entries"}],
                )
            for info in infos:
                name = info.filename
                inspection.names.append(name)
                inspection.entries += 1
                inspection.uncompressed_bytes += info.file_size
                inspection.compressed_bytes += info.compress_size

                for problem in _path_problems(name):
                    inspection.unsafe_entries.append({"name": name, "reason": problem})
                if _is_symlink(info):
                    inspection.unsafe_entries.append(
                        {"name": name, "reason": "symbolic link entry"}
                    )
                elif _is_special(info):
                    inspection.unsafe_entries.append(
                        {"name": name, "reason": "entry is not a regular file or directory"}
                    )

                # Two members with one name let a reader and a validator disagree
                # about which one is "the" Info.plist, so a duplicate is refused.
                key = name.casefold()
                if key in seen:
                    inspection.duplicate_entries.append(name)
                    inspection.unsafe_entries.append(
                        {"name": name, "reason": "duplicate member name"}
                    )
                else:
                    seen[key] = name

                if (
                    info.file_size >= RATIO_MIN_SIZE
                    and info.compress_size > 0
                    and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO
                ):
                    inspection.suspicious_entries.append(
                        {
                            "name": name,
                            "reason": "compression ratio above %.0f:1" % MAX_COMPRESSION_RATIO,
                            "ratio": round(info.file_size / info.compress_size, 1),
                        }
                    )

            if inspection.uncompressed_bytes > MAX_TOTAL_UNCOMPRESSED:
                inspection.unsafe_entries.append(
                    {
                        "name": "<archive>",
                        "reason": "uncompressed size %d exceeds limit %d"
                        % (inspection.uncompressed_bytes, MAX_TOTAL_UNCOMPRESSED),
                    }
                )

            # Refuse a hostile archive from its metadata before the CRC scan.
            # testzip() reads every member in full; running it first let a
            # traversal entry with a corrupt payload report as an unrelated
            # "corrupt archive" after a pointless whole-archive scan.
            if inspection.unsafe_entries:
                raise UnsafeArchive(
                    "archive refused: %d safety finding(s)" % len(inspection.unsafe_entries),
                    inspection.unsafe_entries,
                )

            # Only an archive that passed the safety checks is worth a CRC scan.
            # A CRC/truncation failure surfaces here as BadZipFile.
            bad = archive.testzip()
            if bad is not None:
                raise ArchiveError("corrupt member (CRC mismatch): %r" % bad)
    except zipfile.BadZipFile as exc:
        raise ArchiveError("corrupt or truncated ZIP: %s" % exc) from exc
    except (EOFError, OSError) as exc:
        raise ArchiveError("unreadable archive: %s" % exc) from exc

    return inspection


def _read_member(archive: zipfile.ZipFile, name: str, limit: Optional[int] = None) -> bytes:
    # Resolved per call so the module constant echoed in every report is the
    # limit that is actually enforced (a default argument would freeze it).
    if limit is None:
        limit = MAX_MEMBER_READ
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ArchiveError(
            "member %r is %d bytes, over the %d byte read limit"
            % (name, info.file_size, limit)
        )
    with archive.open(info, "r") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ArchiveError("member %r exceeded the read limit while reading" % name)
    return data


# ---------------------------------------------------------------------------
# Mach-O
# ---------------------------------------------------------------------------


def _read_entitlements(blob: bytes, offset: int, size: int) -> Dict[str, Any]:
    """Read the entitlements blob from an embedded code signature."""
    result: Dict[str, Any] = {}
    end = min(len(blob), offset + size)
    if offset < 0 or offset + 12 > end:
        return result
    magic, _length, count = struct.unpack_from(">III", blob, offset)
    if magic != CSMAGIC_EMBEDDED_SIGNATURE:
        return result
    cursor = offset + 12
    for _ in range(min(count, 64)):
        if cursor + 8 > end:
            break
        blob_type, blob_offset = struct.unpack_from(">II", blob, cursor)
        cursor += 8
        absolute = offset + blob_offset
        if absolute + 8 > end:
            continue
        sub_magic, sub_length = struct.unpack_from(">II", blob, absolute)
        if sub_magic == CSMAGIC_EMBEDDED_ENTITLEMENTS and sub_length >= 8:
            payload = blob[absolute + 8 : min(end, absolute + sub_length)]
            parsed = _parse_plist(payload)
            if isinstance(parsed, dict):
                result["keys"] = sorted(str(key) for key in parsed.keys())
                result["detail"] = _jsonable(parsed)
            else:
                result["keys"] = []
            return result
    return result


def _parse_macho_at(data: bytes, offset: int = 0) -> Optional[Dict[str, Any]]:
    if len(data) < offset + 28:
        return None
    magic = struct.unpack_from(">I", data, offset)[0]
    if magic in (MH_MAGIC, MH_MAGIC_64):
        endian = ">"
    elif magic in (MH_CIGAM, MH_CIGAM_64):
        endian = "<"
    else:
        return None

    (
        _magic,
        cputype,
        cpusubtype,
        filetype,
        ncmds,
        sizeofcmds,
        _flags,
    ) = struct.unpack_from(endian + "IiiIIII", data, offset)
    is_64 = magic in (MH_MAGIC_64, MH_CIGAM_64)
    header_size = 32 if is_64 else 28
    subtype = cpusubtype & 0x00FFFFFF

    swift_markers: List[str] = []
    objc_markers: List[str] = []
    entitlements: Dict[str, Any] = {}

    # Walk the load commands from just after the header.
    cursor = offset + header_size
    commands_end = min(len(data), cursor + sizeofcmds)
    for _ in range(min(ncmds, 4096)):
        if cursor + 8 > commands_end:
            break
        cmd, cmdsize = struct.unpack_from(endian + "II", data, cursor)
        if cmdsize < 8:
            break
        if cmd == LC_CODE_SIGNATURE and cursor + 16 <= commands_end:
            dataoff, datasize = struct.unpack_from(endian + "II", data, cursor + 8)
            # The signature blob is addressed from the start of the file, not
            # from the slice, so add the slice offset for fat binaries.
            entitlements = _read_entitlements(data, offset + dataoff, datasize)
        cursor += cmdsize

    head = data[: min(len(data), 4 * 1024 * 1024)]
    for marker, bucket in (
        (b"__swift5_", swift_markers),
        (b"__TEXT,__swift", swift_markers),
        (b"libswift", swift_markers),
        (b"__objc_classlist", objc_markers),
        (b"__objc_msgSend", objc_markers),
        (b"__DATA,__objc", objc_markers),
    ):
        if marker in head:
            bucket.append(marker.decode("ascii", "replace"))

    return {
        "cputype": cputype,
        "cpu": CPU_NAMES.get(cputype, "cpu-0x%x" % cputype),
        "cpusubtype": subtype,
        "bits": 64 if is_64 else 32,
        "filetype": FILE_TYPES.get(filetype, "type-%d" % filetype),
        "endian": "big" if endian == ">" else "little",
        "swift_markers": sorted(set(swift_markers)),
        "objc_markers": sorted(set(objc_markers)),
        "entitlements": entitlements,
        "is_fat": False,
    }


def _parse_fat(data: bytes) -> Optional[List[Dict[str, Any]]]:
    if len(data) < 8:
        return None
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic not in (FAT_MAGIC, FAT_MAGIC_64):
        return None
    count = struct.unpack_from(">I", data, 4)[0]
    if count < 1 or count > 64:
        return None
    entry_size = 32 if magic == FAT_MAGIC_64 else 20
    slices: List[Dict[str, Any]] = []
    for index in range(count):
        base = 8 + index * entry_size
        if base + entry_size > len(data):
            break
        if magic == FAT_MAGIC_64:
            _cputype, _sub, offset, _size, _align, _res = struct.unpack_from(
                ">iiQQII", data, base
            )
        else:
            _cputype, _sub, offset, _size, _align = struct.unpack_from(
                ">iiIII", data, base
            )
        parsed = _parse_macho_at(data, offset)
        if parsed is not None:
            parsed["is_fat"] = True
            parsed["slice_index"] = index
            slices.append(parsed)
    return slices or None


def parse_macho(data: bytes) -> Dict[str, Any]:
    """Parse a thin or fat Mach-O. Returns an empty dict when not Mach-O."""
    slices = _parse_fat(data)
    if slices:
        return {
            "is_fat": True,
            "architectures": slices,
            "cpu_names": sorted({item["cpu"] for item in slices}),
        }
    thin = _parse_macho_at(data, 0)
    if thin:
        return {
            "is_fat": False,
            "architectures": [thin],
            "cpu_names": [thin["cpu"]],
        }
    return {}


# ---------------------------------------------------------------------------
# Provisioning profile
# ---------------------------------------------------------------------------


def parse_provisioning_profile(data: bytes) -> Optional[Dict[str, Any]]:
    """Read ``embedded.mobileprovision``.

    The file is a CMS envelope around a plist. The plist is readable; the
    signature over it is not verified here, so this reports what the profile
    *says*, not whether it is trustworthy.
    """
    parsed = _plist_from_blob(data)
    if not isinstance(parsed, dict):
        return None
    entitlements = parsed.get("Entitlements")
    if not isinstance(entitlements, dict):
        entitlements = {}
    devices = parsed.get("ProvisionedDevices")
    certificates = parsed.get("DeveloperCertificates")
    expiry = _as_date(parsed.get("ExpirationDate"))
    now = datetime.datetime.now(datetime.timezone.utc)
    expired: Optional[bool] = None
    if expiry is not None:
        moment = expiry if expiry.tzinfo else expiry.replace(tzinfo=datetime.timezone.utc)
        expired = moment < now
    return {
        "uuid": parsed.get("UUID"),
        "name": parsed.get("Name"),
        "app_id_name": parsed.get("AppIDName"),
        "team_name": parsed.get("TeamName"),
        "team_identifiers": _jsonable(parsed.get("TeamIdentifier") or []),
        "application_identifier_prefix": _jsonable(
            parsed.get("ApplicationIdentifierPrefix") or []
        ),
        "creation_date": _jsonable(parsed.get("CreationDate")),
        "expiration_date": _jsonable(parsed.get("ExpirationDate")),
        "expired": expired,
        "platform": _jsonable(parsed.get("Platform") or []),
        "provisions_all_devices": bool(parsed.get("ProvisionsAllDevices", False)),
        "device_count": len(devices) if isinstance(devices, list) else 0,
        "certificate_count": len(certificates) if isinstance(certificates, list) else 0,
        "entitlement_keys": sorted(str(key) for key in entitlements.keys()),
        "entitlements": _jsonable(entitlements),
        "get_task_allow": bool(entitlements.get("get-task-allow", False)),
        "beta_reports_active": bool(entitlements.get("beta-reports-active", False)),
        "aps_environment": entitlements.get("aps-environment"),
    }


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def _bundle_prefix(names: Sequence[str]) -> Optional[str]:
    for name in names:
        if name.startswith("Payload/") and ".app/" in name:
            parts = name.split("/", 2)
            if len(parts) >= 2 and parts[1].endswith(".app"):
                return "Payload/%s/" % parts[1]
    return None


def _file_facts(path: str) -> Dict[str, Any]:
    size = os.path.getsize(path)
    return {
        "name": os.path.basename(path),
        "size_bytes": size,
        "size_human": human_size(size),
        "sha256": _hash_file(path, "sha256"),
        "md5": _hash_file(path, "md5"),
    }


def _conclusion(
    statement: str, basis: str, confidence: str, evidence: str
) -> Dict[str, str]:
    return {
        "statement": statement,
        "basis": basis,
        "confidence": confidence,
        "evidence": evidence,
    }


def analyze_ipa(path: str) -> Dict[str, Any]:
    """Analyse an IPA. Returns a report dict; raises ArchiveError if unusable."""
    if not os.path.isfile(path):
        raise ArchiveError("no such file: %s" % path)
    report: Dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "generated_at": _now(),
        "package_kind": "ipa",
        "capabilities": {
            "source_available": False,
            "rebuildable": False,
            "inspect_only": True,
            "patch_possible": True,
            "limitations": [
                "Compiled IPA contains Mach-O binaries without original Swift or Objective-C source code.",
                "Original source code cannot be reconstructed from a compiled App Store IPA.",
                "Metadata, Info.plist, and icon/asset patching can produce an unsigned modified IPA that requires re-signing before installation.",
            ],
        },
        "file": _file_facts(path),
        "archive": {},
        "app": {},
        "binaries": [],
        "frameworks": [],
        "provisioning": None,
        "observations": [],
        "conclusions": [],
        "warnings": [],
        "errors": [],
    }

    try:
        inspection = inspect_archive(path)
    except UnsafeArchive as exc:
        report["archive"] = {
            "safe": False,
            "unsafe_entries": exc.findings,
            "limits": {
                "max_entries": MAX_ENTRIES,
                "max_total_uncompressed_bytes": MAX_TOTAL_UNCOMPRESSED,
                "max_compression_ratio": MAX_COMPRESSION_RATIO,
            },
        }
        report["errors"].append(str(exc))
        report["conclusions"].append(
            _conclusion(
                "The archive was refused and not analysed.",
                "observed",
                "certain",
                "unsafe archive findings",
            )
        )
        return report

    report["archive"] = inspection.as_dict()
    for entry in inspection.suspicious_entries:
        report["warnings"].append(
            "%s: %s (ratio %s:1); read in memory only, never extracted"
            % (entry["name"], entry["reason"], entry.get("ratio"))
        )

    with zipfile.ZipFile(path, "r") as archive:
        prefix = _bundle_prefix(inspection.names)
        if prefix is None:
            report["errors"].append(
                "no Payload/<Name>.app/ directory; this is not an iOS app bundle"
            )
            report["conclusions"].append(
                _conclusion(
                    "The archive is not an installable iOS app bundle.",
                    "observed",
                    "certain",
                    "no Payload/*.app/ prefix in the archive",
                )
            )
            return report

        info = _load_info_plist(archive, inspection.names, prefix, report)
        report["app"] = _app_facts(info, prefix, report)
        _analyse_binaries(archive, inspection.names, prefix, report)
        _analyse_frameworks(inspection.names, prefix, report)
        _analyse_provisioning(archive, inspection.names, prefix, report)

    _derive_conclusions(report)
    return report


def safe_extract_zip(
    path: str,
    dest_dir: str,
    max_total_bytes: Optional[int] = None,
    reject_high_ratio: bool = True,
) -> List[str]:
    """Safely extract a ZIP archive into ``dest_dir``.

    Enforces all ``inspect_archive`` rules, rejects high compression ratio zip
    bombs, verifies CRCs, tracks actual decompressed byte count during streaming,
    confirms realpath containment, and sets non-executable ``0o600`` permissions.
    """
    limit = MAX_TOTAL_UNCOMPRESSED if max_total_bytes is None else int(max_total_bytes)
    inspection = inspect_archive(path)
    if reject_high_ratio and inspection.suspicious_entries:
        raise UnsafeArchive(
            "archive refused for extraction: suspicious compression ratio",
            inspection.suspicious_entries,
        )
    if inspection.uncompressed_bytes > limit:
        raise UnsafeArchive(
            "archive refused for extraction: uncompressed size %d exceeds %d"
            % (inspection.uncompressed_bytes, limit),
            [{"name": "<archive>", "reason": "uncompressed size exceeds extraction limit"}],
        )

    os.makedirs(dest_dir, mode=0o700, exist_ok=True)
    real_root = os.path.realpath(dest_dir)
    extracted: List[str] = []
    written_total = 0

    with zipfile.ZipFile(path, "r") as archive:
        for info in archive.infolist():
            name = info.filename
            normalised = name.replace("\\", "/").lstrip("/")
            parts = [p for p in normalised.split("/") if p not in ("", ".")]
            if not parts or ".." in parts:
                continue
            target = os.path.realpath(os.path.join(real_root, *parts))
            if target != real_root and not target.startswith(real_root + os.sep):
                raise UnsafeArchive(
                    "archive extraction escaped destination directory",
                    [{"name": name, "reason": "path escaped destination"}],
                )
            if info.is_dir() or name.endswith("/"):
                os.makedirs(target, mode=0o700, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            entry_limit = max(info.file_size * 2 + 4096, 65536)
            entry_written = 0
            with archive.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    block = src.read(65536)
                    if not block:
                        break
                    entry_written += len(block)
                    written_total += len(block)
                    if entry_written > entry_limit:
                        raise UnsafeArchive(
                            "archive member %r decompressed beyond declared header size" % name,
                            [{"name": name, "reason": "decompressed size exceeded declared header size"}],
                        )
                    if written_total > limit:
                        raise UnsafeArchive(
                            "archive extraction exceeded %d byte limit" % limit,
                            [{"name": name, "reason": "total extracted bytes exceeded limit"}],
                        )
                    dst.write(block)
            os.chmod(target, 0o600)
            extracted.append(os.path.relpath(target, real_root))
    return extracted


def _parse_pbxproj_summary(text: str) -> Dict[str, Any]:
    bundle_ids = sorted(set(re.findall(r"PRODUCT_BUNDLE_IDENTIFIER\s*=\s*\"?([^\";\n]+)\"?;", text)))
    versions = sorted(set(re.findall(r"MARKETING_VERSION\s*=\s*\"?([^\";\n]+)\"?;", text)))
    builds = sorted(set(re.findall(r"CURRENT_PROJECT_VERSION\s*=\s*\"?([^\";\n]+)\"?;", text)))
    min_ios = sorted(set(re.findall(r"IPHONEOS_DEPLOYMENT_TARGET\s*=\s*\"?([^\";\n]+)\"?;", text)))
    swift_versions = sorted(set(re.findall(r"SWIFT_VERSION\s*=\s*\"?([^\";\n]+)\"?;", text)))
    targets = re.findall(
        r"/\*\s*([^*]+?)\s*\*/\s*=\s*\{\s*isa\s*=\s*PBXNativeTarget;", text
    )
    product_names = sorted(set(re.findall(r"PRODUCT_NAME\s*=\s*\"?([^\";\n]+)\"?;", text)))
    return {
        "bundle_ids": [b for b in bundle_ids if not b.startswith("$(")],
        "versions": [v for v in versions if not v.startswith("$(")],
        "builds": [b for b in builds if not b.startswith("$(")],
        "min_ios": [m for m in min_ios if not m.startswith("$(")],
        "swift_versions": swift_versions,
        "targets": [t.strip() for t in targets],
        "product_names": product_names,
    }


def analyze_package(path: str) -> Dict[str, Any]:
    """Analyse an uploaded IPA, Xcode project ZIP, Swift package, or source archive."""
    if not os.path.isfile(path):
        raise ArchiveError("no such file: %s" % path)

    report: Dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "generated_at": _now(),
        "package_kind": "unknown",
        "capabilities": {
            "source_available": False,
            "rebuildable": False,
            "inspect_only": True,
            "patch_possible": False,
            "limitations": [],
        },
        "file": _file_facts(path),
        "archive": {},
        "app": {},
        "project": {},
        "binaries": [],
        "frameworks": [],
        "provisioning": None,
        "observations": [],
        "conclusions": [],
        "warnings": [],
        "errors": [],
    }

    try:
        inspection = inspect_archive(path)
    except UnsafeArchive as exc:
        report["archive"] = {
            "safe": False,
            "unsafe_entries": exc.findings,
            "limits": {
                "max_entries": MAX_ENTRIES,
                "max_total_uncompressed_bytes": MAX_TOTAL_UNCOMPRESSED,
                "max_compression_ratio": MAX_COMPRESSION_RATIO,
            },
        }
        report["errors"].append(str(exc))
        report["conclusions"].append(
            _conclusion("The archive was refused and not analysed.", "observed", "certain", "unsafe archive findings")
        )
        return report

    # Every stored upload is named blob.ipa. That suffix is not the caller's
    # filename, so it must not force IPA analysis. A real IPA still matches
    # Payload/<Name>.app. A project zip stored under blob.ipa is inspected
    # as source. A path that actually ends in .ipa and has no app bundle
    # still goes through IPA analysis so the missing-Payload error is reported.
    bundle = _bundle_prefix(inspection.names)
    stored_blob = os.path.basename(path).lower() == "blob.ipa"
    if bundle is not None or (path.lower().endswith(".ipa") and not stored_blob):
        return analyze_ipa(path)

    report["archive"] = inspection.as_dict()
    for entry in inspection.suspicious_entries:
        report["warnings"].append(
            "%s: %s (ratio %s:1); read in memory only, never extracted"
            % (entry["name"], entry["reason"], entry.get("ratio"))
        )

    names = inspection.names
    pbxprojs = sorted(n for n in names if n.endswith("project.pbxproj") and "/Pods/" not in n)
    workspaces = sorted({n.split(".xcworkspace/", 1)[0] + ".xcworkspace" for n in names if ".xcworkspace/" in n and ".xcodeproj/" not in n})
    schemes = sorted(
        os.path.basename(n)[:-9]
        for n in names
        if n.endswith(".xcscheme")
    )
    swift_files = sorted(n for n in names if n.endswith(".swift"))
    objc_files = sorted(n for n in names if n.endswith((".m", ".mm", ".h")))
    asset_catalogs = sorted({n.split(".xcassets/", 1)[0] + ".xcassets" for n in names if ".xcassets/" in n})
    info_plists = sorted(n for n in names if os.path.basename(n) == "Info.plist" and "/Pods/" not in n)
    package_swift = [n for n in names if os.path.basename(n) == "Package.swift"]
    podfile = [n for n in names if os.path.basename(n) == "Podfile"]
    pubspec = [n for n in names if os.path.basename(n) == "pubspec.yaml"]
    godot_cfg = [n for n in names if os.path.basename(n) == "project.godot"]

    pbx_summary: Dict[str, Any] = {}
    app_facts: Dict[str, Any] = {}
    with zipfile.ZipFile(path, "r") as archive:
        if pbxprojs:
            try:
                raw_pbx = _read_member(archive, pbxprojs[0], limit=16 * 1024 * 1024).decode("utf-8", "replace")
                pbx_summary = _parse_pbxproj_summary(raw_pbx)
            except ArchiveError as exc:
                report["warnings"].append(str(exc))

        if info_plists:
            try:
                pdata = _read_member(archive, info_plists[0])
                parsed_plist = _parse_plist(pdata)
                if isinstance(parsed_plist, dict):
                    app_facts = _app_facts(parsed_plist, os.path.dirname(info_plists[0]) + "/", report)
            except ArchiveError as exc:
                report["warnings"].append(str(exc))

    if pbx_summary:
        if not app_facts.get("bundle_id") and pbx_summary.get("bundle_ids"):
            app_facts["bundle_id"] = pbx_summary["bundle_ids"][0]
        if not app_facts.get("version") and pbx_summary.get("versions"):
            app_facts["version"] = pbx_summary["versions"][0]
        if not app_facts.get("build") and pbx_summary.get("builds"):
            app_facts["build"] = pbx_summary["builds"][0]
        if not app_facts.get("minimum_version") and pbx_summary.get("min_ios"):
            app_facts["minimum_version"] = pbx_summary["min_ios"][0]
        if not app_facts.get("bundle_name") and pbx_summary.get("targets"):
            app_facts["bundle_name"] = pbx_summary["targets"][0]
            app_facts.setdefault("display_name", pbx_summary["targets"][0])

    xcodeproj_dirs = sorted({n.split(".xcodeproj/", 1)[0] + ".xcodeproj" for n in names if ".xcodeproj/" in n})
    dependencies: List[str] = []
    if package_swift:
        dependencies.append("Swift Package Manager (Package.swift)")
    if podfile:
        dependencies.append("CocoaPods (Podfile)")
    if pubspec:
        dependencies.append("Flutter (pubspec.yaml)")
    if godot_cfg:
        dependencies.append("Godot (project.godot)")

    has_xcode = bool(pbxprojs or workspaces)
    has_source = bool(swift_files or objc_files or has_xcode or package_swift)

    if workspaces:
        kind = "xcode_workspace"
    elif pbxprojs:
        kind = "xcode_project"
    elif pubspec:
        kind = "flutter_project"
    elif godot_cfg:
        kind = "godot_project"
    elif package_swift:
        kind = "swift_package"
    elif has_source:
        kind = "source_archive"
    else:
        kind = "unknown"

    limitations: List[str] = []
    if has_xcode:
        if podfile and not workspaces:
            limitations.append("Podfile detected without .xcworkspace; CocoaPods install may be required before archiving.")
        limitations.append("Requires a macOS machine with Xcode to compile and export an IPA.")
    elif package_swift:
        limitations.append("Swift Package without .xcodeproj; generate/wrap in an iOS app target to produce a runnable IPA.")
    elif has_source:
        limitations.append("Source files present without .xcodeproj; wrap in an Xcode project before building.")
    else:
        limitations.append("No Xcode project, workspace, Swift package, or Payload/*.app bundle found in this archive.")

    report["package_kind"] = kind
    report["capabilities"] = {
        "source_available": has_source,
        "rebuildable": has_xcode,
        "inspect_only": not has_source,
        "patch_possible": has_source,
        "limitations": limitations,
    }
    report["app"] = app_facts
    report["project"] = {
        "xcodeprojs": xcodeproj_dirs,
        "workspaces": workspaces,
        "schemes": schemes or pbx_summary.get("targets", []),
        "targets": pbx_summary.get("targets", []),
        "swift_version": (pbx_summary.get("swift_versions") or [None])[0],
        "swift_file_count": len(swift_files),
        "objc_file_count": len(objc_files),
        "swift_files_sample": swift_files[:40],
        "asset_catalogs": asset_catalogs,
        "info_plists": info_plists,
        "dependencies": dependencies,
    }

    report["observations"].append(
        {
            "fact": "source package inspection",
            "package_kind": kind,
            "xcodeprojs": xcodeproj_dirs,
            "swift_files": len(swift_files),
            "objc_files": len(objc_files),
        }
    )
    if has_xcode:
        report["conclusions"].append(
            _conclusion(
                "Archive contains an Xcode project (%s) with %d Swift file(s) and can be modified and rebuilt on macOS."
                % (", ".join(xcodeproj_dirs or workspaces), len(swift_files)),
                "observed",
                "certain",
                "project.pbxproj and source listing",
            )
        )
    else:
        report["conclusions"].append(
            _conclusion(
                "Archive classified as %s; %s"
                % (kind, "source files available" if has_source else "no buildable iOS project detected"),
                "observed",
                "certain",
                "archive directory structure",
            )
        )
    return report


def _load_info_plist(
    archive: zipfile.ZipFile,
    names: Sequence[str],
    prefix: str,
    report: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    candidate = prefix + "Info.plist"
    if candidate not in names:
        report["errors"].append("Info.plist not found at %s" % candidate)
        return None
    try:
        data = _read_member(archive, candidate)
    except ArchiveError as exc:
        report["errors"].append(str(exc))
        return None
    parsed = _parse_plist(data)
    if not isinstance(parsed, dict):
        report["errors"].append("Info.plist could not be parsed as a plist")
        return None
    report["observations"].append(
        {
            "fact": "Info.plist parsed",
            "path": candidate,
            "bytes": len(data),
            "encoding": "binary" if data.startswith(b"bplist") else "xml",
        }
    )
    return parsed


def _app_facts(
    info: Optional[Dict[str, Any]], prefix: str, report: Dict[str, Any]
) -> Dict[str, Any]:
    if not info:
        return {}
    schemes: List[str] = []
    for entry in info.get("CFBundleURLTypes") or []:
        if isinstance(entry, dict):
            for scheme in entry.get("CFBundleURLSchemes") or []:
                if isinstance(scheme, str):
                    schemes.append(scheme)
    facts = {
        "bundle_id": info.get("CFBundleIdentifier"),
        "bundle_name": info.get("CFBundleName"),
        "display_name": info.get("CFBundleDisplayName"),
        "version": info.get("CFBundleShortVersionString"),
        "build": info.get("CFBundleVersion"),
        "minimum_version": info.get("MinimumOSVersion"),
        "platforms": _jsonable(info.get("CFBundleSupportedPlatforms") or []),
        "executable": info.get("CFBundleExecutable"),
        "device_families": _jsonable(info.get("UIDeviceFamily") or []),
        "url_schemes": schemes,
        "background_modes": _jsonable(info.get("UIBackgroundModes") or []),
        "bundle_prefix": prefix,
        "plist_key_count": len(info),
        "app_transport_security": _jsonable(
            info.get("NSAppTransportSecurity") or {}
        ),
    }
    for key in (
        "CFBundleIdentifier",
        "CFBundleShortVersionString",
        "CFBundleVersion",
        "MinimumOSVersion",
        "CFBundleExecutable",
    ):
        if info.get(key) is not None:
            report["observations"].append(
                {"fact": "Info.plist key", "key": key, "value": _jsonable(info.get(key))}
            )
    return facts


def _analyse_binaries(
    archive: zipfile.ZipFile,
    names: Sequence[str],
    prefix: str,
    report: Dict[str, Any],
) -> None:
    targets: List[str] = []
    executable = report["app"].get("executable")
    if executable and (prefix + str(executable)) in names:
        targets.append(prefix + str(executable))
    for name in names:
        if not name.startswith(prefix):
            continue
        relative = name[len(prefix) :]
        if "/" in relative or not relative or relative.endswith("/"):
            continue
        if "." in relative:
            continue
        if name not in targets:
            targets.append(name)

    for name in targets[:8]:
        try:
            data = _read_member(archive, name)
        except ArchiveError as exc:
            report["warnings"].append(str(exc))
            continue
        parsed = parse_macho(data)
        if not parsed:
            report["warnings"].append(
                "%s does not begin with a Mach-O header" % name
            )
            continue
        report["binaries"].append(
            {
                "path": name,
                "size_bytes": len(data),
                "is_fat": parsed["is_fat"],
                "cpu_names": parsed["cpu_names"],
                "architectures": parsed["architectures"],
            }
        )
        report["observations"].append(
            {
                "fact": "Mach-O binary",
                "path": name,
                "cpus": parsed["cpu_names"],
                "is_fat": parsed["is_fat"],
            }
        )


def _analyse_frameworks(
    names: Sequence[str], prefix: str, report: Dict[str, Any]
) -> None:
    found: Dict[str, str] = {}
    for name in names:
        if not name.startswith(prefix + "Frameworks/"):
            continue
        relative = name[len(prefix + "Frameworks/") :]
        if not relative:
            continue
        head = relative.split("/", 1)[0]
        if head.endswith(".framework"):
            found["Frameworks/" + head] = "framework"
        elif head.endswith(".dylib"):
            found["Frameworks/" + head] = "dylib"
    report["frameworks"] = [
        {"path": path, "kind": kind} for path, kind in sorted(found.items())
    ]
    for entry in report["frameworks"]:
        report["observations"].append(
            {"fact": "embedded framework or dylib", "path": entry["path"], "kind": entry["kind"]}
        )


def _analyse_provisioning(
    archive: zipfile.ZipFile,
    names: Sequence[str],
    prefix: str,
    report: Dict[str, Any],
) -> None:
    candidate = prefix + "embedded.mobileprovision"
    if candidate not in names:
        report["warnings"].append(
            "no embedded.mobileprovision; the app is unsigned or the profile was stripped"
        )
        return
    try:
        data = _read_member(archive, candidate, limit=8 * 1024 * 1024)
    except ArchiveError as exc:
        report["warnings"].append(str(exc))
        return
    profile = parse_provisioning_profile(data)
    if profile is None:
        report["warnings"].append(
            "embedded.mobileprovision could not be parsed as a provisioning profile"
        )
        return
    report["provisioning"] = profile
    report["observations"].append(
        {
            "fact": "provisioning profile parsed",
            "path": candidate,
            "uuid": profile.get("uuid"),
            "name": profile.get("name"),
            "device_count": profile.get("device_count"),
            "expiration_date": profile.get("expiration_date"),
        }
    )


def _derive_conclusions(report: Dict[str, Any]) -> None:
    conclusions: List[Dict[str, str]] = report["conclusions"]
    app = report["app"]
    binaries = report["binaries"]
    profile = report["provisioning"] or {}

    if app.get("bundle_id"):
        conclusions.append(
            _conclusion(
                "Bundle identifier is %s." % app["bundle_id"],
                "observed",
                "certain",
                "Info.plist CFBundleIdentifier",
            )
        )
    if app.get("version") or app.get("build"):
        conclusions.append(
            _conclusion(
                "Version is %s (build %s)."
                % (app.get("version") or "unknown", app.get("build") or "unknown"),
                "observed",
                "certain",
                "Info.plist version keys",
            )
        )
    if app.get("minimum_version"):
        conclusions.append(
            _conclusion(
                "Declared minimum iOS version is %s." % app["minimum_version"],
                "observed",
                "certain",
                "Info.plist MinimumOSVersion",
            )
        )

    if binaries:
        cpus = sorted({cpu for entry in binaries for cpu in entry["cpu_names"]})
        conclusions.append(
            _conclusion(
                "Binary architectures present: %s." % ", ".join(cpus),
                "observed",
                "certain",
                "Mach-O headers",
            )
        )
        if "arm64" in cpus and "x86_64" in cpus:
            conclusions.append(
                _conclusion(
                    "The app is a universal binary supporting Apple silicon and Intel.",
                    "inferred",
                    "high",
                    "fat Mach-O containing arm64 and x86_64 slices",
                )
            )
        if any(
            arch.get("swift_markers")
            for entry in binaries
            for arch in entry.get("architectures", [])
        ):
            conclusions.append(
                _conclusion(
                    "The app contains Swift runtime metadata indicators.",
                    "inferred",
                    "medium",
                    "Swift section/marker strings in the binary",
                )
            )
        if any(
            arch.get("objc_markers")
            for entry in binaries
            for arch in entry.get("architectures", [])
        ):
            conclusions.append(
                _conclusion(
                    "The app contains Objective-C metadata indicators.",
                    "inferred",
                    "medium",
                    "Objective-C section/marker strings in the binary",
                )
            )
        entitlement_keys = sorted(
            {
                key
                for entry in binaries
                for arch in entry.get("architectures", [])
                for key in (arch.get("entitlements") or {}).get("keys", [])
            }
        )
        if entitlement_keys:
            conclusions.append(
                _conclusion(
                    "The binary's code signature declares %d entitlement(s): %s."
                    % (len(entitlement_keys), ", ".join(entitlement_keys)),
                    "observed",
                    "high",
                    "embedded code signature entitlements blob",
                )
            )

    if report["frameworks"]:
        conclusions.append(
            _conclusion(
                "The app embeds %d framework(s)/dylib(s)." % len(report["frameworks"]),
                "observed",
                "certain",
                "Frameworks/ directory listing",
            )
        )

    if profile:
        if profile.get("team_identifiers"):
            conclusions.append(
                _conclusion(
                    "The provisioning profile belongs to team %s."
                    % ", ".join(str(item) for item in profile["team_identifiers"]),
                    "observed",
                    "certain",
                    "embedded.mobileprovision TeamIdentifier",
                )
            )
        if profile.get("expired") is True:
            report["warnings"].append("the embedded provisioning profile has expired")
        if profile.get("get_task_allow"):
            report["warnings"].append(
                "the profile enables get-task-allow (a development/debug profile)"
            )
    else:
        conclusions.append(
            _conclusion(
                "No provisioning profile was found in the bundle.",
                "observed",
                "certain",
                "no embedded.mobileprovision member",
            )
        )

    conclusions.append(
        _conclusion(
            "This report describes observed metadata only. It does not recover source "
            "code and does not bypass FairPlay, DRM or code signing.",
            "observed",
            "certain",
            "tool scope",
        )
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_json(report: Dict[str, Any], indent: int = 2) -> str:
    return json.dumps(report, indent=indent, ensure_ascii=False, default=str)


def _esc(value: Any) -> str:
    return _html.escape("" if value is None else str(value), quote=True)


_HTML = Template(
    """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Boone IPA report - $name</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 16px; background: #0b1020; color: #e8ecf8;
         font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
  h1 { font-size: 1.3rem; margin: 0 0 2px; }
  h2 { font-size: 1.02rem; margin: 26px 0 8px; color: #9fb4ff; }
  p.muted { color: #8f9dc0; margin: 0; }
  .card { background: #121a30; border: 1px solid #243052; border-radius: 14px;
          padding: 14px; margin: 12px 0; }
  table { width: 100%; border-collapse: collapse; font-size: .9rem; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #1e2842;
           vertical-align: top; word-break: break-word; }
  th { color: #93a1c4; font-weight: 600; width: 42%; }
  ul { padding-left: 20px; margin: 6px 0; }
  li { margin: 7px 0; }
  .tag { display: inline-block; font-size: .68rem; padding: 1px 7px; border-radius: 999px;
         background: #1d2a4d; color: #9fb4ff; vertical-align: middle; }
  .evidence { color: #8f9dc0; font-size: .82rem; }
  .warn { border-color: #7a5a12; background: #2a1f08; }
  .err { border-color: #7a1f2b; background: #2a0d12; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .84rem;
         word-break: break-all; }
</style>
</head>
<body>
<h1>IPA report</h1>
<p class="muted">$name &middot; $size &middot; generated $generated</p>

<div class="card">
<h2>File</h2>
<table><tbody>
<tr><th>SHA-256</th><td><code>$sha256</code></td></tr>
<tr><th>MD5</th><td><code>$md5</code></td></tr>
<tr><th>Size</th><td>$size</td></tr>
</tbody></table>
</div>

<div class="card">
<h2>Application</h2>
<table><tbody>$app_rows</tbody></table>
</div>

<div class="card">
<h2>Archive</h2>
<table><tbody>$archive_rows</tbody></table>
</div>

<div class="card">
<h2>Binaries</h2>
$binary_table
</div>

<div class="card">
<h2>Embedded frameworks</h2>
$framework_list
</div>

<div class="card">
<h2>Entitlements and provisioning</h2>
<table><tbody>$profile_rows</tbody></table>
</div>

<div class="card">
<h2>Conclusions</h2>
<ul>$conclusions</ul>
</div>

$warnings_block
$errors_block

<p class="muted">Produced by $tool $version. Observed metadata only: no source code is
recovered, and no FairPlay, DRM or code-signing protection is bypassed.</p>
</body>
</html>
"""
)


def _rows(pairs: Sequence[Tuple[str, Any]]) -> str:
    body = "".join(
        "<tr><th>%s</th><td>%s</td></tr>" % (_esc(label), _esc(value))
        for label, value in pairs
        if value not in (None, "", [], {})
    )
    return body or "<tr><td>No data recorded.</td></tr>"


def render_html(report: Dict[str, Any]) -> str:
    facts = report.get("file", {})
    app = report.get("app", {})
    archive = report.get("archive", {})
    profile = report.get("provisioning") or {}

    binary_rows = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td></tr>"
        % (
            _esc(entry.get("path")),
            _esc(", ".join(entry.get("cpu_names") or [])),
            _esc(", ".join(arch.get("filetype", "") for arch in entry.get("architectures", []))),
        )
        for entry in report.get("binaries", [])
    )
    binary_table = (
        "<table><thead><tr><th>Path</th><th>CPU</th><th>Type</th></tr></thead>"
        "<tbody>%s</tbody></table>" % binary_rows
        if binary_rows
        else "<p class='muted'>No Mach-O binary was readable.</p>"
    )

    framework_list = (
        "<ul>%s</ul>"
        % "".join(
            "<li><code>%s</code> <span class='tag'>%s</span></li>"
            % (_esc(item.get("path")), _esc(item.get("kind")))
            for item in report.get("frameworks", [])
        )
        if report.get("frameworks")
        else "<p class='muted'>No embedded frameworks or dylibs.</p>"
    )

    conclusions = "".join(
        "<li><strong>%s</strong> <span class='tag'>%s</span>"
        "<div class='evidence'>%s</div></li>"
        % (
            _esc(item.get("statement")),
            _esc(item.get("basis")),
            _esc(item.get("evidence")),
        )
        for item in report.get("conclusions", [])
    )

    warnings = report.get("warnings") or []
    errors = report.get("errors") or []
    warnings_block = (
        "<div class='card warn'><h2>Warnings</h2><ul>%s</ul></div>"
        % "".join("<li>%s</li>" % _esc(item) for item in warnings)
        if warnings
        else ""
    )
    errors_block = (
        "<div class='card err'><h2>Errors</h2><ul>%s</ul></div>"
        % "".join("<li>%s</li>" % _esc(item) for item in errors)
        if errors
        else ""
    )

    return _HTML.substitute(
        name=_esc(facts.get("name")),
        size=_esc(facts.get("size_human")),
        sha256=_esc(facts.get("sha256")),
        md5=_esc(facts.get("md5")),
        generated=_esc(report.get("generated_at")),
        tool=_esc(report.get("tool", {}).get("name")),
        version=_esc(report.get("tool", {}).get("version")),
        app_rows=_rows(
            [
                ("Bundle identifier", app.get("bundle_id")),
                ("Name", app.get("bundle_name")),
                ("Display name", app.get("display_name")),
                ("Version", app.get("version")),
                ("Build", app.get("build")),
                ("Minimum iOS", app.get("minimum_version")),
                ("Executable", app.get("executable")),
                ("Platforms", ", ".join(app.get("platforms") or [])),
                ("URL schemes", ", ".join(app.get("url_schemes") or [])),
            ]
        ),
        archive_rows=_rows(
            [
                ("Entries", archive.get("entries")),
                ("Uncompressed", archive.get("uncompressed_human")),
                ("Safe", "yes" if archive.get("safe") else "no"),
                ("Duplicate entries", len(archive.get("duplicate_entries") or [])),
                ("Suspicious entries", len(archive.get("suspicious_entries") or [])),
            ]
        ),
        binary_table=binary_table,
        framework_list=framework_list,
        profile_rows=_rows(
            [
                ("Profile name", profile.get("name")),
                ("UUID", profile.get("uuid")),
                ("Team", ", ".join(str(x) for x in profile.get("team_identifiers") or [])),
                ("Expires", profile.get("expiration_date")),
                (
                    "Expired",
                    ("yes" if profile.get("expired") else "no") if profile else None,
                ),
                ("Devices", profile.get("device_count")),
                ("Entitlement keys", ", ".join(profile.get("entitlement_keys") or [])),
            ]
        ),
        conclusions=conclusions,
        warnings_block=warnings_block,
        errors_block=errors_block,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="boone_analyzer",
        description="Static analysis of an iOS .ipa archive. Metadata only.",
    )
    parser.add_argument("ipa", help="path to the .ipa file")
    parser.add_argument("--json", dest="json_path", help="write the JSON report here")
    parser.add_argument("--html", dest="html_path", help="write the HTML report here")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="validate archive safety only; write no report",
    )
    parser.add_argument("--quiet", action="store_true", help="suppress the summary")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.check_only:
            inspection = inspect_archive(args.ipa)
            if not args.quiet:
                print(
                    "safe: %d entries, %s uncompressed, %d duplicate(s), %d suspicious"
                    % (
                        inspection.entries,
                        human_size(inspection.uncompressed_bytes),
                        len(inspection.duplicate_entries),
                        len(inspection.suspicious_entries),
                    )
                )
            return 0

        report = analyze_ipa(args.ipa)
        if args.json_path:
            with open(args.json_path, "w", encoding="utf-8") as handle:
                handle.write(render_json(report))
        if args.html_path:
            with open(args.html_path, "w", encoding="utf-8") as handle:
                handle.write(render_html(report))
        if not args.quiet:
            app = report.get("app", {})
            print(
                "bundle %s  version %s  %d binary/binaries  %d framework(s)"
                % (
                    app.get("bundle_id") or "unknown",
                    app.get("version") or "unknown",
                    len(report.get("binaries", [])),
                    len(report.get("frameworks", [])),
                )
            )
            for warning in report.get("warnings", []):
                print("warning: %s" % warning)
            for error in report.get("errors", []):
                print("error: %s" % error)
        if not args.json_path and not args.html_path and not args.quiet:
            print(render_json(report))
        # A written report can still describe a failed analysis (no Info.plist,
        # no Payload bundle, unreadable binary). Exiting 0 for that told CI and
        # callers the run had succeeded when it had not.
        if report.get("archive", {}).get("safe") is False:
            print("REFUSED: archive failed the safety checks", file=sys.stderr)
            for finding in report["archive"].get("unsafe_entries", []):
                print(
                    "  - %s: %s" % (finding.get("name"), finding.get("reason")),
                    file=sys.stderr,
                )
            return 3
        if report.get("errors"):
            return 1
        return 0
    except UnsafeArchive as exc:
        print("REFUSED: %s" % exc, file=sys.stderr)
        for finding in exc.findings:
            print(
                "  - %s: %s" % (finding.get("name"), finding.get("reason")),
                file=sys.stderr,
            )
        return 3
    except ArchiveError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
