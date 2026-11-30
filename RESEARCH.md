# Research — Building iOS apps on GitHub Actions without a Mac (2026)

Researched 2026-11-30. All claims below were checked against the sources
listed; where sources disagree (e.g. exact Xcode patch version on a runner
image), the workflow pins the *major* version and discovers the exact
installed version at runtime instead of hard-coding a patch version.

## 1. The hard constraint

Xcode runs only on macOS. There is no supported cross-platform path that
produces a signed `.ipa`. The build therefore has to happen on a Mac
somewhere; GitHub Actions rents that Mac per job, and you never own it.

- "An iOS archive is produced by Xcode, Apple publishes Xcode for macOS
  only … and no supported cross-platform path produces a signed `.ipa`,
  so the job that builds one has to land on a macOS runner."
  — https://www.warpbuild.com/answers/can-github-actions-build-ios-apps-without-a-mac
- The same three tools decide the platform: `xcodebuild` (build/archive),
  `xcrun simctl` (simulator), `codesign` / `notarytool` (signing). All ship
  inside Xcode and the macOS command-line tools.
  — same source.

## 2. Xcode 26 / iOS 26 SDK is mandatory for App Store Connect

- Apple: "Since April 28, 2026, Apps uploaded to App Store Connect must be
  built with Xcode 26 or later using an SDK for iOS 26, iPadOS 26, tvOS 26,
  visionOS 26, or watchOS 26."
  — https://developer.apple.com/news/upcoming-requirements/?id=04282026a
- The same requirement is restated by Apple in its SDK minimum-requirements
  page and by multiple 2026 guides:
  — https://9to5mac.com/2026/02/03/apple-to-update-minimum-sdk-requirements-for-all-app-store-submissions/
  — https://expo.dev/blog/app-store-connect-minimum-sdk-26
- **Future warning (do not ignore):** Apple has announced that from
  April 2027 builds must use the iOS 27 SDK or later and target iOS 15 or
  later. This foundation therefore selects Xcode by *major* version
  (26.x) and prints the exact version in every build log, so the bump to
  27 is a one-line change in `scripts/select-xcode.sh` and the workflow,
  not a redesign.
  — https://www.macobserver.com/news/app-store-ios-13-minimum-target/
- This requirement applies to the **SDK used to build**, not the iOS
  version users must run. Our deployment target is iOS 17.0, which is
  above Apple's current minimum target (iOS 13 since 9 Sep 2026).

## 3. Runner labels — pin the OS, discover the Xcode

- `macos-latest` currently points at the macOS 26 arm64 image, but the
  alias moves. GitHub keeps at most two macOS versions generally
  available and retires the oldest when a new one arrives, so pin a
  version label for reproducible builds.
  — https://appforshare.io/blog/github-actions-ios-build-testflight
- GitHub made the macOS 26 image generally available on 26 Feb 2026:
  `macos-26` (standard arm64), `macos-26-intel`, `macos-26-large`,
  `macos-26-xlarge`. Standard arm64 is a 3-core M1-class machine, 7 GB RAM.
  — https://www.itechguides.com/macos-26-is-now-generally-available-for-github-hosted-runners/
- The image's *default* Xcode is not always the one you want (e.g. the
  macos-15 image defaulted to Xcode 16.4 while Xcode 26.x sat next to
  it). Select the version explicitly as the first step after checkout:
  `sudo xcode-select -s /Applications/Xcode_26.3.app` — but the exact
  patch version changes as GitHub updates images, so check the image
  readme in `actions/runner-images` when a selected version disappears.
  — https://appforshare.io/blog/github-actions-ios-build-testflight
- **Decision in this repo:** the workflow runs on `macos-26` (pinned)
  and `scripts/select-xcode.sh` picks the newest installed
  `Xcode_26.*.app` at runtime, failing loudly with a listing of the
  installed versions if no Xcode 26 is present. No patch version is
  hard-coded anywhere.

## 4. Cost — public repo is free

- "Standard GitHub hosted runners are free for public repositories. On
  private repositories, macOS jobs use your included minutes at 10 times
  the rate of Linux jobs, so a 15 minute iOS build takes 150 minutes from
  the monthly allowance."
  — https://appforshare.io/blog/github-actions-ios-build-testflight
