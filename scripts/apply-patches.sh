#!/usr/bin/env bash
# apply-patches.sh — Apply an app's numbered patches, deterministically.
#
# Usage:
#   ./scripts/apply-patches.sh [--app SLUG] [--check] [--reverse] [--list]
#
#   --app SLUG   App slug from apps/registry.json (default: default_app)
#   --check      Dry run: verify every patch applies, change nothing
#   --reverse    Un-apply the recorded patches, newest first
#   --list       Print the ledger (name, SHA-256, applied) and exit; also
#                writes patches_json to $GITHUB_OUTPUT for provenance
#   --patches-dir DIR  read patches from DIR instead of apps/<slug>/patches
#
# Rules this script enforces:
#   * Patch files live in apps/<slug>/patches/ and are named
#     001-something.patch, 002-something.patch, …
#   * They are applied in numeric order, never alphabetical order.
#   * The numbering must start at 001 and be contiguous — a gap is an error,
#     because it means a patch was deleted or misplaced.
#   * The first failing patch stops everything, with git's own error message
#     and the patch name. Conflicts are never ignored and never "resolved"
#     automatically.
#   * A patch is never applied twice: the names already applied are recorded
#     in apps/<slug>/patches/.applied (not committed) and skipped on re-runs.
#   * The pristine upstream source is never rewritten: patches are applied to
#     the working tree only, and the original clone is recoverable by re-running
#     scripts/fetch-source.sh.
set -euo pipefail

