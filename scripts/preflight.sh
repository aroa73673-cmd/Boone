#!/usr/bin/env bash
# preflight.sh — is this machine and this app ready to build?
#
# Usage:
#   ./scripts/preflight.sh [--app SLUG] [--registry PATH] [--strict]
#
#   --app SLUG      App slug from the registry (default: default_app)
#   --registry PATH Registry file (default: apps/registry.json)
#   --strict        Treat warnings as failures
#   --skip-tests    Skip the repository test suite (used by the tests themselves)
#
# Runs in seconds on any machine (Linux, macOS, WSL). It prints one
# PASS / WARN / FAIL line per check with the fix, and exits non-zero when a
# FAIL happened (or, with --strict, a WARN).
#
# What it proves: the registry is coherent, the app can be resolved, the tools
# this platform needs are present, the requested runner/Xcode/signing state is
# sane, and there is enough disk. What it cannot prove: that the app compiles.
# That is a build's job, not a preflight's.
set -euo pipefail

PASS=0
WARN=0
FAIL_COUNT=0

pass() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
warn() { WARN=$((WARN + 1)); printf 'WARN  %s\n' "$1"; [ -n "${2:-}" ] && printf '      -> %s\n' "$2"; return 0; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf 'FAIL  %s\n' "$1"; [ -n "${2:-}" ] && printf '      -> %s\n' "$2"; return 0; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

SLUG=""
REGISTRY="apps/registry.json"
STRICT=0
SKIP_TESTS=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)      [[ $# -ge 2 ]] || { echo "ERROR (preflight): --app needs a value" >&2; exit 2; }; SLUG="$2"; shift 2 ;;
    --registry) [[ $# -ge 2 ]] || { echo "ERROR (preflight): --registry needs a value" >&2; exit 2; }; REGISTRY="$2"; shift 2 ;;
    --strict)   STRICT=1; shift ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    -h|--help)  sed -n '2,20p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)          echo "ERROR (preflight): unknown argument: $1 (run --help)" >&2; exit 2 ;;
  esac
done

echo "Boone preflight"
echo "root:     ${ROOT}"
echo "registry: ${REGISTRY}"
echo "host:     $(uname -s) $(uname -m)"
echo

# --- 1. Required tools -------------------------------------------------------
command -v python3 >/dev/null 2>&1 && pass "python3 present ($(python3 -V 2>&1))" \
  || fail "python3 is required" "install Python 3 (every GitHub runner has it; macOS: xcode-select --install)"

if ! command -v git >/dev/null 2>&1; then
  fail "git is required" "install git"
else
  pass "git present ($(git --version | awk '{print $3}'))"
fi

for tool in curl unzip zip; do
  if command -v "${tool}" >/dev/null 2>&1; then
    pass "${tool} present"
  else
    warn "${tool} not found" "only needed by some build types (fetch, packaging)"
  fi
done

if command -v shasum >/dev/null 2>&1 || command -v sha256sum >/dev/null 2>&1; then
  pass "SHA-256 tool present"
else
  fail "no SHA-256 tool (shasum or sha256sum)" "provenance requires one"
fi

if command -v git-lfs >/dev/null 2>&1; then
  pass "git-lfs present"
else
  warn "git-lfs not found" "only required for apps whose assets are stored in LFS"
fi

# --- 2. Registry -------------------------------------------------------------
if [[ ! -f "${REGISTRY}" ]]; then
  fail "registry ${REGISTRY} not found" "run this from the repository root"
  echo; echo "PREFLIGHT FAILED (1 failure)"; exit 1
fi

if python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "${REGISTRY}" 2>/dev/null; then
  pass "registry is valid JSON"
else
  fail "registry is not valid JSON" "run: python3 -c 'import json;json.load(open(\"${REGISTRY}\"))'"
  echo; echo "PREFLIGHT FAILED (1 failure)"; exit 1
fi

if python3 scripts/validate-registry.py "${REGISTRY}" >/tmp/preflight-registry.log 2>&1; then
  pass "registry schema is valid"
else
  fail "registry schema is invalid" "$(tail -n 3 /tmp/preflight-registry.log | tr '\n' ' ')"
fi

# --- 3. App resolution -------------------------------------------------------
if [[ -z "${SLUG}" ]]; then
  SLUG="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("default_app") or "")' "${REGISTRY}")"
  if [[ -z "${SLUG}" ]]; then
    fail "registry has no usable default_app" "set default_app in ${REGISTRY} or pass --app SLUG"
    echo
    echo "PREFLIGHT FAILED (${FAIL_COUNT} failure(s))"
    exit 1
  fi
  echo "app:      ${SLUG} (default_app)"
  echo
fi
APP_OUT="$(mktemp)"
APP_ERR="$(mktemp)"
cleanup() { rm -f "${APP_OUT}" "${APP_ERR}" /tmp/preflight-registry.log 2>/dev/null || true; }
trap cleanup EXIT

if ! python3 scripts/resolve-app.py "${SLUG:-}" --registry "${REGISTRY}" --output-file "${APP_OUT}" >"${APP_ERR}" 2>&1; then
  fail "app could not be resolved" "$(grep -m1 '::error::' "${APP_ERR}" | sed 's/.*::error:://' || tail -n 1 "${APP_ERR}")"
  echo
  echo "PREFLIGHT FAILED (${FAIL_COUNT} failure(s))"
  exit 1
fi

get() { sed -n "s/^$1=//p" "${APP_OUT}" | head -n 1; }

APP_SLUG="$(get app_slug)"
BUILD_TYPE="$(get build_type)"
RUNNER="$(get runner)"
XCODE_MAJOR="$(get xcode_major)"
SIGNING_MODE="$(get signing_mode)"
SECRET_SET="$(get secret_set)"
SOURCE_MODE="$(get source_mode)"
PROJECT_PATH="$(get project)"
WORKSPACE_PATH="$(get workspace)"
IPA_NAME="$(get ipa_name)"

pass "app '${APP_SLUG}' resolved (build_type ${BUILD_TYPE}, runner ${RUNNER})"
pass "output artifact: ${IPA_NAME}"

# --- 4. Build-type support ---------------------------------------------------
case "${BUILD_TYPE}" in
  xcode|spm|cocoapods|flutter)
    pass "build type '${BUILD_TYPE}' is supported" ;;
  godot)
    warn "build type 'godot' is supported but has not been run in this repository yet" \
         "the lane downloads the editor and export templates; first run is the proof" ;;
  unity)
    warn "build type 'unity' is experimental" \
         "it needs UNITY_LICENSE/UNITY_EMAIL/UNITY_PASSWORD and >=25 GB free disk; do not ship on it until a real build is green" ;;
  unreal)
    fail "build type 'unreal' is not supported" \
         "Unreal source needs an Epic-linked GitHub account and EULA acceptance, and does not fit a 14 GB runner" ;;
  *)
    fail "unknown build type '${BUILD_TYPE}'" "fix build_type in the registry" ;;