- Standard macOS runner: $0.062/min in private repos; larger arm64
  $0.102/min (GitHub pricing, reviewed Aug 2026).
  — https://www.itechguides.com/macos-26-is-now-generally-available-for-github-hosted-runners/
- This repo is public, so the default path costs £0 / $0 in GitHub
  minutes. No paid service is required by default. (Apple's own
  $99/year Developer Program is still required for *signed* App Store /
  ad-hoc distribution; it is not a cost of this build system.)

## 5. The two-command archive/export pipeline

- "Producing a distributable `.ipa` in CI takes two `xcodebuild`
  commands: `xcodebuild archive` writes the `.xcarchive`, then
  `xcodebuild -exportArchive` with an `ExportOptions.plist` writes the
  signed IPA."
  — https://figment.so/blog/mac-ipa-archive-export-ci
- `xcodebuild -exportArchive` reads the archive plus an
  `ExportOptions.plist`, applies the requested distribution method,
  re-signs where needed, and writes a `.ipa` (Apple TN2339).
  — same source.

## 6. Unsigned builds — the correct incantation

Archive without signing, then sign once at export (or not at all):

```
xcodebuild -project MyApp.xcodeproj -scheme MyApp -configuration Release \
  -destination 'generic/platform=iOS' \
  -archivePath build/MyApp.xcarchive \
  CODE_SIGNING_ALLOWED=NO \
  CURRENT_PROJECT_VERSION=4242
```

- "Only step 1 works without an Apple account. That is useful: it is a
  real compile check you can run on every pull request."
  — https://codezup.com/deploying-ios-apps-on-cloud-platforms/
- `CURRENT_PROJECT_VERSION` on the command line overrides the project's
  value, so CI never has to edit the project file to set a build number.
  — same source.
- Archive with `CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO
  CODE_SIGN_IDENTITY=""`, then sign once at export — this also stops CI
  from silently creating development certificates via
  `-allowProvisioningUpdates`.
  — https://practicaldev-herokuapp-com.global.ssl.fastly.net/macbuildcloud/why-your-ci-keeps-creating-ios-certificates-and-how-to-stop-it-278e

### Unsigned IPA: use the Payload zip, not -exportArchive

`-exportArchive` is designed to (re-)sign. For a genuinely unsigned
IPA the reliable, documented-by-practice method is to zip the `.app`
from the unsigned archive into a `Payload/` folder:

```
mkdir -p Payload && cp -r build/App.xcarchive/Products/Applications/App.app Payload/
zip -r App-unsigned.ipa Payload
```

This repo's `scripts/build-ipa.sh` does exactly that for the unsigned
path, and uses `-exportArchive` only for the signed path. The unsigned
IPA installs only after the user re-signs it (e.g. on their iPhone with
their own signing, as Aro does) — it is *not* installable as-is, and
this repo never claims otherwise.

## 7. Signed builds — secrets only, never files

- Export the Apple Distribution certificate as a `.p12` with a
  password, download the provisioning profile, store both as secrets
  (base64 encoded). The job creates a temporary keychain, imports the
  certificate, copies the profile into
  `~/Library/MobileDevice/Provisioning Profiles`, and sets
  `CODE_SIGN_STYLE=Manual`, the signing identity and the profile name.
  — https://appforshare.io/blog/github-actions-ios-build-testflight
- "Code signing an iOS build on GitHub Actions means putting three
  things on a macOS runner that starts without any of them: a
  distribution certificate with its private key, a matching provisioning
  profile, and an unlocked keychain that `codesign` can read without an
  interactive prompt. … letting the ephemeral runner destroy all of it
  when the job ends."
  — https://www.warpbuild.com/guides/ios-code-signing-github-actions
- Failure modes to guard against (same source): keychain missing/locked
  or imported without a partition list (`errSecInternalComponent`,
  "User interaction is not allowed"); provisioning profile mismatch
  (bundle ID / team / capabilities / certificate); expired
  certificates; **secrets scoped to the wrong environment** — GitHub
  resolves an empty secret to an empty string rather than failing, so
  the first visible error arrives several steps later when
  `base64 --decode` writes a zero-byte file.
  — https://www.warpbuild.com/guides/ios-code-signing-github-actions