fail() { echo "ERROR (apply-patches): $*" >&2; exit 1; }
note() { echo "  $*"; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

REGISTRY="apps/registry.json"
SLUG=""
CHECK_ONLY=0
REVERSE=0
LIST_ONLY=0
JSON_OUT=0
PATCH_DIR_OVERRIDE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)     [[ $# -ge 2 ]] || fail "--app needs a value"; SLUG="$2"; shift 2 ;;
    --check)   CHECK_ONLY=1; shift ;;
    --reverse) REVERSE=1; shift ;;
    --list)    LIST_ONLY=1; shift ;;
    --json)    JSON_OUT=1; shift ;;
    --patches-dir) [[ $# -ge 2 ]] || fail "--patches-dir needs a value"; PATCH_DIR_OVERRIDE="$2"; shift 2 ;;
    -h|--help) sed -n '2,30p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)         fail "unknown argument: $1 (run --help)" ;;
  esac
done

# --json is the machine-readable form of the ledger, so it implies --list.
[[ "${JSON_OUT}" -eq 1 ]] && LIST_ONLY=1

[[ -f "${REGISTRY}" ]] || fail "apps/registry.json not found (run from the repository)."
command -v git >/dev/null 2>&1 || fail "git is required (patches are applied with 'git apply')."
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
[[ "${SLUG}" =~ ^[a-z][a-z0-9-]{0,40}$ ]] || fail "invalid app slug '${SLUG}'."

# "|" is not whitespace, so an empty declared list does not shift the fields.
IFS='|' read -r MODE DECLARED PROJECT < <(python3 - "${REGISTRY}" "${SLUG}" <<'PY'
import json, sys
registry_path, slug = sys.argv[1], sys.argv[2]
with open(registry_path, encoding="utf-8") as f:
    registry = json.load(f)
app = next((a for a in registry.get("apps", []) if a.get("slug") == slug), None)
if app is None:
    print("|".join(["MISSING", "", ""]))
else:
    print("|".join([
        str(app.get("source_mode") or "local"),
        ",".join(app.get("patches") or []),
        app.get("project") or "",
    ]))
PY
) || fail "could not read apps/registry.json."

[[ "${MODE}" != "MISSING" ]] || fail "app '${SLUG}' is not registered in apps/registry.json."

PATCH_DIR="apps/${SLUG}/patches"
[[ -n "${PATCH_DIR_OVERRIDE}" ]] && PATCH_DIR="${PATCH_DIR_OVERRIDE}"
STATE_FILE="${PATCH_DIR}/.applied"

# --- Ledger mode: no target required, nothing is applied ---------------------
if [[ "${LIST_ONLY}" -eq 1 ]]; then
  python3 - "${PATCH_DIR}" "${STATE_FILE}" "${JSON_OUT}" <<PY
import hashlib, json, os, sys

patch_dir, state_file, json_out = sys.argv[1:4]
names = sorted(n for n in os.listdir(patch_dir) if n.endswith(".patch")) if os.path.isdir(patch_dir) else []
applied = set()
if os.path.isfile(state_file):
    with open(state_file, encoding="utf-8") as handle:
        applied = {line.strip() for line in handle if line.strip()}

entries = []
for name in names:
    path = os.path.join(patch_dir, name)
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    entries.append({"name": name, "sha256": digest, "applied": name in applied,
                    "bytes": os.path.getsize(path)})

if json_out == "1":
    print(json.dumps(entries))
else:
    print("  %-42s %-16s %s" % ("patch", "sha256", "applied"))
    for entry in entries:
        print("  %-42s %-16s %s" % (entry["name"], entry["sha256"][:16],
                                    "yes" if entry["applied"] else "no"))
    print("  %d patch(es)" % len(entries))

output = os.environ.get("GITHUB_OUTPUT")
if output:
    with open(output, "a", encoding="utf-8") as handle:
        handle.write("patches_json=%s\n" % json.dumps(entries))
PY
  exit 0
fi

# Where do the patches land? Remote apps are patched in the fetched clone;
# local apps are patched in this repository.
if [[ -d "apps/${SLUG}/src/.git" ]]; then
  TARGET="apps/${SLUG}/src"
elif [[ "${MODE}" == "local" ]]; then
  TARGET="."
else
  fail "no fetched source for '${SLUG}' at apps/${SLUG}/src. Run ./scripts/fetch-source.sh --app ${SLUG} first."
fi

[[ -d "${PATCH_DIR}" ]] || fail "missing patch directory ${PATCH_DIR}."

echo "=== apply-patches: ${SLUG} ==="
note "patches: ${PATCH_DIR}"
note "target:  ${TARGET}"

# --- Collect and validate the patch list -----------------------------------
# A glob, not `find -printf`: macOS find is BSD find and has no -printf.
# Globs expand in C order, which for zero-padded NNN names is numeric order.
PATCHES=()
for file in "${PATCH_DIR}"/*.patch; do
  [[ -e "${file}" ]] && PATCHES+=("$(basename "${file}")")
done

if [[ "${#PATCHES[@]}" -eq 0 ]]; then
  echo "No patches to apply for '${SLUG}' — nothing to do."
  exit 0
fi

EXPECTED=1
for name in "${PATCHES[@]}"; do
  [[ "${name}" =~ ^[0-9]{3}-[a-z0-9][a-z0-9._-]*\.patch$ ]] \
    || fail "bad patch name '${name}'. Expected NNN-lowercase-name.patch, e.g. 001-rename-app.patch (see docs/PATCHES.md)."
  number=$((10#${name%%-*}))
  if [[ "${number}" -ne "${EXPECTED}" ]]; then
    fail "patch numbering is broken: expected $(printf '%03d' "${EXPECTED}")-*.patch, found '${name}'. Numbering must start at 001 and be contiguous — never renumber, insert or delete a released patch."
  fi
  EXPECTED=$((EXPECTED + 1))
done

# The registry lists the patches it expects. Keep the two in sync so a patch file
# cannot be added to the tree without anyone noticing.
if [[ -n "${DECLARED}" ]]; then
  DECLARED_SORTED="$(printf '%s\n' "${DECLARED}" | tr ',' '\n' | sed '/^$/d' | sort | tr '\n' ' ')"
  ACTUAL_SORTED="$(printf '%s\n' "${PATCHES[@]}" | sort | tr '\n' ' ')"
  [[ "${DECLARED_SORTED}" == "${ACTUAL_SORTED}" ]] \
    || fail "apps/registry.json lists patches [${DECLARED_SORTED}] but ${PATCH_DIR} contains [${ACTUAL_SORTED}]. Update the registry entry's \"patches\" array to match."
fi

# --- Already applied? -------------------------------------------------------
applied_contains() {
  [[ -f "${STATE_FILE}" ]] && grep -qxF "$1" "${STATE_FILE}"
}

record_applied() {
  mkdir -p "${PATCH_DIR}"
  touch "${STATE_FILE}"
  grep -qxF "$1" "${STATE_FILE}" || printf '%s\n' "$1" >> "${STATE_FILE}"
}

forget_applied() {
  [[ -f "${STATE_FILE}" ]] || return 0
  grep -vxF "$1" "${STATE_FILE}" > "${STATE_FILE}.tmp" || true
  mv "${STATE_FILE}.tmp" "${STATE_FILE}"
}

# --- Reverse mode -----------------------------------------------------------
if [[ "${REVERSE}" -eq 1 ]]; then
  echo "Reversing patches (newest first)…"
  for (( idx=${#PATCHES[@]}-1; idx>=0; idx-- )); do
    name="${PATCHES[idx]}"
    if ! applied_contains "${name}"; then
      note "skip ${name} (not recorded as applied)"
      continue
    fi
    if ! git -C "${TARGET}" apply --reverse -p1 --whitespace=nowarn "${PWD}/${PATCH_DIR}/${name}"; then
      fail "could not reverse '${name}'. The tree has changed since it was applied; re-run scripts/fetch-source.sh --app ${SLUG} --force to get a clean tree."
    fi
    forget_applied "${name}"
    note "reversed ${name}"
  done
  echo "All recorded patches reversed."
  exit 0
fi

# --- Dry run ----------------------------------------------------------------
if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  pending=0
  for name in "${PATCHES[@]}"; do
    if applied_contains "${name}"; then
      note "skip ${name} (already applied)"
      continue
    fi
    if ! git -C "${TARGET}" apply --check -p1 --whitespace=nowarn "${PWD}/${PATCH_DIR}/${name}"; then
      fail "'${name}' does not apply cleanly (checked with 'git apply --check'). Resolve it by re-fetching the pinned source, or fix the patch."
    fi
    note "ok   ${name}"
    pending=$((pending + 1))
  done
  echo "Dry run passed: ${pending} patch(es) would be applied."
  exit 0
fi

# --- Apply ------------------------------------------------------------------
applied_now=0
for name in "${PATCHES[@]}"; do
  if applied_contains "${name}"; then
    note "skip ${name} (already applied)"
    continue
  fi
  echo "Applying ${name}…"
  if ! git -C "${TARGET}" apply -p1 --whitespace=nowarn "${PWD}/${PATCH_DIR}/${name}"; then
    echo "" >&2
    echo "ERROR (apply-patches): '${name}' failed to apply. Nothing after it was attempted." >&2
    echo "  The patch no longer matches the pinned source, probably because the" >&2
    echo "  upstream commit changed (check apps/${SLUG}/SOURCE.md) or the patch was" >&2
    echo "  edited without re-testing. See docs/PATCHES.md." >&2
    exit 1
  fi
  record_applied "${name}"
  applied_now=$((applied_now + 1))
done

echo "Applied ${applied_now} patch(es) to ${TARGET}."
git -C "${TARGET}" --no-pager diff --stat 2>/dev/null || true
