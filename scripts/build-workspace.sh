#!/usr/bin/env bash
# build-workspace.sh — Validate, resolve dependencies, archive, export, and verify
# an uploaded/modified iOS workspace project on macOS with Xcode.
#
# Usage:
#   ./scripts/build-workspace.sh --project-dir DIR [--output-dir DIR]
#                                [--scheme NAME] [--configuration Release|Debug]
#                                [--unsigned|--signed] [--export-method ad-hoc|development|app-store-connect]
#                                [--build-number N]
set -euo pipefail

fail() { echo "ERROR (build-workspace): $*" >&2; exit 1; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$(uname -s)" == "Darwin" ]] || fail "macOS only (this machine is $(uname -s)). xcodebuild requires macOS."

PROJECT_DIR=""
OUTPUT_DIR="build/workspace_out"
SCHEME=""
CONFIGURATION="Release"
MODE="unsigned"
EXPORT_METHOD="ad-hoc"
BUILD_NUMBER="${BUILD_NUMBER:-${GITHUB_RUN_NUMBER:-1}}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project-dir)   PROJECT_DIR="$2"; shift 2 ;;
    --output-dir)    OUTPUT_DIR="$2"; shift 2 ;;
    --scheme)        SCHEME="$2"; shift 2 ;;
    --configuration) CONFIGURATION="$2"; shift 2 ;;
    --unsigned)      MODE="unsigned"; shift ;;
    --signed)        MODE="signed"; shift ;;
    --export-method) EXPORT_METHOD="$2"; shift 2 ;;
    --build-number)  BUILD_NUMBER="$2"; shift 2 ;;
    *) fail "Unknown argument: $1" ;;
  esac
done

[[ -n "${PROJECT_DIR}" && -d "${PROJECT_DIR}" ]] || fail "--project-dir must point to an existing directory"
command -v xcodebuild >/dev/null || fail "xcodebuild not found. Run scripts/select-xcode.sh first."

mkdir -p "${OUTPUT_DIR}"
ABS_OUTPUT="$(cd "${OUTPUT_DIR}" && pwd)"
LOG_FILE="${ABS_OUTPUT}/build.log"
: > "${LOG_FILE}"

log() {
  echo "$*" | tee -a "${LOG_FILE}"
}

ABS_PROJECT_DIR="$(cd "${PROJECT_DIR}" && pwd)"
log "=== Boone workspace build ==="
log "Project dir:   ${ABS_PROJECT_DIR}"
log "Mode:          ${MODE}"
log "Configuration: ${CONFIGURATION}"
log "Build number:  ${BUILD_NUMBER}"
xcodebuild -version 2>&1 | tee -a "${LOG_FILE}"

# 1. Identify workspace / project
WORKSPACE="$(find "${ABS_PROJECT_DIR}" -maxdepth 3 -name '*.xcworkspace' ! -path '*.xcodeproj/*' -print | sort | head -n 1 || true)"
PROJECT="$(find "${ABS_PROJECT_DIR}" -maxdepth 3 -name '*.xcodeproj' -print | sort | head -n 1 || true)"

# If Podfile is present and pod is available, resolve CocoaPods before selecting workspace
if [[ -f "${ABS_PROJECT_DIR}/Podfile" && -z "${WORKSPACE}" ]]; then
  if command -v pod >/dev/null 2>&1; then
    log "Resolving CocoaPods dependencies..."
    (cd "${ABS_PROJECT_DIR}" && pod install --repo-update) 2>&1 | tee -a "${LOG_FILE}"
    WORKSPACE="$(find "${ABS_PROJECT_DIR}" -maxdepth 3 -name '*.xcworkspace' ! -path '*.xcodeproj/*' -print | sort | head -n 1 || true)"
  else
    fail "Podfile found but CocoaPods (pod) is not installed on this runner."
  fi
fi

if [[ -n "${WORKSPACE}" ]]; then
  TARGET_ARGS=(-workspace "${WORKSPACE}")
  LIST_OUTPUT="$(xcodebuild -list -json -workspace "${WORKSPACE}" 2>>"${LOG_FILE}")"
  TARGET_KEY="workspace"
