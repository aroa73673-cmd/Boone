#!/usr/bin/env bash
# write-provenance.sh — record exactly what produced this IPA.
#
# Usage:
#   ./scripts/write-provenance.sh --app SLUG [--ipa PATH] [--registry PATH]
#
# Writes build/provenance/provenance.json, build/provenance/provenance.md and
# <ipa>.sha256. Fails if the evidence is missing: no IPA means nothing to
# describe, and no measured Xcode version means the manifest would be a guess.
#
# Independent verification (any machine, no Xcode):
#   python3 scripts/verify-ipa.py BooneApp-unsigned.ipa
#   shasum -a 256 -c BooneApp-unsigned.ipa.sha256
set -euo pipefail

fail() { echo "ERROR (provenance): $*" >&2; exit 1; }
note() { echo "  $*"; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

SLUG=""
IPA=""
REGISTRY="apps/registry.json"
APPS_DIR="apps"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)      [[ $# -ge 2 ]] || fail "--app needs a value"; SLUG="$2"; shift 2 ;;
    --ipa)      [[ $# -ge 2 ]] || fail "--ipa needs a value"; IPA="$2"; shift 2 ;;
    --registry) [[ $# -ge 2 ]] || fail "--registry needs a value"; REGISTRY="$2"; shift 2 ;;
    --apps-dir) [[ $# -ge 2 ]] || fail "--apps-dir needs a value"; APPS_DIR="$2"; shift 2 ;;
    -h|--help)  sed -n '2,17p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)          fail "unknown argument: $1 (run --help)" ;;
  esac
done
[[ -n "${SLUG}" ]] || fail "--app is required."
[[ -f "${REGISTRY}" ]] || fail "${REGISTRY} not found."
command -v python3 >/dev/null 2>&1 || fail "python3 is required."
command -v git >/dev/null 2>&1 || fail "git is required (the source commit is part of the manifest)."

if [[ -z "${IPA}" ]]; then
  IPA="$(find build -maxdepth 1 -name '*.ipa' -print -quit 2>/dev/null || true)"
fi
[[ -n "${IPA}" && -s "${IPA}" ]] \
  || fail "no IPA in build/. Provenance cannot describe a build that produced nothing."

# Package invokes this before uploading any artifacts. Boone's unsigned build
# always writes <scheme>-unsigned.ipa in build/; do not let an invalid IPA ship.
if [[ "${IPA}" == *-unsigned.ipa ]]; then
  python3 scripts/verify-ipa.py "${IPA}"
fi
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  for unsigned in build/*-unsigned.ipa; do
    [[ -f "${unsigned}" ]] || continue
    if [[ ! "${unsigned}" -ef "${IPA}" ]]; then
      python3 scripts/verify-ipa.py "${unsigned}"
    fi
  done
fi

COMMIT="$(git rev-parse HEAD 2>/dev/null || true)"
[[ -n "${COMMIT}" ]] || fail "not a git repository (or no commits): the source commit is required evidence."

command -v xcodebuild >/dev/null 2>&1 \
  || fail "xcodebuild not found. Provenance records the real toolchain, so it runs on the macOS runner (see docs/OPERATIONS.md)."

XCODE_VERSION="$(xcodebuild -version | awk 'NR==1{print $2}')"
XCODE_BUILD="$(xcodebuild -version | awk 'NR==2{print $3}')"
SDK_VERSION="$(xcrun --sdk iphoneos --show-sdk-version 2>/dev/null || echo unknown)"
SWIFT_VERSION="$(swift --version 2>/dev/null | awk 'NR==1{print $4}' || echo unknown)"
MACOS_VERSION="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
RUNNER_LABEL="${RUNNER_LABEL:-${MACOS_RUNNER:-}}"

echo "=== provenance: ${SLUG} ==="
note "ipa: ${IPA}"
note "xcode: ${XCODE_VERSION} (${XCODE_BUILD}), iOS SDK ${SDK_VERSION}"

python3 - "${SLUG}" "${IPA}" "${REGISTRY}" "${APPS_DIR}" "${XCODE_VERSION}" "${XCODE_BUILD}" \
          "${SDK_VERSION}" "${SWIFT_VERSION}" "${MACOS_VERSION}" "${RUNNER_LABEL}" <<'PY'
import json
import os
import sys

sys.path.insert(0, "scripts")
import provenance_lib
import registry_lib

(slug, ipa, registry_path, apps_dir, xcode, xcode_build,
 sdk, swift, macos, runner_label) = sys.argv[1:11]

registry = registry_lib.load(registry_path)
toolchain = {
    "xcode": xcode,
    "xcode_build": xcode_build,
    "ios_sdk": sdk,
    "swift": swift,
    "macos": macos,
    "runner_label": runner_label,
}
finished_at = __import__("subprocess").check_output(
    ["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"], text=True
).strip()

manifest = provenance_lib.build_manifest(
    slug, ipa, toolchain, registry,
    registry_path=registry_path, apps_dir=apps_dir,
    env=os.environ, finished_at=finished_at,
)
paths = provenance_lib.write_outputs(manifest, ipa)
print("  wrote %s" % paths["json"])
print("  wrote %s" % paths["markdown"])
print("  wrote %s" % paths["sha256"])

output = os.environ.get("GITHUB_OUTPUT")
if output:
    with open(output, "a", encoding="utf-8") as handle:
        handle.write("ipa_sha256=%s\n" % manifest["artifacts"]["ipa_sha256"])
        handle.write("ipa_bytes=%s\n" % manifest["artifacts"]["ipa_bytes"])

print("IPA SHA-256: %s" % manifest["artifacts"]["ipa_sha256"])
PY

echo "PROVENANCE WRITTEN"
