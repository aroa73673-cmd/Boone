"""Builders for synthetic IPA fixtures used by the analyzer tests.

Everything here is generated from bytes: real Mach-O and fat headers, a real
embedded entitlements SuperBlob, a binary plist Info.plist and a CMS-shaped
provisioning profile. The tests therefore exercise the same code paths as a
genuine app, without committing any proprietary binary to the repository.
"""

from __future__ import annotations

import datetime
import plistlib
import struct
import zipfile
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple, Union

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE

CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
SUBTYPE_ARM64 = 0
SUBTYPE_ARM64E = 2
SUBTYPE_X86_64 = 3

MH_EXECUTE = 2
MH_DYLIB = 6

LC_CODE_SIGNATURE = 0x1D
LC_BUILD_VERSION = 0x32
PLATFORM_MACOS = 1
PLATFORM_IOS = 2
PLATFORM_IOSSIMULATOR = 7
CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_EMBEDDED_ENTITLEMENTS = 0xFADE7171
CSSLOT_ENTITLEMENTS = 5

DEFAULT_BUNDLE_ID = "com.example.demo"
DEFAULT_APP_DIR = "Payload/Demo.app/"


def entitlements_blob(entitlements: Dict[str, Any]) -> bytes:
    """Build an embedded-signature SuperBlob holding one entitlements blob."""
    inner = plistlib.dumps(entitlements, fmt=plistlib.FMT_XML)
    sub_blob = struct.pack(">II", CSMAGIC_EMBEDDED_ENTITLEMENTS, 8 + len(inner)) + inner
    index = struct.pack(">II", CSSLOT_ENTITLEMENTS, 12 + 8)
    header = struct.pack(">III", CSMAGIC_EMBEDDED_SIGNATURE, 12 + len(index) + len(sub_blob), 1)
    return header + index + sub_blob


def macho(
    filetype: int = MH_EXECUTE,
    cputype: int = CPU_ARM64,
    subtype: int = SUBTYPE_ARM64,
    entitlements: Optional[Dict[str, Any]] = None,
    swift: bool = False,
    objc: bool = False,
    big_endian: bool = False,
    platform: Optional[int] = None,
) -> bytes:
    """Build a minimal but well-formed 64-bit Mach-O image.

    Real arm64 and x86_64 images are little-endian; ``big_endian`` exists so the
    parser's other byte order is exercised too. ``platform`` adds an
    LC_BUILD_VERSION command for that platform (PLATFORM_IOS for a device app).
    """
    endian = ">" if big_endian else "<"
    header_size = 32
    signature = entitlements_blob(entitlements) if entitlements is not None else b""
    commands = b""
    ncmds = 0
    if platform is not None:
        # cmd, cmdsize, platform, minos (17.0), sdk (17.0), ntools
        commands += struct.pack(endian + "IIIIII", LC_BUILD_VERSION, 24, platform, 0x110000, 0x110000, 0)
        ncmds += 1
    if entitlements is not None:
        # cmd, cmdsize, dataoff (from the start of this slice), datasize
        dataoff = header_size + len(commands) + 16
        commands += struct.pack(endian + "IIII", LC_CODE_SIGNATURE, 16, dataoff, len(signature))
        ncmds += 1
    header = (
        struct.pack(endian + "I", MH_MAGIC_64)
        + struct.pack(endian + "iiIIII", cputype, subtype, filetype, ncmds, len(commands), 0)
        + struct.pack(endian + "I", 0)  # reserved
    )
    body = b""
    if swift:
        body += b"\x00__swift5_types\x00"
    if objc:
        body += b"\x00__objc_classlist\x00"
    return header + commands + signature + body


def fat_macho(slices: Sequence[Tuple[int, int, bytes]]) -> bytes:
    """Build a universal binary from (cputype, subtype, image) triples."""
    table_size = 8 + 20 * len(slices)
    table = struct.pack(">II", FAT_MAGIC, len(slices))
    payload = b""
    offset = table_size
    for cputype, subtype, image in slices:
        table += struct.pack(">iiIII", cputype, subtype, offset, len(image), 0)
        payload += image
        offset += len(image)
    return table + payload


