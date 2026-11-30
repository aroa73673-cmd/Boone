# Boone — Reusable iOS Build Foundation

> **Build iOS apps on a cloud Mac. No Mac required. Sign the IPA yourself.**

Boone is a reusable foundation for preparing iOS source code and building
IPAs with **GitHub Actions macOS runners** — a real Mac in the cloud, for
the length of one build job, that you never have to own, maintain or pay
for (public repositories are free on GitHub Actions).

This is **not** a one-app demo. It is a template system:

- a proper SwiftUI reference app (`BooneApp`) with MVVM structure,
- one workflow (`.github/workflows/ios-build.yml`) that validates, tests,
  archives and exports an IPA for **any** app registered in `apps/`,
- scripts that select Xcode, build, sign and export — with clear errors,
- signing that only ever comes from GitHub Secrets, never from files,
  chat, or the repository.

## How it works

```
push to main (or Run workflow)
  └─ GitHub spins up a macOS 26 runner (Apple Silicon, Xcode 26.x)
       ├─ 1. validate: build + unit tests on the iOS Simulator, unsigned
       ├─ 2. archive:  xcodebuild archive, CODE_SIGNING_ALLOWED=NO
       ├─ 3a. unsigned IPA: zip the .app into Payload/ → BooneApp-unsigned.ipa
       └─ 3b. signed IPA (only if ALL signing secrets are set):
              temp keychain + .p12 + provisioning profile
              → xcodebuild -exportArchive → BooneApp-signed.ipa
  └─ both IPAs uploaded as workflow artifacts, downloadable from the run
```

The **unsigned IPA** is the default output. It is not installable as-is —
you re-sign it yourself on your iPhone with your own signing (that's the
point: Boone never holds your certificates). The **signed IPA** is produced
only when you have configured the signing secrets in the repo.

## Requirements

| Need | Notes |
| --- | --- |
| GitHub account + this repo | Public repo = free macOS minutes |
| Source code of the app | **This system works from source.** See Limitations |
| Apple Developer Program ($99/yr) | Only for *signed* distribution / App Store. Not needed for unsigned builds or simulator validation |
| Your own signing (certificate + provisioning profile) | Only for the signed path; stored as GitHub Secrets, never in the repo |

No Mac. No paid CI service. No secrets in chat.

## Quick start

1. Push this repo to GitHub (see the push instructions the maintainer
   gives you — this foundation is delivered locally first, for review).
2. Open the **Actions** tab → **iOS Build** → **Run workflow**.
   - `app`: `boone` (the reference app; see `apps/registry.json`)
   - `build_unsigned`: `true`
   - `build_signed`: `false` unless signing secrets are set.
3. Wait for the run. Download the artifact:
   - `BooneApp-unsigned.ipa` — re-sign it yourself, then install.
   - `BooneApp-signed.ipa` — only if signing secrets were configured.

Every push to `main` and every pull request also runs the **validate**
job (simulator build + unit tests, no signing, no secrets).

## Adding your own app

See [`docs/ADD-NEW-APP.md`](docs/ADD-NEW-APP.md). Short version:

```bash
./scripts/add-app.sh MyCoolApp com.example.mycoolapp
```

That scaffolds `apps/mycoolapp/` (source skeleton + `build.json`) and
registers the app in `apps/registry.json`. Then add its Xcode project
(or point `build.json` at an existing one), push, and run the workflow
with `app: mycoolapp`. The reference app keeps building untouched.

## Adding signing secrets (signed IPA)

See [`docs/SIGNING.md`](docs/SIGNING.md). Short version — in the repo go
to **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Value |
| --- | --- |
| `CERT_P12_BASE64` | `base64 -i YourDistribution.p12` (your distribution certificate **with its private key**, exported as .p12) |
| `CERT_PASSWORD` | The password you set when exporting the .p12 |
| `PROVISIONING_PROFILE_BASE64` | `base64 -i YourProfile.mobileprovision` |
| `TEAM_ID` | Your Apple Developer Team ID |
| `BUNDLE_ID` | The app's bundle ID, e.g. `com.boone.app` |
| `PROFILE_NAME` | (optional) The provisioning profile's name as shown in Apple Developer — defaults to the profile's own name |

Rules that are enforced by the scripts, not just asked nicely:

- Secrets are read **only** inside the runner job, decoded into
  `$RUNNER_TEMP`, and deleted when the job ends. The runner is
  destroyed after the job, so nothing persists.
