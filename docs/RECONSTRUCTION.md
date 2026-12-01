# Clean-room SwiftUI reconstruction

`tools/boone_reconstruct.py` writes a **new** SwiftUI project from a
description. It does not decompile anything and it never had the original
source, so it cannot recover it. That sentence is printed in every generated
`RECONSTRUCTION.md` and returned in every manifest.

```sh
python3 tools/boone_reconstruct.py --spec examples/reconstruction-spec.json --out build/Generated
python3 tools/boone_reconstruct.py --validate build/Generated
python3 tools/boone_reconstruct.py --from-report report.json --out build/FromReport
```

Exit code `0` on success, `2` when the spec is missing or unreadable, `1` when
validation finds a problem.

## What is generated

```
GeneratedApp/
  App.swift, RootView.swift, Theme.swift, Components.swift
  Screens/HomeScreen.swift, DetailScreen.swift, SettingsScreen.swift
  Info.plist
  Assets.xcassets/{Contents.json,AppIcon.appiconset,AccentColor.colorset}
GeneratedApp.xcodeproj/
  project.pbxproj
  xcshareddata/xcschemes/GeneratedApp.xcscheme
project.yml
RECONSTRUCTION.md
```

* **Deployment target** comes from the spec (`minimum_ios`, default `16.0`).
* **Project file** is written directly, not templated from a stub: objects are
  numbered with deterministic 24-hex identifiers derived from stable seeds, so
  two runs over the same spec produce byte-identical output.
* **Shared scheme** is emitted so `xcodebuild -scheme` works on CI without a
  human opening Xcode once.
* **Navigation** is a `NavigationStack` with a typed route enum; each screen is
  a separate file.
* **Components** are real, reusable views (`Card`, `PrimaryButton`,
  `EmptyState`) with a `Theme` built from the spec's accent colour.
* Assets are text-only catalogues with no copied artwork. Supplying your own
  authorised images is a documented, separate step — the generator will not
  invent app icons.

## Validation

`validate_project()` is what the CLI's `--validate` and the server call. It
checks that:

* the `.xcodeproj` and `project.pbxproj` exist and contain `PBXProject`,
  `PBXNativeTarget`, `PBXSourcesBuildPhase` and `rootObject`;
* every `.swift` file on disk is referenced in the project file;
* every `.swift` file the project file references still exists on disk;
* braces balance in the project file and in every Swift file;
* no generated file contains a `TODO`;
* `Info.plist` parses as a plist, carries `CFBundleIdentifier` as
  `$(PRODUCT_BUNDLE_IDENTIFIER)`, and `project.pbxproj` sets a non-empty,
  well-formed `PRODUCT_BUNDLE_IDENTIFIER`;
* the shared scheme exists, parses as XML, and references the app target;
* no two generated paths collide case-insensitively (macOS treats `Foo.swift`
  and `foo.swift` as one file).

Text from a spec or an untrusted report is escaped before it is written: a
display name, screen title or item containing a newline, quote or backslash
becomes an escaped Swift string literal (and a JSON-quoted YAML scalar), so it
cannot break out of the literal or the project file.

Problems are returned as a list of human-readable strings; an empty list means
the project is structurally valid. **Structurally valid is not the same as
compiled.** Compilation is proven separately by
`.github/workflows/generated-project.yml`, which generates the example, runs
`xcodebuild build` for the iOS simulator with code signing disabled and uploads
the project as an artifact.

## Compiling it

```sh
cd build/Generated
xcodebuild build -project GeneratedApp.xcodeproj -scheme GeneratedApp \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO
```

An unsigned simulator build needs no certificate. Installing on a physical
iPhone needs your own signing identity and a provisioning profile that lists the
device — an unsigned IPA cannot be installed on a device.

## Honesty rules

* Observed metadata from the analyzer is listed under "Observed metadata".
* Everything the generator wrote is listed under "Newly written by this
  generator".
* The manifest disclaimer is fixed text: *"Newly generated code. The original
  source was not recovered."*

`tests/test_reconstruct.py` asserts the disclaimer, the absence of `TODO`s,
balanced braces, that every Swift file is referenced, that a tampered project
fails validation, and that a hostile app name cannot escape the output directory.

## Input validation

`bundle_id`, `minimum_ios` and `accent_color` are written unquoted into
`project.pbxproj` and `project.yml`, so `spec_from_dict` rejects anything outside
a strict alphabet (reverse-DNS bundle id, `16` / `16.0` / `16.0.1`, `#RRGGBB`)
with a `ValueError` (HTTP 400 from the Control Centre). `spec_from_report`
reads an arbitrary, untrusted IPA: a malformed observed value is replaced with a
placeholder and the replacement is recorded in the spec's notes.
