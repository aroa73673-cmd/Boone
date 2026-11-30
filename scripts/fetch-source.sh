#!/usr/bin/env bash
# fetch-source.sh — Fetch an app's pinned upstream source, legally and reproducibly.
#
# Usage:
#   ./scripts/fetch-source.sh [--app SLUG] [--ref REF] [--allow-licence SPDX]
#                             [--accept-licence-change] [--registry PATH] [--force]
#
#   --app SLUG               App slug from apps/registry.json (default: default_app)
#   --ref REF                Override source_ref (branch, tag or 40-char commit)
#   --allow-licence SPDX     Explicitly accept a licence that is not on the default
#                            allow-list (e.g. LGPL-2.1). Needs a human decision.
#   --accept-licence-change  Accept changed licence *text* for an already-reviewed
#                            licence (records the new SHA-256 in SOURCE.md).
#   --registry PATH          Registry file (default: apps/registry.json)
#   --force                  Re-clone even if apps/<slug>/src already exists.
#
# What it does, in order, failing at the first problem:
#   1. Reads the app's configuration from apps/registry.json (v2 or v3).
#   2. Refuses anything that is not a public, credential-free https source.
#   3. Initialises submodules and pulls LFS objects when the app declares them.
#   4. Detects the upstream licence, records its SHA-256, and refuses missing,
#      unknown, unverified, or App-Store-incompatible licences.
#   5. Refuses an unreviewed licence *change* against the recorded text.
#   6. Clones exactly the pinned ref into apps/<slug>/src (atomically).
#   7. Records the resolved commit, and fails if a 40-char pin moved.
#   8. Verifies the source matches the registry's build_type (§4.4 rules).
#   9. Writes apps/<slug>/SOURCE.md and reports submodules and LFS objects.
#
# Local apps (source_mode "local", e.g. Boone itself) are not cloned: their
# source already lives in this repository. The script verifies their project
# exists and records the repository commit instead.
set -euo pipefail

