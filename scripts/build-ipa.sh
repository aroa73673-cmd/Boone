#!/usr/bin/env bash
# build-ipa.sh — Archive an Xcode project and export an IPA.
#
# Two modes:
#   unsigned (default)  Archive with CODE_SIGNING_ALLOWED=NO, then zip
#                       the .app from the archive into Payload/ to make
#                       an unsigned IPA. -exportArchive is NOT used here:
#                       it is designed to (re-)sign, and an unsigned
#                       export through it is fragile. The unsigned IPA
#                       does not install until the user re-signs it.
#   signed              Archive, then xcodebuild -exportArchive with a
#                       generated ExportOptions.plist (manual signing).
#                       Requires setup-signing.sh to have run first, and
#                       TEAM_ID / BUNDLE_ID / PROFILE_NAME /
#                       EXPORT_METHOD in the environment.
#
# Usage:
#   ./scripts/build-ipa.sh [--signed|--unsigned] [--app SLUG] [--scheme NAME]
#                          [--project PATH] [--workspace PATH]
#                          [--configuration Release|Debug]
#                          [--export-method ad-hoc|development|app-store-connect]
#                          [--build-number N] [--output-dir DIR]
#                          [--skip-archive --app-path PATH]
#
#   --workspace PATH   build a .xcworkspace (CocoaPods / Flutter) instead of a project
#   --skip-archive     package an .app that a lane already built (Flutter, Godot);
#                      cannot be combined with --signed (nothing to re-export)
#
#   --app SLUG reads the app's project, scheme and build settings from
#   apps/registry.json, so the registry stays the only source of truth.
#
# Environment (overrides, all optional unless signed):
#   SCHEME, PROJECT, CONFIGURATION, EXPORT_METHOD, BUILD_NUMBER,
#   OUTPUT_DIR, TEAM_ID, BUNDLE_ID, PROFILE_NAME, KEYCHAIN_PATH
#
# This script only runs on macOS (xcodebuild exists only there).
# It exits non-zero on any failure and never masks a failed step
# as success.
set -euo pipefail

fail() { echo "ERROR (build-ipa): $*" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || fail "macOS only (this machine is $(uname -s)). xcodebuild does not exist on Linux/Windows."

MODE="unsigned"
APP_SLUG=""
SCHEME="${SCHEME:-BooneApp}"
PROJECT="${PROJECT:-BooneApp.xcodeproj}"
CONFIGURATION="${CONFIGURATION:-Release}"
EXPORT_METHOD="${EXPORT_METHOD:-ad-hoc}"
BUILD_NUMBER="${BUILD_NUMBER:-${GITHUB_RUN_NUMBER:-1}}"
OUTPUT_DIR="${OUTPUT_DIR:-build}"
WORKSPACE="${WORKSPACE:-}"
SKIP_ARCHIVE=0
APP_PATH_ARG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --signed) MODE="signed"; shift ;;
    --unsigned) MODE="unsigned"; shift ;;
    --app) APP_SLUG="$2"; shift 2 ;;
    --scheme) SCHEME="$2"; shift 2 ;;
    --project) PROJECT="$2"; shift 2 ;;
    --workspace) WORKSPACE="$2"; shift 2 ;;
    --skip-archive) SKIP_ARCHIVE=1; shift ;;
    --app-path) APP_PATH_ARG="$2"; shift 2 ;;
    --configuration) CONFIGURATION="$2"; shift 2 ;;
    --export-method) EXPORT_METHOD="$2"; shift 2 ;;
    --build-number) BUILD_NUMBER="$2"; shift 2 ;;
    --output-dir) OUTPUT_DIR="$2"; shift 2 ;;
    *) fail "Unknown argument: $1 (see the header of this script for usage.)" ;;
  esac
done

# Build settings from the registry, applied to every xcodebuild invocation.
# An empty array must not be expanded bare under bash 3.2 + `set -u`, hence
# the ${arr[@]+...} guard.
BUILD_SETTING_ARGS=()
if [[ -n "${APP_SLUG}" ]]; then
  [[ -f apps/registry.json ]] || fail "apps/registry.json not found; cannot resolve --app ${APP_SLUG}."
  SETTINGS_FILE="$(mktemp)"
  python3 - "${APP_SLUG}" > "${SETTINGS_FILE}" <<'PY' || { rm -f "${SETTINGS_FILE}"; fail "app '${APP_SLUG}' not found in apps/registry.json"; }