esac

# --- 5. Source and project files --------------------------------------------
case "${SOURCE_MODE}" in
  local)
    TARGET="${PROJECT_PATH:-${WORKSPACE_PATH}}"
    if [[ -n "${TARGET}" && -e "${TARGET}" ]]; then
      pass "local project exists: ${TARGET}"
    elif [[ -n "${TARGET}" ]]; then
      fail "local project missing: ${TARGET}" "fix toolchain.project/workspace in the registry"
    else
      warn "no project or workspace configured" "set toolchain.project or toolchain.workspace"
    fi
    ;;
  remote)
    if [[ -d "apps/${APP_SLUG}/src" ]] && [[ -n "$(find "apps/${APP_SLUG}/src" -mindepth 1 -not -name '.gitkeep' -print -quit 2>/dev/null)" ]]; then
      pass "fetched source present for '${APP_SLUG}'"
    else
      warn "source not fetched yet" "run: ./scripts/fetch-source.sh --app ${APP_SLUG} (the build job does this itself)"
    fi
    ;;
  *)
    fail "unknown source mode '${SOURCE_MODE}'" "use 'local' or 'remote'" ;;
esac

# --- 6. Platform toolchain ---------------------------------------------------
if [[ "$(uname -s)" == "Darwin" ]]; then
  if command -v xcodebuild >/dev/null 2>&1; then
    pass "xcodebuild present ($(xcodebuild -version 2>/dev/null | awk 'NR==1{print $2}' || echo unknown))"
  else
    fail "xcodebuild not found" "run: ./scripts/select-xcode.sh ${XCODE_MAJOR}"
  fi

  if compgen -G "/Applications/Xcode_${XCODE_MAJOR}.*.app" >/dev/null; then
    pass "Xcode ${XCODE_MAJOR}.x is installed"
  else
    fail "no Xcode ${XCODE_MAJOR}.x in /Applications" \
         "this runner image does not carry the required major version; check actions/runner-images"
  fi

  FREE_KB="$(df -k . | awk 'NR==2{print $4}')"
  FREE_GB=$((FREE_KB / 1024 / 1024))
  if [[ "${FREE_GB}" -ge 20 ]]; then
    pass "free disk ${FREE_GB} GB"
  else
    warn "only ${FREE_GB} GB free" "engine lanes need ~25 GB; Xcode builds usually need 10-15 GB"
  fi