elif [[ -n "${PROJECT}" ]]; then
  TARGET_ARGS=(-project "${PROJECT}")
  LIST_OUTPUT="$(xcodebuild -list -json -project "${PROJECT}" 2>>"${LOG_FILE}")"
  TARGET_KEY="project"
else
  fail "No .xcworkspace or .xcodeproj found in ${ABS_PROJECT_DIR}."
fi

log "Target (${TARGET_KEY}): ${WORKSPACE:-${PROJECT}}"

# 2. Auto-detect scheme if omitted
if [[ -z "${SCHEME}" ]]; then
  SCHEME="$(python3 - "${LIST_OUTPUT}" "${TARGET_KEY}" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
key = sys.argv[2]
schemes = (data.get(key) or {}).get("schemes") or []
targets = (data.get(key) or {}).get("targets") or []
non_test = [s for s in schemes if not s.endswith("Tests") and not s.endswith("UITests")]
print((non_test or schemes or targets or [""])[0])
PY
)"
fi
[[ -n "${SCHEME}" ]] || fail "Could not determine an Xcode scheme to build."
log "Scheme:        ${SCHEME}"

# 3. Resolve Swift Package dependencies if any
log "Resolving package dependencies..."
xcodebuild -resolvePackageDependencies "${TARGET_ARGS[@]}" -scheme "${SCHEME}" 2>&1 | tee -a "${LOG_FILE}" || true

ARCHIVE_PATH="${ABS_OUTPUT}/${SCHEME}.xcarchive"
DERIVED_DATA="${ABS_OUTPUT}/DerivedData"

# 4. Archive
log "Starting xcodebuild archive..."
if [[ "${MODE}" == "signed" ]]; then
  : "${TEAM_ID:?TEAM_ID is required for signed build}"
  : "${BUNDLE_ID:?BUNDLE_ID is required for signed build}"
  : "${PROFILE_NAME:?PROFILE_NAME is required for signed build}"
  xcodebuild archive \
    "${TARGET_ARGS[@]}" \
    -scheme "${SCHEME}" \
    -configuration "${CONFIGURATION}" \
    -destination 'generic/platform=iOS' \
    -archivePath "${ARCHIVE_PATH}" \
    -derivedDataPath "${DERIVED_DATA}" \
    CODE_SIGN_STYLE=Manual \
    DEVELOPMENT_TEAM="${TEAM_ID}" \
    CODE_SIGN_IDENTITY="Apple Distribution" \
    PROVISIONING_PROFILE_SPECIFIER="${PROFILE_NAME}" \
    CURRENT_PROJECT_VERSION="${BUILD_NUMBER}" 2>&1 | tee -a "${LOG_FILE}"
else
  xcodebuild archive \
    "${TARGET_ARGS[@]}" \
    -scheme "${SCHEME}" \
    -configuration "${CONFIGURATION}" \
    -destination 'generic/platform=iOS' \
    -archivePath "${ARCHIVE_PATH}" \
    -derivedDataPath "${DERIVED_DATA}" \
    CODE_SIGNING_ALLOWED=NO \
    CODE_SIGNING_REQUIRED=NO \
    CODE_SIGN_IDENTITY="" \
    CURRENT_PROJECT_VERSION="${BUILD_NUMBER}" 2>&1 | tee -a "${LOG_FILE}"
fi

[[ -d "${ARCHIVE_PATH}" ]] || fail "Archive was not created at ${ARCHIVE_PATH}"
APP_PATH="$(find "${ARCHIVE_PATH}/Products/Applications" -maxdepth 1 -name '*.app' -print -quit)"
[[ -n "${APP_PATH}" && -d "${APP_PATH}" ]] || fail "No .app bundle found inside archive."