import json, sys
slug = sys.argv[1]
with open("apps/registry.json", encoding="utf-8") as f:
    registry = json.load(f)
app = next((a for a in registry["apps"] if a.get("slug") == slug), None)
if app is None:
    sys.exit(1)
for key, value in (app.get("build_settings") or {}).items():
    print(f"{key}={value}")
PY
  while IFS= read -r setting; do
    [[ -n "${setting}" ]] && BUILD_SETTING_ARGS+=("${setting}")
  done < "${SETTINGS_FILE}"
  rm -f "${SETTINGS_FILE}"
  if [[ "${#BUILD_SETTING_ARGS[@]}" -gt 0 ]]; then
    echo "Build settings (from registry): ${BUILD_SETTING_ARGS[*]}"
  fi
fi

if [[ -n "${WORKSPACE}" ]]; then
  [[ -e "${WORKSPACE}" ]] || fail "Workspace not found: ${WORKSPACE}"
  TARGET_ARGS=(-workspace "${WORKSPACE}")
else
  [[ -e "${PROJECT}" ]] || fail "Project not found: ${PROJECT}"
  TARGET_ARGS=(-project "${PROJECT}")
fi
if [[ "${SKIP_ARCHIVE}" -eq 1 && "${MODE}" == "signed" ]]; then
  fail "--skip-archive cannot be combined with --signed: a prebuilt .app has no archive to re-export."
fi
command -v xcodebuild >/dev/null || fail "xcodebuild not found. Run scripts/select-xcode.sh first."

echo "=== Boone build ==="
echo "Mode:          ${MODE}"
echo "Scheme:        ${SCHEME}"
echo "Target:        ${WORKSPACE:-${PROJECT}}"
echo "Configuration: ${CONFIGURATION}"
echo "Build number:  ${BUILD_NUMBER}"
echo "Export method: ${EXPORT_METHOD}"
xcodebuild -version
echo "==================="

mkdir -p "${OUTPUT_DIR}"
ARCHIVE_PATH="${OUTPUT_DIR}/${SCHEME}.xcarchive"
DERIVED_DATA_PATH="${OUTPUT_DIR}/DerivedData"

# --- 1. Archive -------------------------------------------------------------
# Unsigned archive: CODE_SIGNING_ALLOWED=NO (and REQUIRED=NO, empty
# identity) so Xcode never tries to create or use a certificate here.
# Signed archive: manual signing, identity/profile supplied by
# setup-signing.sh via the environment.
# --skip-archive: a lane (Flutter, Godot) already produced the .app, so only
# the Payload packaging below runs.
if [[ "${SKIP_ARCHIVE}" -eq 1 ]]; then
  APP_PATH="${APP_PATH_ARG}"
  [[ -n "${APP_PATH}" && -d "${APP_PATH}" ]] \
    || fail "--skip-archive needs --app-path pointing at the built .app (got '${APP_PATH}')."
  echo "Skipping archive; packaging ${APP_PATH}"
elif [[ "${MODE}" == "signed" ]]; then
  : "${TEAM_ID:?TEAM_ID is required for a signed build. Set it as a GitHub Secret.}"
  : "${BUNDLE_ID:?BUNDLE_ID is required for a signed build. Set it as a GitHub Secret.}"
  : "${PROFILE_NAME:?PROFILE_NAME is required for a signed build. It is set by scripts/setup-signing.sh.}"
  xcodebuild archive \
    "${TARGET_ARGS[@]}" \
    -scheme "${SCHEME}" \
    -configuration "${CONFIGURATION}" \
    -destination 'generic/platform=iOS' \
    -archivePath "${ARCHIVE_PATH}" \
    -derivedDataPath "${DERIVED_DATA_PATH}" \
    CODE_SIGN_STYLE=Manual \
    DEVELOPMENT_TEAM="${TEAM_ID}" \
    CODE_SIGN_IDENTITY="Apple Distribution" \
    PROVISIONING_PROFILE_SPECIFIER="${PROFILE_NAME}" \
    "${BUILD_SETTING_ARGS[@]+${BUILD_SETTING_ARGS[@]}}" \
    CURRENT_PROJECT_VERSION="${BUILD_NUMBER}"
else
  xcodebuild archive \
    "${TARGET_ARGS[@]}" \
    -scheme "${SCHEME}" \
    -configuration "${CONFIGURATION}" \
    -destination 'generic/platform=iOS' \
    -archivePath "${ARCHIVE_PATH}" \
    -derivedDataPath "${DERIVED_DATA_PATH}" \
    CODE_SIGNING_ALLOWED=NO \
    CODE_SIGNING_REQUIRED=NO \
    CODE_SIGN_IDENTITY="" \
    "${BUILD_SETTING_ARGS[@]+${BUILD_SETTING_ARGS[@]}}" \
    CURRENT_PROJECT_VERSION="${BUILD_NUMBER}"