else
  warn "not macOS: simulator build, archive and IPA export cannot run here" \
       "those checks belong to the macOS runner; static checks above are still valid"
fi

# --- 7. Signing readiness ----------------------------------------------------
required_secret_names() {
  local prefix=""
  if [[ -n "${SECRET_SET}" && "${SECRET_SET}" != "default" ]]; then
    prefix="$(printf '%s' "${SECRET_SET}" | tr '[:lower:]' '[:upper:]')_"
  fi
  printf '%s\n' \
    "${prefix}IOS_P12_BASE64" "${prefix}IOS_P12_PASSWORD" \
    "${prefix}IOS_MOBILEPROVISION_BASE64" "${prefix}IOS_TEAM_ID"
}

if [[ "${SIGNING_MODE}" == "signed" ]]; then
  missing=""
  while IFS= read -r name; do
    fallback=""
    case "${name}" in
      *IOS_P12_BASE64)             fallback="CERT_P12_BASE64" ;;
      *IOS_P12_PASSWORD)           fallback="CERT_PASSWORD" ;;
      *IOS_MOBILEPROVISION_BASE64) fallback="PROVISIONING_PROFILE_BASE64" ;;
      *IOS_TEAM_ID)                fallback="TEAM_ID" ;;
    esac
    if [[ -z "${!name:-}" && -z "${!fallback:-}" ]]; then
      missing="${missing} ${name}"
    fi
  done < <(required_secret_names)

  if [[ -z "${missing}" ]]; then
    pass "signing material present (names only: no value is read by this script)"
  else
    fail "signing.mode is 'signed' but secrets are missing:${missing}" \
         "add them in Settings > Secrets and variables > Actions (docs/SIGNING.md), or set signing.mode to 'unsigned'"
  fi
else
  pass "unsigned build: no signing secrets needed"
fi

# --- 8. Tests ---------------------------------------------------------------
if [[ "${SKIP_TESTS}" -eq 1 ]]; then
  printf 'SKIP  repository test suite (--skip-tests)\n'
elif [[ -x scripts/run-tests.sh ]]; then
  if ./scripts/run-tests.sh >/tmp/preflight-tests.log 2>&1; then
    pass "repository test suite passed"
  else
    fail "repository test suite failed" "run: ./scripts/run-tests.sh"
  fi
  rm -f /tmp/preflight-tests.log
else
  warn "scripts/run-tests.sh is missing" "the test suite is not being run"
fi

# --- Summary ----------------------------------------------------------------
echo
echo "PASS ${PASS}   WARN ${WARN}   FAIL ${FAIL_COUNT}"

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### Preflight — ${APP_SLUG:-unresolved}"
    echo
    echo "| Result | Count |"
    echo "| --- | --- |"
    echo "| PASS | ${PASS} |"
    echo "| WARN | ${WARN} |"
    echo "| FAIL | ${FAIL_COUNT} |"
  } >> "${GITHUB_STEP_SUMMARY}"
fi

if [[ "${FAIL_COUNT}" -gt 0 ]]; then
  echo "PREFLIGHT FAILED (${FAIL_COUNT} failure(s))"
  exit 1
fi

if [[ "${WARN}" -gt 0 && "${STRICT}" -eq 1 ]]; then
  echo "PREFLIGHT FAILED (--strict: ${WARN} warning(s))"
  exit 1
fi

echo "PREFLIGHT OK — ready to build (warnings above are not blockers)"
exit 0
