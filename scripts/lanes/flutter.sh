#!/usr/bin/env bash
# lanes/flutter.sh — build a Flutter app for iOS without code signing.
#
# Usage:
#   ./scripts/lanes/flutter.sh --app SLUG [--version X.Y.Z] [--check]
#
#   --check   Verify the lane can run here and print the pinned SDK version.
#
# Steps:
#   1. Install the pinned Flutter SDK (toolchain.engine_version) into
#      build/tools/flutter, cached by version.
#   2. flutter pub get
#   3. flutter build ios --release --no-codesign  (produces Runner.app)
#   4. build-ipa.sh --workspace ios/Runner.xcworkspace --skip-archive
#
# Status: implemented, not yet proven on this repository (needs a macOS runner
# and a Flutter fixture). docs/ENGINES.md says so.
set -euo pipefail

fail() { echo "ERROR (flutter-lane): $*" >&2; exit 1; }
note() { echo "  $*"; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT}"

SLUG=""
REGISTRY="${REGISTRY:-apps/registry.json}"
VERSION=""
CHECK_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)     [[ $# -ge 2 ]] || fail "--app needs a value"; SLUG="$2"; shift 2 ;;
    --version) [[ $# -ge 2 ]] || fail "--version needs a value"; VERSION="$2"; shift 2 ;;
    --registry) [[ $# -ge 2 ]] || fail "--registry needs a value"; REGISTRY="$2"; shift 2 ;;
    --check)   CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,17p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)         fail "unknown argument: $1 (run --help)" ;;
  esac
done

command -v python3 >/dev/null 2>&1 || fail "python3 is required."

if [[ -z "${SLUG}" ]]; then
  SLUG="$(python3 - "${REGISTRY}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    print(json.load(handle).get("default_app", ""))
PY
)"
fi

IFS='|' read -r BUILD_TYPE ENGINE < <(python3 - "${REGISTRY}" "${SLUG}" <<'PY'
import sys
sys.path.insert(0, "scripts")
import registry_lib

registry = registry_lib.load(sys.argv[1])
app = registry_lib.find(registry, sys.argv[2])
if app is None:
    print("MISSING|")
    raise SystemExit(0)
view = registry_lib.normalise(app)
print("|".join([view["build_type"], view["engine_version"]]))
PY
)
[[ "${BUILD_TYPE}" != "MISSING" ]] || fail "app '${SLUG}' is not registered."
[[ "${BUILD_TYPE}" == "flutter" ]] || fail "app '${SLUG}' is build_type '${BUILD_TYPE}', not 'flutter'."
[[ -n "${VERSION}" ]] || VERSION="${ENGINE}"
[[ -n "${VERSION}" ]] || fail "no engine_version for '${SLUG}'. Pin the Flutter SDK version (e.g. 3.35.1)."

SRC_DIR="apps/${SLUG}/src"
[[ -d "${SRC_DIR}" ]] || fail "source not fetched: ${SRC_DIR}. Run ./scripts/fetch-source.sh --app ${SLUG}."

FLUTTER_ROOT="build/tools/flutter-${VERSION}"
FLUTTER="${FLUTTER_ROOT}/flutter/bin/flutter"

echo "=== flutter lane: ${SLUG} (Flutter ${VERSION}) ==="

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  command -v curl >/dev/null 2>&1 || fail "curl is required to download the SDK."
  [[ -f "${SRC_DIR}/pubspec.yaml" ]] || fail "no pubspec.yaml in ${SRC_DIR}."
  [[ -d "${SRC_DIR}/ios/Runner.xcworkspace" ]] || fail "no ios/Runner.xcworkspace in ${SRC_DIR}."
  note "pubspec and ios workspace ok"
  [[ "$(uname -s)" == "Darwin" ]] || note "not macOS: the build step cannot run here."
  echo "FLUTTER LANE READY"
  exit 0
fi

[[ "$(uname -s)" == "Darwin" ]] || fail "macOS only (this machine is $(uname -s))."

if [[ ! -x "${FLUTTER}" ]]; then
  mkdir -p build/tools
  ARCHIVE="build/tools/flutter-${VERSION}.zip"
  URL="https://storage.googleapis.com/flutter_infra_release/releases/stable/macos/flutter_macos_${VERSION}-stable.zip"
  note "downloading ${URL}"
  curl -fsSL --retry 3 -o "${ARCHIVE}" "${URL}" \
    || fail "could not download Flutter ${VERSION}. Check the version exists on the stable channel."
  rm -rf "${FLUTTER_ROOT}"
  mkdir -p "${FLUTTER_ROOT}"
  unzip -q "${ARCHIVE}" -d "${FLUTTER_ROOT}" || fail "could not unpack ${ARCHIVE}."
  # The SDK directory inside the zip is always named flutter.
  [[ -x "${FLUTTER_ROOT}/flutter/bin/flutter" ]] || fail "unexpected SDK layout: ${FLUTTER} missing."
fi

"${FLUTTER}" --version
cd "${SRC_DIR}"
"${FLUTTER}" pub get || fail "flutter pub get failed."
"${FLUTTER}" build ios --release --no-codesign || fail "flutter build ios failed."
APP_PATH="build/ios/iphoneos/Runner.app"
[[ -d "${APP_PATH}" ]] || fail "Flutter reported success but ${APP_PATH} does not exist."
cd "${ROOT}"

note "packaging ${SRC_DIR}/${APP_PATH}"
./scripts/build-ipa.sh --unsigned --app "${SLUG}" \
  --workspace "${SRC_DIR}/ios/Runner.xcworkspace" \
  --skip-archive --app-path "${SRC_DIR}/${APP_PATH}" \
  --output-dir build

echo "FLUTTER LANE DONE"