- If any secret is missing or empty, the signed job is **skipped with
  a clear message** — it never fails halfway through with a cryptic
  `base64` or keychain error.
- Never paste a certificate, password or token in chat, in an issue,
  or in a file. If one ever leaks, revoke it in Apple Developer and
  rotate it.

## Project layout

```
BooneApp/                    SwiftUI reference app (MVVM)
  BooneApp.swift             @main entry
  Models/                    AppItem, BuildJob
  Services/                  AppCatalogService, BuildService
  ViewModels/                AppListViewModel, BuildsViewModel
  Views/                     ContentView, AppListView, AppDetailView,
                             BuildsView, SettingsView
  Resources/Assets.xcassets  App icon + accent colour
BooneApp.xcodeproj/          Xcode project (iOS 17+, Swift 6)
BooneAppTests/               XCTest unit tests
apps/                        Registry of every app this system builds
  registry.json              { slug, name, bundle id, project, scheme }
  <slug>/build.json          Per-app build configuration
.github/workflows/
  ios-build.yml              validate → archive → unsigned/signed IPA
scripts/
  select-xcode.sh            Pick newest Xcode 26.x on the runner
  build-ipa.sh               Archive + export (unsigned and signed)
  setup-signing.sh           Temp keychain + .p12 + profile (secrets only)
  add-app.sh                 Scaffold a new app
config/
  ExportOptions-unsigned.plist   Template (unsigned path uses Payload zip)
  ExportOptions-signed.plist     Template (__PLACEHOLDER__ values only)
docs/
  ARCHITECTURE.md            Design, decisions, and why
  ADD-NEW-APP.md             Adding a second, third, … app
  SIGNING.md                 Signing, step by step
RESEARCH.md                  Sources for every 2026 claim in this README
```

## The reference app — what it actually does

`BooneApp` is a real, working SwiftUI app, not a "Hello, World":

- **Apps tab** — a catalogue of apps in the system (from
  `AppCatalogService`), with search, sorting, favourites persisted in
  `UserDefaults`, and a detail screen per app showing its build status.
- **Builds tab** — a list of build jobs with status (queued / running /
  succeeded / failed), durations, and a simulated refresh.
- **Settings tab** — build configuration, signing status, and the
  limitations of the system, shown in-app so the user can see them.
- MVVM throughout: views own no data loading; view models own state;
  services own data. Unit tests cover the view models and models.

It exists to prove the pipeline end-to-end and to be copied: a new app
starts from this structure, not from an empty project.

## Limitations — read before you plan around this

1. **Closed-source App Store apps cannot be rebuilt 1:1 from an IPA.**
   An IPA contains a compiled, encrypted binary, not source code.
   Decompilation gives reconstructed code without original names,
   comments or SwiftUI structure. This system builds apps **from
   source** — open-source apps, your own apps, or a new app written to
   match an existing app's behaviour.
2. **An unsigned IPA does not install on its own.** It must be
   re-signed with a certificate + provisioning profile (yours, on your
   iPhone) before installing.
3. **No Mac = no Simulator interaction.** The pipeline builds and
   *runs unit tests* on the simulator, but you cannot click around in
   the Simulator GUI. A rented cloud Mac is the only way to get a
   full interactive macOS desktop.
4. **Apple's rules move.** Xcode 26 / iOS 26 SDK is mandatory for App
   Store Connect since 28 Apr 2026; Apple has announced the iOS 27 SDK
   from April 2027. This repo pins Xcode 26 by major version and prints
   the exact version in every log, so the bump is a one-line change —
   but someone still has to make it. See `RESEARCH.md`.
5. **Builds are not free on private repos.** Public repos get free
   macOS minutes; private repos consume included minutes at 10× the
   Linux rate. Keep this repo public, or budget accordingly.

## Validation status

Validated on Linux (this machine) — see the validation report the
maintainer will attach when pushing:

- YAML syntax, plist XML validity, `project.pbxproj` structure,
  shell scripts (`bash -n`), no-secrets scan — all checked locally.
- **Not validated here: the Mac build itself.** `xcodebuild` does not
  exist on Linux. The first GitHub Actions run is the first real Mac
  build, and its log is the evidence. Nothing in this repo claims a
  Mac build has succeeded until that run is green.

## Licence

No licence file is included in this foundation. The maintainer should
add one (e.g. MIT) before publishing, if they want the code to be
reusable by others. Until then, all rights are reserved by the author.