def info_plist(**overrides: Any) -> bytes:
    """A binary Info.plist as Xcode writes it."""
    data: Dict[str, Any] = {
        "CFBundleIdentifier": DEFAULT_BUNDLE_ID,
        "CFBundleName": "Demo",
        "CFBundleDisplayName": "Demo App",
        "CFBundleShortVersionString": "1.2.3",
        "CFBundleVersion": "45",
        "CFBundleExecutable": "Demo",
        "MinimumOSVersion": "17.0",
        "CFBundleSupportedPlatforms": ["iPhoneOS"],
        "UIDeviceFamily": [1, 2],
        "CFBundleURLTypes": [{"CFBundleURLSchemes": ["demoapp"]}],
    }
    data.update(overrides)
    return plistlib.dumps(data, fmt=plistlib.FMT_BINARY)


def provisioning_profile(
    expires_in_days: int = 365,
    devices: int = 2,
    get_task_allow: bool = False,
    team_id: str = "ABCDE12345",
    name: str = "Demo Development",
) -> bytes:
    """A CMS-shaped provisioning profile: DER-ish framing around an XML plist."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)
    payload = {
        "UUID": "11111111-2222-3333-4444-555555555555",
        "Name": name,
        "AppIDName": "Demo",
        "TeamName": "Demo Team",
        "TeamIdentifier": [team_id],
        "ApplicationIdentifierPrefix": [team_id],
        "CreationDate": now - datetime.timedelta(days=30),
        "ExpirationDate": now + datetime.timedelta(days=expires_in_days),
        "Platform": ["iOS"],
        "ProvisionedDevices": ["device-%d" % index for index in range(devices)],
        "DeveloperCertificates": [b"cert-1"],
        "Entitlements": {
            "application-identifier": "%s.%s" % (team_id, DEFAULT_BUNDLE_ID),
            "get-task-allow": get_task_allow,
        },
    }
    return b"\x30\x82\x0f\xa0junk-cms-header" + plistlib.dumps(payload, fmt=plistlib.FMT_XML) + b"\x00cms-signature"


ZipMember = Union[str, zipfile.ZipInfo]


def write_zip(path: str, members: Iterable[Tuple[ZipMember, bytes]], compression: int = zipfile.ZIP_DEFLATED) -> str:
    """Write an arbitrary ZIP, including hostile member names and types."""
    import warnings

    with warnings.catch_warnings():
        # Writing the same name twice is the point of the duplicate-member tests.
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(path, "w", compression) as archive:
            for member, data in members:
                archive.writestr(member, data)
    return path


def special_member(name: str, mode: int) -> zipfile.ZipInfo:
    """A ZipInfo whose Unix mode (type and permission bits) is ``mode``."""
    info = zipfile.ZipInfo(name)
    info.create_system = 3  # Unix
    info.external_attr = (mode & 0xFFFF) << 16
    return info


def symlink_member(name: str) -> zipfile.ZipInfo:
    return special_member(name, 0o120777)


def build_ipa(
    path: str,
    *,
    binary: Optional[bytes] = None,
    info: Optional[bytes] = None,
    profile: Optional[bytes] = None,
    frameworks: Sequence[str] = (),
    extra: Optional[Dict[str, bytes]] = None,
    app_dir: str = DEFAULT_APP_DIR,
) -> str:
    """Write a plausible IPA. Pass ``info=b""`` style overrides to break parts."""
    members = []
    members.append((app_dir + "Info.plist", info if info is not None else info_plist()))
    members.append((app_dir + "Demo", binary if binary is not None else macho(swift=True)))
    if profile is not None:
        members.append((app_dir + "embedded.mobileprovision", profile))
    for framework in frameworks:
        members.append((app_dir + "Frameworks/%s/%s" % (framework, framework[: -len(".framework")]), macho(filetype=MH_DYLIB)))
    for name, data in (extra or {}).items():
        members.append((name, data))
    return write_zip(path, members)