# 5. Export IPA
if [[ "${MODE}" == "signed" ]]; then
  EXPORT_PLIST="${ABS_OUTPUT}/ExportOptions.plist"
  sed -e "s|__EXPORT_METHOD__|${EXPORT_METHOD}|g" \
      -e "s|__TEAM_ID__|${TEAM_ID}|g" \
      -e "s|__BUNDLE_ID__|${BUNDLE_ID}|g" \
      -e "s|__PROFILE_NAME__|${PROFILE_NAME}|g" \
      "${ROOT}/config/ExportOptions-signed.plist" > "${EXPORT_PLIST}"
  EXPORT_DIR="${ABS_OUTPUT}/export"
  xcodebuild -exportArchive \
    -archivePath "${ARCHIVE_PATH}" \
    -exportPath "${EXPORT_DIR}" \
    -exportOptionsPlist "${EXPORT_PLIST}" 2>&1 | tee -a "${LOG_FILE}"
  IPA_PATH="$(find "${EXPORT_DIR}" -maxdepth 1 -name '*.ipa' -print -quit)"
  [[ -n "${IPA_PATH}" && -s "${IPA_PATH}" ]] || fail "Signed IPA was not produced."
  codesign --verify --deep --strict "${APP_PATH}" 2>&1 | tee -a "${LOG_FILE}"
else
  IPA_PATH="${ABS_OUTPUT}/${SCHEME}-unsigned.ipa"
  STAGE_DIR="${ABS_OUTPUT}/payload_stage"
  rm -rf "${STAGE_DIR}"
  mkdir -p "${STAGE_DIR}/Payload"
  cp -R "${APP_PATH}" "${STAGE_DIR}/Payload/"
  (cd "${STAGE_DIR}" && zip -qry "${IPA_PATH}" Payload)
  rm -rf "${STAGE_DIR}"
fi

[[ -s "${IPA_PATH}" ]] || fail "IPA was not created at ${IPA_PATH}"

# 6. Verify IPA with verify-ipa.py
log "Verifying IPA..."
python3 "${ROOT}/scripts/verify-ipa.py" "${IPA_PATH}" 2>&1 | tee -a "${LOG_FILE}"

# 7. Checksums and provenance JSON
XCODE_VER="$(xcodebuild -version | awk 'NR==1{print $2}')"
XCODE_BLD="$(xcodebuild -version | awk 'NR==2{print $3}')"
SDK_VER="$(xcrun --sdk iphoneos --show-sdk-version 2>/dev/null || echo unknown)"
MACOS_VER="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
IPA_SHA256="$(shasum -a 256 "${IPA_PATH}" | awk '{print $1}')"
IPA_BYTES="$(wc -c < "${IPA_PATH}" | tr -d ' ')"
printf '%s  %s\n' "${IPA_SHA256}" "$(basename "${IPA_PATH}")" > "${IPA_PATH}.sha256"

python3 - "${ABS_OUTPUT}/provenance.json" "${SCHEME}" "${MODE}" "${CONFIGURATION}" "${BUILD_NUMBER}" \
          "$(basename "${IPA_PATH}")" "${IPA_SHA256}" "${IPA_BYTES}" \
          "${XCODE_VER}" "${XCODE_BLD}" "${SDK_VER}" "${MACOS_VER}" "${APP_PATH}/Info.plist" <<'PY'
import json, plistlib, sys, datetime
out, scheme, mode, config, build_num, ipa_name, sha, size, xcode, xbuild, sdk, macos, plist_path = sys.argv[1:14]
bundle_id = ""
version = ""
try:
    with open(plist_path, "rb") as h:
        info = plistlib.load(h)
        bundle_id = info.get("CFBundleIdentifier", "")
        version = info.get("CFBundleShortVersionString", "")
except Exception:
    pass
doc = {
    "schema": "boone.workspace-provenance",
    "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    "scheme": scheme,
    "mode": mode,
    "signed": mode == "signed",
    "configuration": config,
    "build_number": build_num,
    "bundle_id": bundle_id,
    "version": version,
    "toolchain": {
        "xcode": xcode,
        "xcode_build": xbuild,
        "ios_sdk": sdk,
        "macos": macos,
    },
    "artifact": {
        "filename": ipa_name,
        "sha256": sha,
        "bytes": int(size),
        "verified": True,
    },
}
with open(out, "w", encoding="utf-8") as h:
    json.dump(doc, h, indent=2)
PY

log "IPA built and verified: ${IPA_PATH} (${IPA_BYTES} bytes, sha256=${IPA_SHA256})"
