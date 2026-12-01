# IPA analyzer

`tools/boone_analyzer.py` reads an `.ipa` and reports what is literally inside
it. It is standard-library only (Python 3.9+) and never needs a Mac.

```sh
python3 tools/boone_analyzer.py App.ipa                    # human summary
python3 tools/boone_analyzer.py App.ipa --json report.json  # machine report
python3 tools/boone_analyzer.py App.ipa --html report.html  # shareable report
python3 tools/boone_analyzer.py App.ipa --check-only        # exit code only
```

Exit codes: `0` analysed with no errors, `1` analysed but the report records
errors (for example a missing `Info.plist`), `2` not a readable IPA, `3` archive
refused as unsafe. An unsafe archive is refused from its metadata before the
CRC scan runs.

## What it reads

| Area | Detail |
| --- | --- |
| Archive | entry count, compressed/uncompressed size, duplicate names |
| `Info.plist` | bundle id, version, build, display name, minimum iOS, platforms, URL schemes, executable name |
| Mach-O | magic, CPU (arm64, arm64e, x86_64, …), 32/64-bit, file type, universal ("fat") slices |
| Linking | embedded frameworks, dylibs and their load paths |
| Code | Swift markers (`__swift5_*`, `libswiftCore`), Objective-C markers (`__objc_*`) |
| Entitlements | parsed from the embedded code signature (`SuperBlob`, type 5) |
| Provisioning | CMSSignedData-wrapped plist: name, UUID, team, expiry, device count, `get-task-allow` |
| Integrity | SHA-256 of the file, per-member CRC from the zip directory |

## Observed vs concluded

The report keeps these apart on purpose:

* `observations` — literal values read from the file.
* `conclusions` — short statements, each with `basis` (`observed` or
  `inferred`), `confidence` and `evidence`.

Nothing in a conclusion claims access to source code. An encrypted App Store
binary produces observations about its Mach-O header and a conclusion that the
contents are encrypted — never an attempt to decrypt it.

## Security model

The analyzer **never extracts the archive to disk**. Every member is decompressed
in memory with a hard byte cap, which structurally removes the usual zip-slip
class of bugs. On top of that it refuses:

* absolute paths (`/etc/passwd`), drive-letter paths, `..` traversal;
* symlinks and any member whose type is not a regular file or directory;
* duplicate member names, compared case-insensitively (a classic "overwrite the
  plist" trick);
* archives over 200 000 entries or 8 GiB uncompressed.

An entry whose compression ratio exceeds 200:1 (above 64 KiB uncompressed) is
**flagged, not refused**: it appears under `archive.suspicious_entries` and as a
report warning. Nothing is ever extracted and every in-memory read is capped at
64 MiB, so a decompression bomb cannot exhaust memory or disk, while legitimate
zero-padded game assets are still analysed.

Truncated zips, random bytes and files that are not zips raise `ArchiveError`
and produce exit code 2. Refusals produce exit code 3 and an `archive.safe:
false` report with the offending entry names, so the refusal is explainable.

Limits are constants at the top of the module and are also echoed in every
report under `archive.limits`.

## Report shape

```jsonc
{
  "schema": "boone.ipa-report",
  "file":    { "name": "...", "size_bytes": 0, "sha256": "..." },
  "archive": { "safe": true, "entries": 0, "unsafe_entries": [], "limits": {} },
  "app":     { "bundle_id": "...", "version": "...", "minimum_version": "..." },
  "binaries":[{ "path": "...", "cpu_names": ["arm64"],
                "architectures": [{ "cpu": "arm64", "bits": 64,
                                    "entitlements": { "keys": [], "detail": {} } }] }],
  "frameworks": [], "provisioning": {}, "observations": [], "conclusions": [],
  "warnings": [], "errors": []
}
```

## Tests

`tests/ipa_fixtures.py` synthesises the fixtures from bytes: a real thin and fat
Mach-O header, a real embedded entitlements blob, a binary plist and a
CMS-shaped profile wrapper. No proprietary IPA is committed.

* `tests/test_archive_security.py` — traversal, symlinks, duplicates, bombs,
  truncation; asserts no file is ever written outside the temp directory.
* `tests/test_analyzer.py` — metadata, architectures, entitlements, report
  rendering and HTML escaping of untrusted values.
