#!/usr/bin/env bash
# add-app.sh — Register a new app in the Boone build system.
#
# Usage:
#   ./scripts/add-app.sh <slug> [name] [options]
#
#   <slug>   lowercase letters, digits, dashes: "mycoolapp", "notes-app"
#   [name]   human name, quoted: "My Cool App" (default: the slug)
#
# Options:
#   --name "My App"          same as the positional name
#   --bundle-id ID           default: com.boone.<slug>
#   --source-url URL         public https repository to build from
#   --source-ref REF         tag or 40-character commit (required with --source-url)
#   --scheme NAME            Xcode scheme (default: to be set once a project exists)
#   --project PATH           Xcode project/workspace path
#   --export-method METHOD   ad-hoc (default), development, app-store-connect
#
# What it does:
#   1. Validates the slug and refuses a slug that already exists.
#   2. Creates apps/<slug>/ with README.md, patches/ and src/.
#   3. Appends exactly one entry to apps/registry.json — every other app's entry
#      is left byte-for-byte alone, and the file stays valid JSON.
#   4. Re-validates the registry and prints the honest next step.
#
# It never overwrites existing source, never edits the workflow (adding an app
# must not require editing YAML), and never touches BooneApp/.
set -euo pipefail

fail() { echo "ERROR (add-app): $*" >&2; exit 1; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

REGISTRY="apps/registry.json"
[[ -f "${REGISTRY}" ]] || fail "apps/registry.json not found (run from the repository root)."
command -v python3 >/dev/null 2>&1 || fail "python3 is required."

if [[ $# -lt 1 || "$1" == "-h" || "$1" == "--help" ]]; then
  sed -n '2,32p' "${BASH_SOURCE[0]}"
  [[ $# -ge 1 ]] || exit 1
  exit 0
fi

SLUG="$1"; shift
NAME=""
BUNDLE_ID=""
SOURCE_URL=""
SOURCE_REF=""
SCHEME=""
PROJECT=""
EXPORT_METHOD="ad-hoc"

if [[ $# -gt 0 && "$1" != --* ]]; then NAME="$1"; shift; fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name)          [[ $# -ge 2 ]] || fail "--name needs a value";         NAME="$2"; shift 2 ;;
    --bundle-id)     [[ $# -ge 2 ]] || fail "--bundle-id needs a value";    BUNDLE_ID="$2"; shift 2 ;;
    --source-url)    [[ $# -ge 2 ]] || fail "--source-url needs a value";   SOURCE_URL="$2"; shift 2 ;;
    --source-ref)    [[ $# -ge 2 ]] || fail "--source-ref needs a value";   SOURCE_REF="$2"; shift 2 ;;
    --scheme)        [[ $# -ge 2 ]] || fail "--scheme needs a value";       SCHEME="$2"; shift 2 ;;
    --project)       [[ $# -ge 2 ]] || fail "--project needs a value";      PROJECT="$2"; shift 2 ;;
    --export-method) [[ $# -ge 2 ]] || fail "--export-method needs a value"; EXPORT_METHOD="$2"; shift 2 ;;
    *) fail "unknown argument: $1 (run --help)" ;;
  esac
done

# --- 1. Validate the slug ---------------------------------------------------
if ! [[ "${SLUG}" =~ ^[a-z][a-z0-9-]{1,40}$ ]]; then
  fail "invalid slug '${SLUG}'. Use lowercase letters, digits and single dashes, starting with a letter (e.g. my-app)."
fi
if [[ "${SLUG}" == *--* || "${SLUG}" == *- ]]; then
  fail "invalid slug '${SLUG}': no double dashes, no trailing dash."
fi
case "${SLUG}" in
  boone) fail "'boone' is the reference app and already exists." ;;
esac

# --- 2. Refuse duplicates, in the registry and on disk ----------------------
if python3 - "${REGISTRY}" "${SLUG}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    registry = json.load(f)
sys.exit(0 if any(a.get("slug") == sys.argv[2] for a in registry["apps"]) else 1)
PY
then
  fail "app '${SLUG}' is already registered in apps/registry.json. Choose a different slug."
fi

APP_DIR="apps/${SLUG}"
if [[ -e "${APP_DIR}" ]]; then
  fail "${APP_DIR} already exists. This script never overwrites existing source — choose a different slug, or remove the directory yourself after checking it."
fi

[[ -n "${NAME}" ]] || NAME="${SLUG}"
[[ -n "${BUNDLE_ID}" ]] || BUNDLE_ID="com.boone.${SLUG}"
# Bundle IDs cannot contain dashes in some identifiers; normalise the slug part.
BUNDLE_ID="${BUNDLE_ID//-/_}"
[[ "${BUNDLE_ID}" =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9_-]+)+$ ]] || fail "invalid bundle id '${BUNDLE_ID}' (expected reverse-DNS, e.g. com.example.myapp)."

case "${EXPORT_METHOD}" in
  ad-hoc|development|app-store-connect|enterprise) ;;
  *) fail "invalid --export-method '${EXPORT_METHOD}' (ad-hoc, development, app-store-connect, enterprise)" ;;
esac

if [[ -n "${SOURCE_URL}" ]]; then
  [[ "${SOURCE_URL}" =~ ^https:// ]] || fail "--source-url must be https://"
  [[ -n "${SOURCE_REF}" ]] || fail "--source-url needs --source-ref (pin a tag or a 40-character commit)."
  SOURCE_MODE="remote"
  PROJECT_PATH="${PROJECT}"
else
  [[ -z "${SOURCE_REF}" ]] || fail "--source-ref only makes sense with --source-url."
  SOURCE_MODE="local"
  PROJECT_PATH="${PROJECT}"
fi

# --- 3. Create the app directory (never overwriting anything) ---------------
mkdir -p "${APP_DIR}/patches" "${APP_DIR}/src"
touch "${APP_DIR}/src/.gitkeep"

cat > "${APP_DIR}/README.md" <<EOF
# ${NAME} (\`${SLUG}\`)

Registered by \`scripts/add-app.sh\`. This directory holds everything that is
specific to this app; the shared pipeline never needs to change for it.

| Field | Value |
| --- | --- |
| Slug | \`${SLUG}\` |
| Bundle ID | \`${BUNDLE_ID}\` |
| Source mode | ${SOURCE_MODE} |
| Source URL | ${SOURCE_URL:-_(in this repository)_} |
| Pinned ref | ${SOURCE_REF:-_(not applicable)_} |

## Layout

- \`patches/\` — numbered modifications (\`001-*.patch\`) applied in order.
  See \`docs/PATCHES.md\`.
- \`src/\` — fetched upstream source. **Not committed** (it is in
  \`.gitignore\`); recreate it any time with
  \`./scripts/fetch-source.sh --app ${SLUG}\`.
- \`SOURCE.md\` — generated record of exactly what was fetched: licence,
  URL, pinned ref and resolved commit.

## Next steps

1. $(if [[ "${SOURCE_MODE}" == "remote" ]]; then echo "Fetch the pinned source: \`./scripts/fetch-source.sh --app ${SLUG}\` — it inspects the licence first and refuses anything unclear or copyleft."; else echo "Add the Xcode project for this app, or point \`project\` in \`apps/registry.json\` at an existing one."; fi)
2. Set \`project\` and \`scheme\` in \`apps/registry.json\` and change
   \`status\` to \`active\`.
3. Run \`./scripts/validate.sh\`, then trigger **Actions → iOS Build →
   Run workflow** with \`app: ${SLUG}\`.
EOF

# --- 4. Register the app (one entry, everything else untouched) -------------
python3 - "${REGISTRY}" "${SLUG}" "${NAME}" "${BUNDLE_ID}" "${SOURCE_MODE}" \
          "${SOURCE_URL}" "${SOURCE_REF}" "${PROJECT_PATH}" "${SCHEME}" "${EXPORT_METHOD}" <<'PY'
import json, sys

(registry_path, slug, name, bundle_id, source_mode,
 source_url, source_ref, project, scheme, export_method) = sys.argv[1:11]

with open(registry_path, encoding="utf-8") as f:
    registry = json.load(f)

if any(a.get("slug") == slug for a in registry["apps"]):
    raise SystemExit(f"'{slug}' appeared in the registry while this script was running; nothing was written.")

registry["apps"].append({
    "slug": slug,
    "name": name,
    "status": "registered",
    "source_mode": source_mode,
    "source_url": source_url,
    "source_ref": source_ref,
    "source_licence": "",
    "project": project or None,
    "scheme": scheme or None,
    "bundle_id": bundle_id,
    "export_method": export_method,
    "patches": [],
    "build_settings": {},
    "permitted_overrides": [],
})
registry["apps"].sort(key=lambda app: app["slug"])

with open(registry_path, "w", encoding="utf-8") as f:
    json.dump(registry, f, indent=2, ensure_ascii=False)
    f.write("\n")
print(f"Registered '{slug}' in apps/registry.json")
PY

# --- 5. Re-validate what we just wrote --------------------------------------
python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "${REGISTRY}" \
  || fail "the registry is not valid JSON after the update. Revert apps/registry.json with 'git checkout -- apps/registry.json'."

echo ""
echo "Added app:"
echo "  slug:        ${SLUG}"
echo "  name:        ${NAME}"
echo "  bundle id:   ${BUNDLE_ID}"
echo "  source mode: ${SOURCE_MODE}"
echo "  directory:   ${APP_DIR}/"
echo ""
echo "Nothing else was modified. Next:"
if [[ "${SOURCE_MODE}" == "remote" ]]; then
  echo "  1. ./scripts/fetch-source.sh --app ${SLUG}      (checks the licence, pins the commit)"
else
  echo "  1. Add the Xcode project for ${NAME}, then set 'project' + 'scheme' in apps/registry.json."
fi
echo "  2. Set apps/registry.json status to \"active\" once the project exists."
echo "  3. ./scripts/validate.sh && git push  — then run the workflow with app: ${SLUG}"