- **Decision in this repo:** `scripts/setup-signing.sh` validates every
  secret is non-empty *before* decoding, validates the decoded files
  are non-empty, uses a random keychain password from `openssl rand`,
  creates the keychain under `$RUNNER_TEMP` (or `mktemp -d` locally),
  imports with `-T /usr/bin/codesign`, sets the key partition list, and
  deletes decoded material on exit via a trap. The workflow only runs
  the signed job when *all* signing secrets are present; otherwise it
  skips it with a clear message instead of failing obscurely. Fork
  pull requests receive no secrets, so signing is gated to
  `push` / `workflow_dispatch` on the main repo, never `pull_request`
  from forks.

## 8. ExportOptions.plist

- "Export is driven by a plist. … `xcodebuild -help` is the
  authoritative check" for valid keys, because the list changes
  between Xcode versions.
  — https://figment.so/blog/mac-ipa-archive-export-ci and
  https://codezup.com/deploying-ios-apps-on-cloud-platforms/
- `ExportOptions.plist` is plain text and can be written on any OS.
  Key fields: `method` (`development` / `ad-hoc` /
  `app-store-connect`), `teamID`, `signingStyle` (`manual`),
  `provisioningProfiles` (bundle ID → profile *name*, not filename).
  — https://practicaldev-herokuapp-com.global.ssl.fastly.net/macbuildcloud/why-your-ci-keeps-creating-ios-certificates-and-how-to-stop-it-278e
- This repo ships *templates* (`config/ExportOptions-*.plist`) with
  `__PLACEHOLDER__` values. The signed build generates the real plist
  at runtime from secrets; a filled-in plist is never committed.

## 9. What this system deliberately does NOT do

- It does not rebuild a closed-source App Store app from its IPA.
  An IPA contains a compiled, FairPlay-encrypted binary, not source
  code. Decompilation yields reconstructed code without original names,
  comments or SwiftUI structure. This system works **from source**.
  See `README.md` → Limitations.
- It does not upload to TestFlight / App Store Connect by default.
  That needs an App Store Connect API key (`.p8` + key ID + issuer ID)
  and is a one-step addition in the workflow once the user wants it;
  the signed IPA artifact is the handoff point.
- It does not use fastlane by default. fastlane (`gym`/`pilot`) wraps
  the same two `xcodebuild` commands; keeping the raw commands in
  `scripts/build-ipa.sh` makes the pipeline readable, debuggable and
  free of a Ruby/Bundler dependency. fastlane can be layered on later
  without changing the project.

## 10. Sources consulted (2026-11-30)

1. https://developer.apple.com/news/upcoming-requirements/?id=04282026a
2. https://appforshare.io/blog/github-actions-ios-build-testflight
3. https://figment.so/blog/mac-ipa-archive-export-ci
4. https://codezup.com/deploying-ios-apps-on-cloud-platforms/
5. https://www.warpbuild.com/answers/can-github-actions-build-ios-apps-without-a-mac
6. https://www.warpbuild.com/guides/ios-code-signing-github-actions
7. https://practicaldev-herokuapp-com.global.ssl.fastly.net/macbuildcloud/why-your-ci-keeps-creating-ios-certificates-and-how-to-stop-it-278e
8. https://www.itechguides.com/macos-26-is-now-generally-available-for-github-hosted-runners/
9. https://capgo.app/blog/comparing-ci-cd-platforms-for-ios-apps/
10. https://9to5mac.com/2026/02/03/apple-to-update-minimum-sdk-requirements-for-all-app-store-submissions/
11. https://expo.dev/blog/app-store-connect-minimum-sdk-26
12. https://www.macobserver.com/news/app-store-ios-13-minimum-target/

## Sources added for the engine and operations work

| Claim | Source |
| --- | --- |
| Workflow syntax, `needs` and job outputs | https://docs.github.com/en/actions/using-workflows/workflow-syntax-for-github-actions |
| Artifact download/upload and retention | https://docs.github.com/en/actions/using-workflows/storing-workflow-data-as-artifacts |
| Actions minutes and concurrency limits | https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-actions/about-billing-for-github-actions |
| Godot download and export templates | https://godotengine.org/download/macos/ |
| Flutter iOS builds without code signing | https://docs.flutter.dev/deployment/ios |
| Unity licensing in CI (GameCI) | https://game.ci/docs/github/activation |
| Unreal source access requires Epic account linkage | https://www.unrealengine.com/en-US/ue-on-github |

Rows marked "unverified" elsewhere in this file remain unverified by a run; a
URL is not evidence that a build works.
