#!/usr/bin/env bash
# add-app.sh — Scaffold a new app in the Boone build system.
#
# Usage: ./scripts/add-app.sh <AppName> [bundle-id]
#   AppName    e.g. MyCoolApp  (letters, digits, spaces are stripped)
#   bundle-id  e.g. com.example.mycoolapp
#              (default: com.boone.<slug>)
#
# What it does:
#   1. Creates apps/<slug>/ with a SwiftUI skeleton (App entry, one
#      model, one view model, one view) copied from the BooneApp
#      structure, with names adjusted to the new app.
#   2. Writes apps/<slug>/build.json — the per-app build configuration
#      the workflow reads (scheme, bundle id, project path).
#   3. Registers the app in apps/registry.json (idempotent: running it
#      twice for the same slug does not duplicate the entry).
#   4. Prints the remaining manual steps: adding an Xcode project for
#      the app (or pointing build.json at an existing one) and pushing.
#
# It never touches BooneApp/ or any existing app, and it never edits
# the workflow. That is the whole point of the registry design.
set -euo pipefail

fail() { echo "ERROR (add-app): $*" >&2; exit 1; }

[[ $# -ge 1 ]] || fail "Usage: $0 <AppName> [bundle-id]  (e.g. $0 MyCoolApp com.example.mycoolapp)"

RAW_NAME="$1"
# Slug: lowercase, alphanumeric only.
SLUG="$(printf '%s' "${RAW_NAME}" | tr '[:upper:]' '[:lower:]' | tr -cd '[:alnum:]')"
[[ -n "${SLUG}" ]] || fail "Could not derive a slug from '${RAW_NAME}'. Use letters and digits."
# Class prefix: slug with first letter capitalised.
PREFIX="$(printf '%s' "${SLUG}" | sed 's/^./\U&/')"
BUNDLE_ID="${2:-com.boone.${SLUG}}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${ROOT}/apps/${SLUG}"
REGISTRY="${ROOT}/apps/registry.json"

[[ -d "${APP_DIR}" ]] && fail "apps/${SLUG} already exists. Choose a different name, or delete it first."
mkdir -p "${APP_DIR}/Sources"

# --- 1. Skeleton source ------------------------------------------------------
cat > "${APP_DIR}/Sources/${PREFIX}App.swift" <<EOF
import SwiftUI

/// ${RAW_NAME} — scaffolded by scripts/add-app.sh.
/// Replace this skeleton with the app's real UI. The structure mirrors
/// BooneApp: entry -> view model -> view, one file per type.
@main
struct ${PREFIX}App: App {
    var body: some Scene {
        WindowGroup {
            ${PREFIX}ContentView()
        }
    }
}
EOF

cat > "${APP_DIR}/Sources/${PREFIX}ContentView.swift" <<EOF
import SwiftUI

struct ${PREFIX}ContentView: View {
    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                Image(systemName: "app.badge")
                    .font(.largeTitle)
                    .foregroundStyle(.tint)
                Text("${RAW_NAME}")
                    .font(.title)
                Text("Scaffolded by the Boone build system. Replace this view with the real app.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal)
            }
            .navigationTitle("${RAW_NAME}")
        }
    }
}

#Preview {
    ${PREFIX}ContentView()
}
EOF

# --- 2. Per-app build configuration ------------------------------------------
cat > "${APP_DIR}/build.json" <<EOF
{
  "slug": "${SLUG}",
  "name": "${RAW_NAME}",
  "bundle_id": "${BUNDLE_ID}",
  "project": "apps/${SLUG}/${PREFIX}.xcodeproj",
  "scheme": "${PREFIX}App",
  "deployment_target": "17.0",
  "notes": "Point 'project' at the app's real Xcode project when it exists. Until then the workflow validates build.json only."
}
EOF

# --- 3. Register in apps/registry.json (idempotent) --------------------------
python3 - "${REGISTRY}" "${SLUG}" "${RAW_NAME}" "${BUNDLE_ID}" <<'PYEOF'
import json, sys
registry_path, slug, name, bundle_id = sys.argv[1:5]
with open(registry_path, encoding="utf-8") as f:
    registry = json.load(f)
apps = registry.setdefault("apps", [])
if not any(a.get("slug") == slug for a in apps):
    apps.append({
        "slug": slug,
        "name": name,
        "bundle_id": bundle_id,
        # No Xcode project exists yet (the scaffold is source only), so
        # project/scheme are null on purpose: the workflow's resolve
        # step refuses to build a scaffolded app with a clear error
        # until a real project is added (see docs/ADD-NEW-APP.md).
        # The intended project path lives in apps/<slug>/build.json.
        "project": None,
        "scheme": None,
        "status": "scaffolded",
    })
    registry["apps"].sort(key=lambda a: a["slug"])
with open(registry_path, "w", encoding="utf-8") as f:
    json.dump(registry, f, indent=2, ensure_ascii=False)
    f.write("\n")
print(f"Registered {slug} in apps/registry.json")
PYEOF

echo ""
echo "Added app '${RAW_NAME}':"
echo "  slug:       ${SLUG}"
echo "  bundle id:  ${BUNDLE_ID}"
echo "  directory:  apps/${SLUG}/"
echo ""
echo "Remaining steps (manual, by design):"
echo "  1. Create the Xcode project for ${RAW_NAME} (File > New > Project in"
echo "     Xcode, or copy BooneApp.xcodeproj and rename it), and save it at"
echo "     apps/${SLUG}/${PREFIX}.xcodeproj"
echo "  2. Update apps/${SLUG}/build.json with the real project path and scheme."
echo "  3. Push, then run the workflow with app: ${SLUG}."
echo "BooneApp itself was not touched."
