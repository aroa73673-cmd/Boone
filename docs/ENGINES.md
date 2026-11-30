# Engines and build types

Every app in `apps/registry.json` declares a `build_type`. This is what the
system actually supports, as of the current commit. "Implemented" means the
code exists and its guards are tested; "proven" means a run produced an IPA.

| `build_type` | State | Evidence |
| --- | --- | --- |
| `xcode` | **Proven** | Run #14 built `BooneApp-unsigned.ipa` |
| `spm` | Implemented, unproven | Detection + build path exist; no fixture run yet |
| `cocoapods` | Implemented, unproven | Needs a `Podfile` and the generated workspace |
| `flutter` | Implemented, unproven | `scripts/lanes/flutter.sh`; no fixture run yet |
| `godot` | Implemented, unproven | `scripts/lanes/godot.sh`; no fixture run yet |
| `unity` | **Experimental — expect refusal** | `scripts/lanes/unity.sh --check`; build path refuses |
| `unreal` | **Dropped** | See below |

A row moves to "proven" only when a run has produced an IPA **and** a
provenance manifest, and the run ID is recorded in `docs/VALIDATION.md`.

## Adding an app for another engine

1. `./scripts/add-app.sh` (or edit `apps/registry.json`) with the right
   `build_type`, `toolchain.engine_version` and, for Godot,
   `toolchain.export_preset`.
2. `./scripts/fetch-source.sh --app <slug>` — detection now checks the
   evidence that type needs (`project.godot` + a named preset,
   `ProjectVersion.txt` matching the engine version, `pubspec.yaml` +
   `ios/Runner.xcworkspace`, `Podfile` with `platform :ios`).
3. `./scripts/preflight.sh --app <slug>` — refuses an unsupported type early.
4. `./scripts/lanes/<engine>.sh --app <slug> --check`, then a real run.

## Godot

`lanes/godot.sh` downloads the pinned editor and export templates into
`build/tools/godot`, imports headlessly, exports the iOS Xcode project and
packages it with `build-ipa.sh`. It needs the export templates for the exact
editor version; a mismatch fails loudly. Godot is not preinstalled on GitHub
runners, so the download is part of the lane.

## Flutter

`lanes/flutter.sh` installs the pinned SDK into `build/tools/flutter-<version>`,
runs `flutter pub get` and `flutter build ios --release --no-codesign`, then
packages `Runner.app` through `build-ipa.sh --skip-archive`. Flutter is not
preinstalled on the macOS images.

## Unity — experimental, do not ship on it

Two hard requirements make Unity different from the others:

- **Licensing.** A Unity build needs an activated licence. `UNITY_LICENSE`,
  `UNITY_EMAIL` and `UNITY_PASSWORD` must be present, and activation needs
  Unity's licensing client, which this repository does not vendor.
- **Disk.** The editor (~10 GB after install) plus the iOS module plus a
  project import is the risk the specification calls the deciding experiment.
  `lanes/unity.sh --check` measures free disk and refuses below 25 GB.

`install.sh`-style automation is deliberately absent: pretending to install
Unity would produce green logs and no IPA. The registry also requires
`"unity_licence_confirmed": true` before an active Unity app passes
validation, and preflight warns that the lane is experimental.

## Unreal — dropped (D3)

Unreal Engine source access requires an Epic-linked GitHub account and EULA
acceptance, and a source build does not fit a 14 GB standard runner. The
registry refuses `build_type: "unreal"` for active apps, `resolve-app.py`
refuses it, `preflight.sh` fails on it, and `fetch-source.sh` can fetch a
`.uproject` repo for inspection only while saying the build will refuse.

There is no code path that claims an Unreal build works. Pursuing it would
change the cost model (paid runner) and require account linkage, which this
project does not do.
