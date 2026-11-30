# Adding a new app

This system is built so that adding a second (or tenth) app never
breaks the first. The rule is simple: **an app is a registry entry
plus a project — never a workflow edit.**

## Step 1 — Scaffold

```bash
./scripts/add-app.sh MyCoolApp com.example.mycoolapp
```

This creates:

```
apps/mycoolapp/
  Sources/MycoolappApp.swift        # @main entry (skeleton)
  Sources/MycoolappContentView.swift # first view (skeleton)
  build.json                        # per-app build configuration
```

…and appends the app to `apps/registry.json` with status
`"scaffolded"`. It does not touch `BooneApp/`, any other app, or the
workflow. Running it twice for the same slug is an error, not a
duplicate.

If you omit the bundle ID it defaults to `com.boone.<slug>`.

## Step 2 — Give the app a real Xcode project

The scaffold is source only — it has no `.xcodeproj` yet, and the
workflow will refuse to build it until one exists (the resolve step
fails with a named error). Two ways to get one:

**A. Copy the reference project (recommended for a SwiftUI app).**
Copy `BooneApp.xcodeproj` to `apps/mycoolapp/Mycoolapp.xcodeproj`,
open it in Xcode on a Mac (or edit `project.pbxproj` carefully), and
rename the target, scheme, bundle ID and source paths to the new app.
The BooneApp project is the template: iOS 17+, Swift 6, MVVM.

**B. Point at an existing project.** If the app already has an Xcode
project (e.g. an open-source app you forked), put its path in
`build.json` instead of creating one:

```json
{
  "slug": "mycoolapp",
  "name": "MyCoolApp",
  "bundle_id": "com.example.mycoolapp",
  "project": "apps/mycoolapp/MyCoolApp.xcodeproj",
  "scheme": "MyCoolApp",
  "deployment_target": "17.0",
  "notes": ""
}
```

Then update the registry entry's `project` and `scheme` to match,
and set `"status": "active"`.

## Step 3 — Build it

Push, then run the workflow with the new slug:

- **Actions → iOS Build → Run workflow → app: `mycoolapp`**

The validate job builds and tests it on the simulator; the archive
job exports its IPA. BooneApp's builds are unaffected — each run
builds exactly one app.

## Step 4 — Signing (optional, per app)

Signing is per bundle ID. A new app needs its own provisioning
profile for its own bundle ID. The five secrets are repo-wide, so a
second app needs either:

- a separate profile/certificate per app (store them under different
  secret names and pass them in — the workflow currently reads the
  five standard names, so for now use one signing identity per repo),
  **or**
- the same distribution certificate with a profile for the new
  bundle ID, swapping `PROVISIONING_PROFILE_BASE64` /
  `PROFILE_NAME` / `BUNDLE_ID` before the run.

This is a known limitation of the v1 signing model: one signing
identity per repository. It is documented here rather than hidden.
Per-app signing (GitHub Environments, one environment per app) is the
planned v2 improvement — see `docs/ARCHITECTURE.md` decisions log.

## Checklist

- [ ] `./scripts/add-app.sh` run; `apps/<slug>/` exists
- [ ] Xcode project exists and opens (or `build.json` points at one)
- [ ] `apps/registry.json` entry has `project`, `scheme`, status `active`
- [ ] `git push`, workflow run with `app: <slug>` is green
- [ ] (signed only) provisioning profile exists for the new bundle ID
- [ ] BooneApp still builds (run the workflow with `app: boone`)

## What not to do

- Do not copy `.github/workflows/ios-build.yml` per app. One
  workflow, many apps — that is the design.
- Do not commit `.p12`, `.mobileprovision`, certificates or keys.
  `.gitignore` blocks them; the workflow reads them only from
  Secrets.
- Do not edit `BooneApp/` to add a new app. New apps live under
  `apps/<slug>/`.