fi

if [[ "${SKIP_ARCHIVE}" -eq 0 ]]; then
  [[ -d "${ARCHIVE_PATH}" ]] || fail "Archive was not created at ${ARCHIVE_PATH}."
  APP_PATH="$(find "${ARCHIVE_PATH}/Products/Applications" -maxdepth 1 -name '*.app' -print -quit)"
  [[ -n "${APP_PATH}" ]] || fail "No .app found inside the archive."
fi

# --- 2. Export --------------------------------------------------------------
if [[ "${MODE}" == "signed" ]]; then
  EXPORT_PLIST="${OUTPUT_DIR}/ExportOptions.plist"
  # Generate the real plist from the template — never commit a filled one.
  sed -e "s|__EXPORT_METHOD__|${EXPORT_METHOD}|g" \
      -e "s|__TEAM_ID__|${TEAM_ID}|g" \
      -e "s|__BUNDLE_ID__|${BUNDLE_ID}|g" \
      -e "s|__PROFILE_NAME__|${PROFILE_NAME}|g" \
      config/ExportOptions-signed.plist > "${EXPORT_PLIST}"
  grep -q "__" "${EXPORT_PLIST}" && fail "ExportOptions.plist still contains an unreplaced placeholder. Check TEAM_ID / BUNDLE_ID / PROFILE_NAME."

  EXPORT_DIR="${OUTPUT_DIR}/export"
  xcodebuild -exportArchive \
    -archivePath "${ARCHIVE_PATH}" \
    -exportPath "${EXPORT_DIR}" \
    -exportOptionsPlist "${EXPORT_PLIST}"

  IPA_PATH="$(find "${EXPORT_DIR}" -maxdepth 1 -name '*.ipa' -print -quit)"
  [[ -n "${IPA_PATH}" ]] || fail "Signed IPA was not produced in ${EXPORT_DIR}."
  echo "Signed IPA: ${IPA_PATH}"
else
  # Unsigned IPA: zip the .app into Payload/. This is the reliable
  # method for an unsigned IPA; -exportArchive would try to sign.
  STAGE_DIR="$(mktemp -d)"
  trap 'rm -rf "${STAGE_DIR}"' EXIT
  mkdir -p "${STAGE_DIR}/Payload"
  cp -R "${APP_PATH}" "${STAGE_DIR}/Payload/"
  IPA_PATH="${OUTPUT_DIR}/${SCHEME}-unsigned.ipa"
  (cd "${STAGE_DIR}" && zip -qr "${OLDPWD}/${IPA_PATH}" Payload)
  # A file called .ipa is not an IPA until it is proven to be one: verify the
  # ZIP is readable and contains Payload/<App>.app before reporting success.
  python3 - "${IPA_PATH}" <<'PY' || fail "Unsigned IPA is not a valid ZIP archive: ${IPA_PATH}"
import sys, zipfile
path = sys.argv[1]
try:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
except zipfile.BadZipFile as error:
    raise SystemExit(f"bad zip: {error}")
if not any(name.startswith("Payload/") and ".app/" in name for name in names):
    raise SystemExit("archive has no Payload/<App>.app structure")
print(f"Verified ZIP: {len(names)} entries, Payload/<App>.app present")
PY
  echo "Unsigned IPA: ${IPA_PATH}"
  echo "NOTE: this IPA is unsigned. It will not install until you re-sign it with your own certificate and provisioning profile."
fi

[[ -s "${IPA_PATH}" ]] || fail "IPA is missing or empty: ${IPA_PATH}"
ls -lh "${IPA_PATH}"
echo "IPA_PATH=${IPA_PATH}"
IPA_SHA="$(if command -v shasum >/dev/null 2>&1; then shasum -a 256 "${IPA_PATH}" | awk '{print $1}'; else sha256sum "${IPA_PATH}" | awk '{print $1}'; fi)"
echo "IPA_SHA256=${IPA_SHA}"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "ipa_path=${IPA_PATH}" >> "${GITHUB_OUTPUT}"
  echo "ipa_sha256=${IPA_SHA}" >> "${GITHUB_OUTPUT}"
fi
echo "BUILD SUCCEEDED (${MODE})."