fail() { echo "ERROR (fetch-source): $*" >&2; exit 1; }
note() { echo "  $*"; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

REGISTRY="apps/registry.json"
SLUG=""
REF_OVERRIDE=""
ALLOW_LICENCE=""
ACCEPT_LICENCE_CHANGE=0
FORCE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)             [[ $# -ge 2 ]] || fail "--app needs a value"; SLUG="$2"; shift 2 ;;
    --ref)             [[ $# -ge 2 ]] || fail "--ref needs a value"; REF_OVERRIDE="$2"; shift 2 ;;
    --allow-licence)   [[ $# -ge 2 ]] || fail "--allow-licence needs a value"; ALLOW_LICENCE="$2"; shift 2 ;;
    --accept-licence-change) ACCEPT_LICENCE_CHANGE=1; shift ;;
    --registry)        [[ $# -ge 2 ]] || fail "--registry needs a value"; REGISTRY="$2"; shift 2 ;;
    --force)           FORCE=1; shift ;;
    -h|--help)         sed -n '2,31p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)                 fail "unknown argument: $1 (run --help)" ;;
  esac
done

[[ -f "${REGISTRY}" ]] || fail "${REGISTRY} not found (run from the repository)."
command -v git >/dev/null 2>&1 || fail "git is required."
command -v python3 >/dev/null 2>&1 || fail "python3 is required."

if [[ -z "${SLUG}" ]]; then
  SLUG="$(python3 - "${REGISTRY}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    print(json.load(f).get("default_app", ""))
PY
)"
fi
[[ -n "${SLUG}" ]] || fail "no --app given and the registry has no default_app."

# A slug is used to build filesystem paths: keep it boring.
[[ "${SLUG}" =~ ^[a-z][a-z0-9-]{0,40}$ ]] || fail "invalid app slug '${SLUG}'."

# The registry has two shapes (v2 flat, v3 nested); registry_lib is the single
# reader of both, so this script cannot drift from the schema.
# "|" is not whitespace, so empty fields survive: with IFS=$'\\t' bash
# collapses runs of tabs and every field after the first empty one shifts.
IFS='|' read -r MODE URL REF RECORDED_LICENCE PROJECT WORKSPACE BUILD_TYPE \
  ENGINE EXPORT_PRESET LICENCE_STATUS LICENCE_SHA RECORDED_SUBMODULES RECORDED_LFS \
  < <(python3 - "${REGISTRY}" "${SLUG}" <<'PY'
import sys
sys.path.insert(0, "scripts")
import registry_lib

registry = registry_lib.load(sys.argv[1])
app = registry_lib.find(registry, sys.argv[2])
if app is None:
    print("|".join(["MISSING"] + [""] * 12))
    raise SystemExit(0)
view = registry_lib.normalise(app)
source = app.get("source") or {}
print("|".join([
    view["source_mode"],
    view["source_url"],
    view["source_ref"],
    view["licence"],
    view["project"],
    view["workspace"],
    view["build_type"],
    view["engine_version"],
    view["export_preset"],
    view["licence_status"],
    view["licence_sha256"],
    "true" if source.get("submodules") else "false",
    "true" if source.get("lfs") else "false",
]))
PY
) || fail "could not read ${REGISTRY}."

[[ "${MODE}" != "MISSING" ]] || fail "app '${SLUG}' is not registered in ${REGISTRY} (see docs/ADD-NEW-APP.md)."

[[ -z "${REF_OVERRIDE}" ]] || REF="${REF_OVERRIDE}"
SOURCE_DIR="apps/${SLUG}/src"
SOURCE_DOC="apps/${SLUG}/SOURCE.md"
FETCHED_AT="$(date -u +'%Y-%m-%dT%H:%M:%SZ')"

# Values recorded into SOURCE.md; set by the mode that runs.
PROJECTS=""
LICENCE_FILE_SHA=""
SUBMODULE_RECORD="none"
LFS_RECORD="none"
LICENCE_STATUS_RECORD="${LICENCE_STATUS:-}"

write_source_doc() {
  # $1 licence, $2 resolved commit, $3 project list ("none" when empty), $4 mode note
  local licence="$1" commit="$2" projects="$3" mode_note="$4"
  mkdir -p "apps/${SLUG}"
  cat > "${SOURCE_DOC}" <<EOF
# Source record — ${SLUG}

Generated by \`scripts/fetch-source.sh\`. Do not edit by hand: re-run the script.

| Field | Value |
| --- | --- |
| App slug | \`${SLUG}\` |
| Build type | ${BUILD_TYPE} |
| Source mode | ${mode_note} |
| Source URL | ${URL:-_(none — source lives in this repository)_} |
| Pinned ref | ${REF:-_(not applicable)_} |
| Resolved commit | \`${commit}\` |
| Licence detected | **${licence}** |
| Licence SHA-256 | ${LICENCE_FILE_SHA:-_(none)_} |
| Licence status | ${LICENCE_STATUS_RECORD:-_(not declared)_} |
| Submodules | ${SUBMODULE_RECORD} |
| LFS objects | ${LFS_RECORD} |
| Toolchain | ${ENGINE:-Xcode ${BUILD_TYPE}}${EXPORT_PRESET:+ / preset ${EXPORT_PRESET}} |
| Fetched at (UTC) | ${FETCHED_AT} |
| Detected project(s) | ${projects} |

## What this means

- The build is reproducible: it uses commit \`${commit}\`, not "whatever the
  branch was today". Change the pin deliberately in \`apps/registry.json\`.
- The licence was detected from the upstream repository and checked against
  the allow-list in \`scripts/fetch-source.sh\`. A licence that is missing,
  unrecognised, unverified, or incompatible with App Store distribution is
  refused — never silently accepted.
- Submodule commits and LFS object ids are recorded because both can move
  while the parent pin stays fixed.
- Upstream source is fetched into \`apps/${SLUG}/src/\`, which is **not**
  committed. Local modifications belong in \`apps/${SLUG}/patches/\` as
  numbered patch files (see \`docs/PATCHES.md\`), so the original source stays
  pristine and every change is reviewable.
EOF
}

emit_output() {
  # $1 key, $2 value — also prints, so the log shows the same value.
  local key="$1" value="$2"
  echo "${key}=${value}"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    echo "${key}=${value}" >> "${GITHUB_OUTPUT}"
  fi
}

sha256_of() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    sha256sum "$1" | awk '{print $1}'
  fi
}

LICENCE_CANDIDATES=(LICENSE LICENSE.md LICENSE.txt LICENCE LICENCE.md LICENCE.txt
                    COPYING COPYING.md LICENSE-MIT UNLICENSE)

find_licence_file() {
  local dir="$1" name
  for name in "${LICENCE_CANDIDATES[@]}"; do
    if [[ -f "${dir}/${name}" ]]; then
      printf '%s' "${dir}/${name}"
      return 0
    fi
  done
  printf ''
}

detect_licence() {
  local dir="$1" file
  file="$(find_licence_file "${dir}")"
  if [[ -z "${file}" ]]; then
    # Some packages declare the licence only in their manifest (SPDX identifier).
    if [[ -f "${dir}/Package.swift" ]] && grep -qiE 'license.*(MIT|Apache)' "${dir}/Package.swift"; then
      grep -oiE 'license[^A-Za-z]+(MIT|Apache-2\.0)' "${dir}/Package.swift" | head -n 1 | grep -oiE '(MIT|Apache-2\.0)' | head -n 1
      return 0
    fi
    printf ''
    return 0
  fi
  if grep -qiE 'Apache License' "${file}" && grep -qiE 'Version 2\.0' "${file}"; then echo "Apache-2.0"; return 0; fi
  if grep -qiE 'GNU AFFERO' "${file}"; then echo "AGPL-3.0"; return 0; fi
  if grep -qiE 'GNU LESSER GENERAL PUBLIC' "${file}"; then echo "LGPL"; return 0; fi
  if grep -qiE 'GNU GENERAL PUBLIC LICENSE' "${file}"; then
    if grep -qiE 'Version 3' "${file}"; then echo "GPL-3.0"; else echo "GPL-2.0"; fi
    return 0
  fi
  if grep -qiE 'Mozilla Public License' "${file}"; then echo "MPL-2.0"; return 0; fi
  if grep -qiE 'permission is hereby granted, free of charge' "${file}"; then echo "MIT"; return 0; fi
  if grep -qiE 'Redistribution and use in source and binary forms' "${file}"; then
    if grep -qiE 'Neither the name' "${file}"; then echo "BSD-3-Clause"; else echo "BSD-2-Clause"; fi
    return 0
  fi
  if grep -qiE 'Permission to use, copy, modify, and/or distribute' "${file}"; then echo "ISC"; return 0; fi
  if grep -qiE 'free and unencumbered software released into the public domain' "${file}"; then echo "Unlicense"; return 0; fi
  echo "UNKNOWN"
}

# Type-aware project detection (§4.4). Sets PROJECTS or fails with the fix.
detect_projects() {
  local dir="$1"
  local found=""
  case "${BUILD_TYPE}" in
    xcode)
      found="$(cd "${dir}" && find . -maxdepth 6 \( -name '*.xcodeproj' -o -name '*.xcworkspace' \) \
        -not -path './.git/*' -not -path '*/.build/*' -print 2>/dev/null | sed 's|^\./||' | sort | head -n 20 || true)"
      [[ -n "${found}" ]] || fail "app '${SLUG}' is build_type 'xcode' but no .xcodeproj or .xcworkspace was found within 6 levels of the repository root. Point toolchain.project at the project, or register the app with a different build_type. See docs/ADD-NEW-APP.md."
      ;;
    spm)
      found="$(cd "${dir}" && find . -maxdepth 6 -name 'Package.swift' \
        -not -path './.git/*' -not -path '*/.build/*' -print 2>/dev/null | sed 's|^\./||' | sort | head -n 20 || true)"
      [[ -n "${found}" ]] || fail "app '${SLUG}' is build_type 'spm' but no Package.swift was found within 6 levels of the repository root."
      ;;
    cocoapods)
      [[ -f "${dir}/Podfile" ]] || fail "app '${SLUG}' is build_type 'cocoapods' but no Podfile was found at the repository root."
      grep -qE '^[[:space:]]*platform[[:space:]]+:ios' "${dir}/Podfile" \
        || fail "app '${SLUG}' has a Podfile that never declares 'platform :ios'. CocoaPods cannot build an iOS app without it."
      found="$(cd "${dir}" && find . -maxdepth 6 \( -name '*.xcworkspace' -o -name '*.xcodeproj' \) \
        -not -path './.git/*' -print 2>/dev/null | sed 's|^\./||' | sort | head -n 20 || true)"
      [[ -n "${found}" ]] || fail "app '${SLUG}' is build_type 'cocoapods' but no .xcworkspace or .xcodeproj was found (run 'pod install' locally? the workspace is generated)."
      ;;
    flutter)
      [[ -f "${dir}/pubspec.yaml" ]] || fail "app '${SLUG}' is build_type 'flutter' but no pubspec.yaml was found at the repository root."
      grep -qE '^environment:' "${dir}/pubspec.yaml" \
        || fail "app '${SLUG}' has a pubspec.yaml without an 'environment:' block; Flutter cannot resolve its SDK constraints."
      [[ -d "${dir}/ios/Runner.xcworkspace" ]] || fail "app '${SLUG}' is build_type 'flutter' but ios/Runner.xcworkspace is missing. Run 'flutter create .' upstream, or point the registry at the right app."
      found="ios/Runner.xcworkspace"
      ;;
    godot)
      [[ -f "${dir}/project.godot" ]] || fail "app '${SLUG}' is build_type 'godot' but no project.godot was found at the repository root."
      [[ -f "${dir}/export_presets.cfg" ]] || fail "app '${SLUG}' is build_type 'godot' but no export_presets.cfg was found within 6 levels of the repo root. Godot needs an iOS export preset committed: open the project in the Godot editor, Project > Export > Add > iOS, and commit export_presets.cfg. See docs/ENGINES.md."
      grep -qE "^name=\"${EXPORT_PRESET:-}\"" "${dir}/export_presets.cfg" \
        || fail "app '${SLUG}' declares toolchain.export_preset '${EXPORT_PRESET:-<unset>}' but export_presets.cfg has no preset with that name. Presets found: $(grep -oE '^name="[^"]+"' "${dir}/export_presets.cfg" | sed 's/name=//' | tr '\n' ' '). See docs/ENGINES.md."
      found="project.godot export_presets.cfg"
      ;;
    unity)
      [[ -f "${dir}/ProjectSettings/ProjectVersion.txt" ]] || fail "app '${SLUG}' is build_type 'unity' but ProjectSettings/ProjectVersion.txt is missing (Unity rewrites it on open; commit it)."
      [[ -d "${dir}/Assets" ]] || fail "app '${SLUG}' is build_type 'unity' but there is no Assets/ directory."
      grep -q "m_EditorVersion: ${ENGINE}" "${dir}/ProjectSettings/ProjectVersion.txt" \
        || fail "app '${SLUG}' declares engine_version '${ENGINE}' but ProjectVersion.txt says '$(head -n 1 "${dir}/ProjectSettings/ProjectVersion.txt" | tr -d '\r')'. Unity cannot open a project with a different editor version."
      found="Assets ProjectSettings"
      ;;
    unreal)
      found="$(cd "${dir}" && find . -maxdepth 6 -name '*.uproject' \
        -not -path './.git/*' -print 2>/dev/null | sed 's|^\./||' | sort | head -n 5 || true)"
      [[ -n "${found}" ]] || fail "app '${SLUG}' is build_type 'unreal' but no .uproject was found."
      note "build_type 'unreal': the source was fetched for inspection only; the build refuses it (see docs/ENGINES.md#unreal)."
      ;;
    *)
      fail "app '${SLUG}' has unknown build_type '${BUILD_TYPE}'. Expected xcode, spm, cocoapods, flutter, godot, unity or unreal."
      ;;
  esac
  PROJECTS="${found}"
}

# ---------------------------------------------------------------------------
# Local mode: the source is this repository (the reference app, or a project
# that was added directly under apps/<slug>/).
# ---------------------------------------------------------------------------
if [[ "${MODE}" == "local" ]]; then
  echo "=== fetch-source: ${SLUG} (local) ==="
  TARGET="${PROJECT:-${WORKSPACE}}"
  [[ -n "${TARGET}" ]] || fail "local app '${SLUG}' has no project in ${REGISTRY}. Set toolchain.project and toolchain.scheme first (docs/ADD-NEW-APP.md)."
  [[ -e "${TARGET}" ]] || fail "local app '${SLUG}' points at '${TARGET}', which does not exist."
  detect_projects "."
  COMMIT="$(git rev-parse HEAD 2>/dev/null || echo "unknown")"
  LICENCE_STATUS_RECORD="${LICENCE_STATUS:-verified}"
  write_source_doc "${RECORDED_LICENCE:-own-work (in-repository)}" "${COMMIT}" "\`${TARGET}\`" "local — in this repository"
  echo "Local source verified: ${TARGET}"
  emit_output "source_mode" "local"
  emit_output "source_dir" "."
  emit_output "source_commit" "${COMMIT}"
  emit_output "source_licence" "own-work"
  emit_output "source_project" "${TARGET}"
  emit_output "build_type" "${BUILD_TYPE}"
  exit 0
fi

# ---------------------------------------------------------------------------
# Remote mode: a public upstream repository.
# ---------------------------------------------------------------------------
[[ "${MODE}" == "remote" ]] || fail "app '${SLUG}' has unknown source_mode '${MODE}' (expected 'local' or 'remote')."
[[ -n "${URL}" ]] || fail "remote app '${SLUG}' has no source_url in ${REGISTRY}."
[[ "${URL}" =~ ^https:// ]] || fail "source_url must be https:// (got '${URL}'). ssh:// and http:// are refused: they are neither verifiable nor public-safe."
[[ "${URL}" != *"@"* ]] || fail "source_url must not embed credentials."
[[ -n "${REF}" ]] || fail "remote app '${SLUG}' has no source_ref. Pin a tag or a 40-character commit in ${REGISTRY}."

echo "=== fetch-source: ${SLUG} (remote) ==="
note "url:  ${URL}"
note "ref:  ${REF}"
note "type: ${BUILD_TYPE}"

# Never prompt for credentials: a private or missing repo must fail, not hang
# and not quietly use whatever token happens to be in the environment.
export GIT_TERMINAL_PROMPT=0
export GIT_ASKPASS=/bin/echo
export GIT_CONFIG_NOSYSTEM=1

# Step 1 — is the source publicly reachable at all?
if ! git ls-remote --heads --tags "${URL}" >/dev/null 2>&1; then
  fail "cannot reach ${URL} without credentials. This system only builds publicly accessible source (or source you have explicit written permission to use). Check the URL, or make the repository public."
fi

# Step 2 — fetch into a temporary directory, then swap it in atomically, so a
# failed fetch can never leave a half-cloned tree behind for the build to use.
TMP_DIR="${SOURCE_DIR}.tmp.$$"
cleanup() { rm -rf "${TMP_DIR}" 2>/dev/null || true; }
trap cleanup EXIT

rm -rf "${TMP_DIR}"
mkdir -p "${TMP_DIR}"

if ! git -C "${TMP_DIR}" init -q; then
  fail "could not create a git repository in ${TMP_DIR}."
fi
git -C "${TMP_DIR}" remote add origin "${URL}"

# A branch/tag can be fetched shallowly; a bare commit SHA usually cannot, so
# fall back to a full fetch before giving up.
if ! git -C "${TMP_DIR}" fetch --depth 1 --quiet origin "${REF}" 2>/dev/null; then
  echo "Shallow fetch of '${REF}' failed; trying a full fetch (this can take a minute)…"
  if ! git -C "${TMP_DIR}" fetch --quiet origin "${REF}" 2>/dev/null; then
    fail "ref '${REF}' was not found in ${URL}. If it is a private branch or a deleted tag, fix source_ref in ${REGISTRY}."
  fi
fi

if ! git -C "${TMP_DIR}" checkout --quiet --detach FETCH_HEAD 2>/dev/null; then
  fail "fetched '${REF}' but could not check it out."
fi

RESOLVED="$(git -C "${TMP_DIR}" rev-parse HEAD)"
[[ "${RESOLVED}" =~ ^[0-9a-f]{40}$ ]] || fail "could not resolve a commit for '${REF}'."

# Step 3 — pin integrity. A 40-char pin that moves means the upstream branch was
# rewritten (or force-pushed); that is a supply-chain event, not a routine update.
if [[ "${REF}" =~ ^[0-9a-f]{40}$ && "${RESOLVED}" != "${REF}" ]]; then
  fail "pin mismatch: registry says ${REF} but the upstream resolved to ${RESOLVED}. Refusing to build different code than the reviewed pin."
fi

# Step 3b — submodules and LFS (§4.5). Both can move while the pin stays fixed,
# so their resolved ids are recorded in SOURCE.md.
if [[ "${RECORDED_SUBMODULES}" == "true" ]] || [[ -f "${TMP_DIR}/.gitmodules" ]]; then
  GIT_TERMINAL_PROMPT=0 git -C "${TMP_DIR}" -c protocol.file.allow=never \
    submodule update --init --recursive --depth 1 \
    || fail "submodule checkout failed for ${URL}. A submodule is unreachable without credentials; only public submodules are supported."
  SUBMODULE_RECORD="$(git -C "${TMP_DIR}" submodule status --recursive 2>/dev/null \
    | awk '{gsub(/^[+-]/,"",$1); print $2" @ "$1}' | paste -sd '; ' - || true)"
  [[ -n "${SUBMODULE_RECORD}" ]] || SUBMODULE_RECORD="none"
fi

if [[ "${RECORDED_LFS}" == "true" ]] || grep -q 'filter=lfs' "${TMP_DIR}/.gitattributes" 2>/dev/null; then
  command -v git-lfs >/dev/null 2>&1 || fail "git-lfs is required but not installed."
  git -C "${TMP_DIR}" lfs install --local >/dev/null 2>&1 || true
  git -C "${TMP_DIR}" lfs pull \
    || fail "git lfs pull failed. LFS objects are either missing upstream or need credentials; this system only builds publicly fetchable LFS content."
  LFS_COUNT="$(git -C "${TMP_DIR}" lfs ls-files 2>/dev/null | wc -l | tr -d ' ')"
  LFS_FIRST="$(git -C "${TMP_DIR}" lfs ls-files --long 2>/dev/null | head -n 10 | awk '{print $1}' | paste -sd ',' - || true)"
  LFS_RECORD="${LFS_COUNT} object(s)${LFS_FIRST:+: ${LFS_FIRST}}"
fi

# Step 4 — licence gate.
LICENCE="$(detect_licence "${TMP_DIR}")"
LICENCE_FILE="$(find_licence_file "${TMP_DIR}")"
if [[ -n "${LICENCE_FILE}" ]]; then
  LICENCE_FILE_SHA="$(sha256_of "${LICENCE_FILE}")"
fi

if [[ -z "${LICENCE}" ]]; then
  fail "no licence file found in ${URL} at ${RESOLVED}. A source with no licence is 'all rights reserved': it cannot legally be built and redistributed. Refusing. Ask the author for a licence, or use a permissively licensed project."
fi
if [[ "${LICENCE}" == "UNKNOWN" ]]; then
  fail "found a licence file in ${URL} but could not recognise it. This needs a human review: read the licence, then re-run with --allow-licence <SPDX-ID> if it permits redistribution of a modified app."
fi
if [[ "${LICENCE}" == GPL-* || "${LICENCE}" == AGPL-* || "${LICENCE}" == LGPL* ]]; then
  fail "detected ${LICENCE} in ${URL}. Copyleft licences are incompatible with App Store / TestFlight distribution (Apple's terms add restrictions the licence forbids). This system will not build it. See docs/ADD-NEW-APP.md."
fi
case " MIT Apache-2.0 BSD-2-Clause BSD-3-Clause ISC MPL-2.0 Unlicense 0BSD Zlib " in
  *" ${LICENCE} "*) ;;
  *)
    if [[ -n "${ALLOW_LICENCE}" && "${ALLOW_LICENCE}" == "${LICENCE}" ]]; then
      note "licence ${LICENCE} accepted explicitly via --allow-licence."
    else
      fail "licence '${LICENCE}' is not on the default allow-list (MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, MPL-2.0, Unlicense, 0BSD, Zlib). Review it, then re-run with --allow-licence ${LICENCE} if it is acceptable."
    fi
    ;;
esac

# A licence *change* upstream is never accepted automatically, even to another
# allow-listed licence: it is a legal fact that a human should confirm.
if [[ -n "${RECORDED_LICENCE}" && "${RECORDED_LICENCE}" != "${LICENCE}" && "${RECORDED_LICENCE}" != "own-work (in-repository)" ]]; then
  if [[ -n "${ALLOW_LICENCE}" && "${ALLOW_LICENCE}" == "${LICENCE}" ]]; then
    note "recorded licence '${RECORDED_LICENCE}' differs from upstream '${LICENCE}' — accepted explicitly."
  else
    fail "upstream licence changed since it was reviewed: recorded '${RECORDED_LICENCE}', now '${LICENCE}'. Refusing to accept a licence change automatically. Review it and re-run with --allow-licence ${LICENCE}."
  fi
fi

# Changed licence *text* for the same id (e.g. a reworded MIT) is also a review
# event. --accept-licence-change records the new hash.
if [[ -n "${LICENCE_SHA}" && -n "${LICENCE_FILE_SHA}" && "${LICENCE_SHA}" != "${LICENCE_FILE_SHA}" ]]; then
  if [[ "${ACCEPT_LICENCE_CHANGE}" -eq 1 ]]; then
    note "licence text changed (${LICENCE_SHA:0:12} -> ${LICENCE_FILE_SHA:0:12}); accepted with --accept-licence-change."
  else
    fail "licence text changed since review: ${REGISTRY} records ${LICENCE_SHA} but the fetched ${LICENCE} file hashes to ${LICENCE_FILE_SHA}. Read the new text; if acceptable, re-run with --accept-licence-change and update licence_sha256 in ${REGISTRY}."
  fi
fi

# The licence must have been reviewed. This gate is enforced in CI, where a
# pending review would otherwise build silently on every push.
if [[ "${LICENCE_STATUS_RECORD}" != "verified" ]]; then
  if [[ -n "${GITHUB_ACTIONS:-}" ]]; then
    fail "licence not verified for '${SLUG}'; approve it in ${REGISTRY} (set source.licence_status to \"verified\" after reading the licence) before CI builds it."
  fi
  note "licence_status is '${LICENCE_STATUS_RECORD:-missing}' — CI will refuse until it is set to \"verified\"."
fi

# Step 5 — is it actually buildable source? (§4.4)
detect_projects "${TMP_DIR}"

# Step 6 — install.
# An empty src/ (just the .gitkeep that add-app.sh leaves behind) is not
# "already fetched"; only real content is.
src_has_content() {
  [[ -d "${SOURCE_DIR}" ]] || return 1
  [[ -n "$(find "${SOURCE_DIR}" -mindepth 1 -not -name '.gitkeep' -print -quit 2>/dev/null || true)" ]]
}

if src_has_content && [[ "${FORCE}" -eq 0 ]]; then
  fail "${SOURCE_DIR} already contains fetched source. Re-run with --force to re-fetch (your patches are safe: they live in apps/${SLUG}/patches/)."
fi
rm -rf "${SOURCE_DIR}"
mv "${TMP_DIR}" "${SOURCE_DIR}"

PROJECT_LIST="$(printf '%s' "${PROJECTS}" | tr '\n' ' ')"
write_source_doc "${LICENCE}" "${RESOLVED}" "${PROJECT_LIST}" "remote — ${URL}"

echo ""
echo "Fetched ${SLUG} — licence ${LICENCE} (sha256 ${LICENCE_FILE_SHA:0:12}…), commit ${RESOLVED}"
echo "Submodules: ${SUBMODULE_RECORD}"
echo "LFS: ${LFS_RECORD}"
echo "Detected project(s):"
printf '%s\n' "${PROJECTS}" | sed 's/^/  - /'
echo "Record written to ${SOURCE_DOC}"

emit_output "source_mode" "remote"
emit_output "source_dir" "${SOURCE_DIR}"
emit_output "source_commit" "${RESOLVED}"
emit_output "source_licence" "${LICENCE}"
emit_output "source_licence_sha256" "${LICENCE_FILE_SHA}"
emit_output "source_project" "$(printf '%s' "${PROJECTS}" | head -n 1)"
emit_output "build_type" "${BUILD_TYPE}"
