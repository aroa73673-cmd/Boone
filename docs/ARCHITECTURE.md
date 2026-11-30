# Architecture

## The problem this solves

Aro has an iPhone, no Mac, and wants to modify iOS apps/games, build
IPAs, and sign them himself. Xcode runs only on macOS, so the build has
to happen on a Mac somewhere. This repo makes that Mac a disposable
GitHub Actions runner, and makes the whole pipeline repeatable for any
app — not a one-off script for one app.

## Design principles

1. **Source in, IPA out.** The system builds from source code. It
   does not pretend to rebuild closed-source App Store apps from an
   IPA (impossible to do faithfully — see README → Limitations).
2. **No Mac owned, no paid CI by default.** Public repo → free
   GitHub macOS minutes. The only unavoidable Apple cost is the
   $99/year Developer Program, and only for signed distribution.
3. **Unsigned is the default.** Every build produces an unsigned IPA
   without any account or secret. Signing is an opt-in second path.
4. **Secrets never touch the repo.** Certificates and profiles live
   only as GitHub Secrets, are decoded into `$RUNNER_TEMP` inside the
   job, and are deleted when the job ends. The runner is destroyed
   after the job anyway.
5. **Fail loudly, early, with the fix in the message.** A missing
   secret, a missing Xcode, or an unregistered app stops the job with
   a named error and a pointer to the doc that fixes it — never a
   cryptic failure ten steps later.
6. **Pin the platform, discover the patch version.** `macos-26` is
   pinned; the exact Xcode 26.x is discovered at runtime by
   `scripts/select-xcode.sh`. GitHub changes installed patch versions
   without notice; hard-coding `Xcode_26.3.app` would break silently.

## Components

```
apps/registry.json          <- the single source of truth for "which apps exist"
  apps/<slug>/build.json    <- per-app build configuration
BooneApp/ + BooneApp.xcodeproj
                            <- reference app (the pattern every app copies)
.github/workflows/ios-build.yml
                            <- validate -> archive -> unsigned/signed IPA
scripts/
  select-xcode.sh           <- newest Xcode 26.x, or a loud failure
  setup-signing.sh          <- temp keychain + .p12 + profile, secrets only
  build-ipa.sh              <- archive + export (unsigned Payload zip /
                               signed -exportArchive)
  add-app.sh                <- scaffold + register a new app
config/ExportOptions-*.plist
                            <- templates only; real plist is generated at build time
```

## Data flow

```
push / workflow_dispatch (app slug)
  → validate job:  resolve app from registry
                    → xcodebuild build (Simulator, unsigned)
                    → xcodebuild test  (Simulator, unsigned)
  → build-ipa job: resolve app from registry
                    → check signing secrets (presence only, no decoding)
                    → if signed requested: setup-signing.sh
                    → build-ipa.sh --unsigned  → build/<Scheme>-unsigned.ipa
                    → build-ipa.sh --signed    → build/export/*.ipa
                    → upload-artifact (30-day retention)
```

The two jobs are separate on purpose: validation runs on every pull
request (including forks, which get no secrets), while the archive job
runs only on push to `main` and manual dispatch.

## Why not fastlane?

fastlane's `gym`/`pilot` wrap the same two `xcodebuild` commands.
Keeping the raw commands in `scripts/build-ipa.sh` makes the pipeline
readable without Ruby/Bundler, debuggable from the log alone, and free
of a third-party dependency. fastlane can be layered on later without
changing the project, the registry, or the signing model.

## Why not Xcode Cloud?

Xcode Cloud gives 25 free compute hours/month with the Developer
Program, but it must be configured from inside Xcode — which needs a
Mac at least once. That defeats the purpose for a user with no Mac.
See `RESEARCH.md` §9.

## Why a registry instead of one workflow per app?

One workflow, many apps. Adding an app means adding a registry entry
and a project — never editing the workflow, never duplicating YAML.
The workflow resolves the app slug at runtime, so a broken second app
cannot break the first app's build: each run builds exactly one app.

## Decisions log

| Decision | Why | Revisit when |
| --- | --- | --- |
| `macos-26` pinned | Reproducible; `macos-latest` moves | GitHub retires macos-26 |
| Xcode 26.x discovered at runtime | Patch versions change without notice | Xcode 27 becomes mandatory (Apr 2027) |
| Unsigned IPA via Payload zip | `-exportArchive` is designed to sign | A future Xcode changes archive layout |
| Manual signing only in CI | Automatic signing + `-allowProvisioningUpdates` silently creates certificates | Team adopts fastlane match |
| No TestFlight upload by default | Needs an App Store Connect API key; the signed IPA is the handoff point | User wants TestFlight |
| Deployment target iOS 17.0 | Above Apple's minimum (iOS 13); Swift 6 + modern SwiftUI | User needs older devices |
| Swift 6, MVVM, ObservableObject | Modern, testable, familiar | — |

## Threat model (short)

- A leaked secret in this repo would be public (the repo is public).
  Mitigations: `.gitignore` blocks `.p12` / `.mobileprovision` /
  keys; the workflow never prints secrets; `setup-signing.sh`
  deletes decoded material; the runner is ephemeral.
- A malicious pull request cannot steal signing secrets: the signed
  job does not run on `pull_request`, and fork PRs receive no secrets.
- The unsigned IPA is not a trust boundary: anyone can build it, and
  it cannot install without re-signing.
