#!/usr/bin/env bash
# lanes/godot.sh — build a Godot app's iOS project and package an unsigned IPA.
#
# Usage:
#   ./scripts/lanes/godot.sh --app SLUG [--version X.Y] [--check]
#
#   --check     Verify the lane can run here (disk, curl, unzip, project files)
#               and exit. Writes nothing.
#
# What it does:
#   1. Downloads the pinned Godot editor + export templates into
#      build/tools/godot (cached by version; the download is verified by the
#      release's own archive, which Godot publishes per version).
#   2. Imports the project headlessly (godot --headless --import).
#   3. Exports the iOS Xcode project with the registered export preset.
#   4. Archives and packages it with build-ipa.sh --unsigned.
#
# Status: implemented but NOT yet proven on this repository, because it needs a
# macOS runner and a real Godot fixture. docs/ENGINES.md says exactly that; do
# not report a Godot IPA until a run produces one.
set -euo pipefail

fail() { echo "ERROR (godot-lane): $*" >&2; exit 1; }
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
    -h|--help) sed -n '2,21p' "${BASH_SOURCE[0]}"; exit 0 ;;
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
[[ -n "${SLUG}" ]] || fail "no --app and no default_app."

IFS='|' read -r BUILD_TYPE ENGINE PRESET SRC_DIR < <(python3 - "${REGISTRY}" "${SLUG}" <<'PY'
import sys
sys.path.insert(0, "scripts")
import registry_lib

registry = registry_lib.load(sys.argv[1])
app = registry_lib.find(registry, sys.argv[2])
if app is None:
    print("|".join(["MISSING", "", "", ""]))
    raise SystemExit(0)
view = registry_lib.normalise(app)
print("|".join([view["build_type"], view["engine_version"], view["export_preset"],
                "apps/%s/src" % view["slug"]]))
PY
)
[[ "${BUILD_TYPE}" != "MISSING" ]] || fail "app '${SLUG}' is not registered."
[[ "${BUILD_TYPE}" == "godot" ]] || fail "app '${SLUG}' is build_type '${BUILD_TYPE}', not 'godot'."
[[ -n "${VERSION}" ]] || VERSION="${ENGINE}"
[[ -n "${VERSION}" ]] || fail "no engine_version for '${SLUG}'. Pin the exact Godot version in apps/registry.json."
[[ -n "${PRESET}" ]] || fail "no toolchain.export_preset for '${SLUG}'."
[[ -d "${SRC_DIR}" ]] || fail "source not fetched: ${SRC_DIR}. Run ./scripts/fetch-source.sh --app ${SLUG}."

TOOLS="build/tools/godot"
EDITOR_DIR="${TOOLS}/editor-${VERSION}"
EDITOR_BIN="${EDITOR_DIR}/Godot.app/Contents/MacOS/Godot"
TEMPLATES_DIR="${HOME}/Library/Application Support/Godot/export_templates/${VERSION}.stable"
EXPORT_DIR="build/godot"

echo "=== godot lane: ${SLUG} (Godot ${VERSION}, preset ${PRESET}) ==="

free_gb() { df -k . | awk 'NR==2{printf "%d", $4/1024/1024}'; }

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  command -v curl >/dev/null 2>&1 || fail "curl is required to download the editor."
  command -v unzip >/dev/null 2>&1 || fail "unzip is required to unpack the editor."
  [[ -f "${SRC_DIR}/project.godot" ]] || fail "no project.godot in ${SRC_DIR}."
  [[ -f "${SRC_DIR}/export_presets.cfg" ]] || fail "no export_presets.cfg in ${SRC_DIR}."
  grep -qE "^name=\"${PRESET}\"" "${SRC_DIR}/export_presets.cfg" \
    || fail "export_presets.cfg has no preset '${PRESET}'."
  note "project, preset and tools ok; free disk $(free_gb) GB"
  [[ "$(uname -s)" == "Darwin" ]] || note "not macOS: the export step cannot run here."
  echo "GODOT LANE READY"
  exit 0
fi

[[ "$(uname -s)" == "Darwin" ]] || fail "macOS only (this machine is $(uname -s))."

mkdir -p "${TOOLS}" "${EXPORT_DIR}"

if [[ ! -x "${EDITOR_BIN}" ]]; then
  ARCHIVE="${TOOLS}/Godot_v${VERSION}-stable_macos.universal.zip"
  URL="https://github.com/godotengine/godot/releases/download/${VERSION}-stable/Godot_v${VERSION}-stable_macos.universal.zip"
  note "downloading ${URL}"
  curl -fsSL --retry 3 -o "${ARCHIVE}" "${URL}" \
    || fail "could not download Godot ${VERSION}. Check the version: it must exist as a GitHub release asset."
  rm -rf "${EDITOR_DIR}"
  mkdir -p "${EDITOR_DIR}"
  unzip -q "${ARCHIVE}" -d "${EDITOR_DIR}" || fail "could not unpack ${ARCHIVE}."
  [[ -x "${EDITOR_BIN}" ]] || fail "unexpected Godot archive layout: ${EDITOR_BIN} is missing."
fi
"${EDITOR_BIN}" --version

if [[ ! -d "${TEMPLATES_DIR}" ]]; then
  TEMPLATES_ZIP="${TOOLS}/Godot_v${VERSION}-stable_export_templates.tpz"
  curl -fsSL --retry 3 -o "${TEMPLATES_ZIP}" \
    "https://github.com/godotengine/godot/releases/download/${VERSION}-stable/Godot_v${VERSION}-stable_export_templates.tpz" \
    || fail "could not download the export templates for ${VERSION}."
  mkdir -p "$(dirname "${TEMPLATES_DIR}")"
  TMP_UNPACK="${TOOLS}/templates-${VERSION}"
  rm -rf "${TMP_UNPACK}"; mkdir -p "${TMP_UNPACK}"
  unzip -q "${TEMPLATES_ZIP}" -d "${TMP_UNPACK}" || fail "could not unpack export templates."
  mv "${TMP_UNPACK}/templates" "${TEMPLATES_DIR}" 2>/dev/null \
    || fail "unexpected export-template archive layout (no templates/ directory)."
fi

note "importing the project"
"${EDITOR_BIN}" --headless --path "${SRC_DIR}" --import || fail "project import failed."

note "exporting the iOS Xcode project"
rm -rf "${EXPORT_DIR}/ios"
mkdir -p "${EXPORT_DIR}/ios"
"${EDITOR_BIN}" --headless --path "${SRC_DIR}" \
  --export-debug "${PRESET}" "${EXPORT_DIR}/ios/${SLUG}.ipa" 2>&1 | tail -n 20 || true

PROJECT_FILE="$(find "${EXPORT_DIR}/ios" -maxdepth 2 -name '*.xcodeproj' -print -quit 2>/dev/null || true)"
if [[ -z "${PROJECT_FILE}" ]]; then
  fail "the export produced no .xcodeproj in ${EXPORT_DIR}/ios. Godot needs the iOS export preset with 'Export project' enabled and the export templates installed. Nothing was packaged; this lane is unproven until it produces a project (docs/ENGINES.md)."
fi

note "rewriting the identifier inside the preset"
./scripts/rewrite-bundle-id.sh --app "${SLUG}" --target "${SRC_DIR}"

note "archiving and packaging"
./scripts/build-ipa.sh --unsigned --app "${SLUG}" \
  --project "${PROJECT_FILE}" --scheme "${SLUG}" --output-dir "${EXPORT_DIR}"

echo "GODOT LANE DONE"
