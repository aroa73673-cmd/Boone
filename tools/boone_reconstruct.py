#!/usr/bin/env python3
"""boone_reconstruct - clean-room SwiftUI project generator.

This tool does **not** recover the original application's source code. It reads
metadata from an IPA (or a design spec) and writes a *new* SwiftUI project that
reproduces the observable structure: the app's name, its bundle identifier, its
screens and its navigation. Every generated file is marked as newly written, and
the generated README says so plainly.

What it generates:
  *   A complete Xcode project (``project.pbxproj``) with one app target.
  *   SwiftUI sources: app entry point, navigation, screens, components, theme.
  *   An ``Info.plist`` and an asset catalogue.
  *   ``project.yml`` for XcodeGen, for teams that prefer a generator.
  *   ``RECONSTRUCTION.md`` listing what was observed and what was written.

Usage:
    python3 tools/boone_reconstruct.py --spec spec.json --out ./Generated
    python3 tools/boone_reconstruct.py --from-report report.json --out ./Generated
    python3 tools/boone_reconstruct.py --validate ./Generated

Exit codes: 0 success, 2 bad input, 3 validation failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

TOOL_VERSION = "1.0.0"


# ---------------------------------------------------------------------------
# Spec
# ---------------------------------------------------------------------------


@dataclass
class Screen:
    name: str
    title: str = ""
    summary: str = ""
    items: List[str] = field(default_factory=list)


@dataclass
class Spec:
    app_name: str = "GeneratedApp"
    bundle_id: str = "com.example.generated"
    display_name: str = ""
    minimum_ios: str = "16.0"
    accent_color: str = "#3B82F6"
    screens: List[Screen] = field(default_factory=list)
    observed: Dict[str, Any] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)

    @property
    def module(self) -> str:
        """A Swift-safe module/type name."""
        cleaned = re.sub(r"[^A-Za-z0-9_]", "", self.app_name)
        if not cleaned or cleaned[0].isdigit():
            cleaned = "App" + cleaned
        return cleaned

    @property
    def display(self) -> str:
        return self.display_name or self.app_name


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "", value) or "App"


# These values are written unquoted into project.pbxproj and project.yml, so
# anything outside a strict alphabet could corrupt or inject into the project.
BUNDLE_ID_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$")
MIN_IOS_RE = re.compile(r"^[0-9]{1,2}(\.[0-9]{1,2}){0,2}$")
ACCENT_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
DEFAULT_BUNDLE_ID = "com.example.reconstructed"
DEFAULT_MINIMUM_IOS = "16.0"


def _checked(value: str, pattern: "re.Pattern[str]", label: str) -> str:
    if not pattern.match(value) or len(value) > 155:
        raise ValueError("%s %r is not valid" % (label, value))
    return value


def spec_from_dict(data: Dict[str, Any]) -> Spec:
    screens = []
    for entry in data.get("screens", []) or []:
        if isinstance(entry, str):
            screens.append(Screen(name=_slug(entry), title=entry))
        elif isinstance(entry, dict):
            screens.append(
                Screen(
                    name=_slug(str(entry.get("name", "Screen"))),
                    title=str(entry.get("title", entry.get("name", "Screen"))),
                    summary=str(entry.get("summary", "")),
                    items=[str(item) for item in entry.get("items", []) or []],
                )
            )
    spec = Spec(
        app_name=str(data.get("app_name", "GeneratedApp")),
        bundle_id=_checked(str(data.get("bundle_id", "com.example.generated")), BUNDLE_ID_RE, "bundle_id"),
        display_name=str(data.get("display_name", "")),
        minimum_ios=_checked(str(data.get("minimum_ios", "16.0")), MIN_IOS_RE, "minimum_ios"),
        accent_color=_checked(str(data.get("accent_color", "#3B82F6")), ACCENT_RE, "accent_color"),
        screens=screens,
        observed=dict(data.get("observed", {}) or {}),
        notes=[str(item) for item in data.get("notes", []) or []],
    )
    if not spec.screens:
        spec.screens = [Screen(name="Home", title="Home", summary="Start screen")]
    # Two screen names that differ only by case or punctuation produce the same
    # Swift file on a case-insensitive volume, silently dropping one screen.
    seen: Dict[str, str] = {}
    for screen in spec.screens:
        key = screen.name.casefold()
        if key in seen:
            raise ValueError(
                "screen name %r collides with %r" % (screen.name, seen[key])
            )
        seen[key] = screen.name
    return spec


def spec_from_report(report: Dict[str, Any]) -> Spec:
    """Derive a spec from a boone_analyzer report."""
    app = report.get("app", {}) or {}
    name = _slug(str(app.get("bundle_name") or app.get("display_name") or "ReconstructedApp"))
    notes = ["Screen structure was not observable in the IPA; a single Home screen was generated."]
    # The report describes an arbitrary, untrusted IPA. A value that is not a
    # well-formed identifier is replaced with a placeholder rather than written
    # into the project, and the replacement is recorded.
    bundle_id = str(app.get("bundle_id") or DEFAULT_BUNDLE_ID)
    if not BUNDLE_ID_RE.match(bundle_id) or len(bundle_id) > 155:
        notes.append("The observed bundle identifier was not well-formed; %s was used instead." % DEFAULT_BUNDLE_ID)
        bundle_id = DEFAULT_BUNDLE_ID
    minimum = str(app.get("minimum_version") or DEFAULT_MINIMUM_IOS)
    if not MIN_IOS_RE.match(minimum):
        notes.append("The observed minimum iOS version was not well-formed; %s was used instead." % DEFAULT_MINIMUM_IOS)
        minimum = DEFAULT_MINIMUM_IOS
    return Spec(
        app_name=name,
        bundle_id=bundle_id,
        display_name=str(app.get("display_name") or app.get("bundle_name") or name),
        minimum_ios=minimum,
        screens=[Screen(name="Home", title="Home", summary="Reconstructed entry screen")],
        observed={
            "bundle_id": app.get("bundle_id"),
            "version": app.get("version"),
            "minimum_ios": app.get("minimum_version"),
            "executable": app.get("executable"),
            "url_schemes": app.get("url_schemes", []),
        },
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Swift generation
# ---------------------------------------------------------------------------


def _swift_string(value: str) -> str:
    """A Swift string literal that cannot break out of the literal.

    Newlines, tabs and control characters are escaped rather than written raw:
    a raw newline turns one literal into two lines of malformed source (or lets
    text from an untrusted report inject code), and a raw NUL truncates the
    file for some readers.
    """
    pieces = []
    for character in value:
        if character == "\\":
            pieces.append("\\\\")
        elif character == '"':
            pieces.append('\\"')
        elif character == "\n":
            pieces.append("\\n")
        elif character == "\r":
            pieces.append("\\r")
        elif character == "\t":
            pieces.append("\\t")
        elif ord(character) < 0x20 or ord(character) == 0x7F:
            pieces.append("\\u{%X}" % ord(character))
        else:
            pieces.append(character)
    return '"' + "".join(pieces) + '"'


def _yaml_string(value: str) -> str:
    """A double-quoted YAML scalar. JSON strings are valid YAML 1.2 scalars,
    and json.dumps escapes newlines and quotes instead of letting them break
    the document."""
    return json.dumps(value)


def _theme_swift(spec: Spec) -> str:
    return f"""// Generated by boone_reconstruct {TOOL_VERSION}. Newly written code, not recovered source.
import SwiftUI

enum Theme {{
    static let accent = Color(hex: {_swift_string(spec.accent_color)})
    static let cornerRadius: CGFloat = 16
    static let spacing: CGFloat = 16
}}

extension Color {{
    init(hex: String) {{
        let cleaned = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        var value: UInt64 = 0
        Scanner(string: cleaned).scanHexInt64(&value)
        let red = Double((value >> 16) & 0xFF) / 255.0
        let green = Double((value >> 8) & 0xFF) / 255.0
        let blue = Double(value & 0xFF) / 255.0
        self.init(red: red, green: green, blue: blue)
    }}
}}
"""


def _components_swift() -> str:
    return f"""// Generated by boone_reconstruct {TOOL_VERSION}. Newly written code, not recovered source.
import SwiftUI

struct SectionCard<Content: View>: View {{
    let title: String
    @ViewBuilder var content: Content

    var body: some View {{
        VStack(alignment: .leading, spacing: 12) {{
            Text(title)
                .font(.headline)
            content
        }}
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(Theme.spacing)
        .background(.thinMaterial)
        .clipShape(RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous))
    }}
}}

struct EmptyStateView: View {{
    let title: String
    let message: String

    var body: some View {{
        VStack(spacing: 8) {{
            Image(systemName: "square.stack.3d.up.slash")
                .font(.largeTitle)
                .foregroundStyle(.secondary)
            Text(title).font(.headline)
            Text(message)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }}
        .padding(Theme.spacing)
    }}
}}
"""


def _screen_swift(screen: Screen) -> str:
    items = "\n".join(
        "                Label(%s, systemImage: \"circle\")" % _swift_string(item)
        for item in screen.items
    )
    body_items = (
        "            SectionCard(title: %s) {\n                VStack(alignment: .leading, spacing: 8) {\n%s\n                }\n            }\n"
        % (_swift_string("Contents"), items)
        if items
        else "            EmptyStateView(title: %s, message: %s)\n"
        % (_swift_string("Nothing to show"), _swift_string(screen.summary or "This screen has no recorded content."))
    )
    return f"""// Generated by boone_reconstruct {TOOL_VERSION}. Newly written code, not recovered source.
import SwiftUI

struct {screen.name}Screen: View {{
    var body: some View {{
        ScrollView {{
            VStack(alignment: .leading, spacing: Theme.spacing) {{
{body_items}            }}
            .padding(Theme.spacing)
        }}
        .navigationTitle({_swift_string(screen.title or screen.name)})
        .navigationBarTitleDisplayMode(.large)
    }}
}}
"""


def _root_swift(spec: Spec) -> str:
    links = "\n".join(
        "                NavigationLink(%s) { %sScreen() }"
        % (_swift_string(screen.title or screen.name), screen.name)
        for screen in spec.screens
    )
    return f"""// Generated by boone_reconstruct {TOOL_VERSION}. Newly written code, not recovered source.
import SwiftUI

struct RootView: View {{
    var body: some View {{
        NavigationStack {{
            List {{
{links}
            }}
            .navigationTitle({_swift_string(spec.display)})
        }}
        .tint(Theme.accent)
    }}
}}
"""


def _app_swift(spec: Spec) -> str:
    return f"""// Generated by boone_reconstruct {TOOL_VERSION}. Newly written code, not recovered source.
import SwiftUI

@main
struct {spec.module}App: App {{
    var body: some Scene {{
        WindowGroup {{
            RootView()
        }}
    }}
}}
"""


def _info_plist(spec: Spec) -> bytes:
    payload = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": spec.display,
        "CFBundleExecutable": "$(EXECUTABLE_NAME)",
        "CFBundleIdentifier": "$(PRODUCT_BUNDLE_IDENTIFIER)",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "$(PRODUCT_NAME)",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSRequiresIPhoneOS": True,
        "UILaunchScreen": {},
        "UISupportedInterfaceOrientations": [
            "UIInterfaceOrientationPortrait",
            "UIInterfaceOrientationLandscapeLeft",
            "UIInterfaceOrientationLandscapeRight",
        ],
        "MinimumOSVersion": spec.minimum_ios,
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def _assets() -> Dict[str, str]:
    return {
        "Assets.xcassets/Contents.json": '{\n  "info" : {\n    "author" : "xcode",\n    "version" : 1\n  }\n}\n',
        "Assets.xcassets/AppIcon.appiconset/Contents.json": (
            '{\n  "images" : [\n    {\n      "idiom" : "universal",\n'
            '      "platform" : "ios",\n      "size" : "1024x1024"\n    }\n  ],\n'
            '  "info" : {\n    "author" : "xcode",\n    "version" : 1\n  }\n}\n'
        ),
        "Assets.xcassets/AccentColor.colorset/Contents.json": (
            '{\n  "colors" : [\n    {\n      "idiom" : "universal"\n    }\n  ],\n'
            '  "info" : {\n    "author" : "xcode",\n    "version" : 1\n  }\n}\n'
        ),
    }


def swift_files(spec: Spec) -> Dict[str, str]:
    files = {
        "App.swift": _app_swift(spec),
        "RootView.swift": _root_swift(spec),
        "Theme.swift": _theme_swift(spec),
        "Components.swift": _components_swift(),
    }
    for screen in spec.screens:
        target = "Screens/%sScreen.swift" % screen.name
        if target.casefold() in {name.casefold() for name in files}:
            raise ValueError("screen file %s would overwrite another generated file" % target)
        files[target] = _screen_swift(screen)
    return files


# ---------------------------------------------------------------------------
# Xcode project
# ---------------------------------------------------------------------------


def _oid(*parts: str) -> str:
    digest = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:24].upper()


def project_yml(spec: Spec) -> str:
    return f"""name: {spec.module}
options:
  bundleIdPrefix: {spec.bundle_id.rsplit('.', 1)[0] if '.' in spec.bundle_id else 'com.example'}
  deploymentTarget:
    iOS: "{spec.minimum_ios}"
targets:
  {spec.module}:
    type: application
    platform: iOS
    sources:
      - path: {spec.module}
    info:
      path: {spec.module}/Info.plist
      properties:
        CFBundleDisplayName: {_yaml_string(spec.display)}
        UILaunchScreen: {{}}
    settings:
      base:
        PRODUCT_BUNDLE_IDENTIFIER: {spec.bundle_id}
        TARGETED_DEVICE_FAMILY: "1,2"
        ASSETCATALOG_COMPILER_APPICON_NAME: AppIcon
        SWIFT_VERSION: "5.0"
"""


def pbxproj(spec: Spec, files: Sequence[str]) -> str:
    module = spec.module
    project_id = _oid("project")
    target_id = _oid("target")
    product_id = _oid("product")
    main_group = _oid("group", "main")
    source_group = _oid("group", "source")
    products_group = _oid("group", "products")
    sources_phase = _oid("phase", "sources")
    frameworks_phase = _oid("phase", "frameworks")
    resources_phase = _oid("phase", "resources")
    project_config_list = _oid("configlist", "project")
    target_config_list = _oid("configlist", "target")
    project_debug = _oid("config", "project", "debug")
    project_release = _oid("config", "project", "release")
    target_debug = _oid("config", "target", "debug")
    target_release = _oid("config", "target", "release")

    file_refs: List[str] = []
    build_files: List[str] = []
    file_ref_lines: List[str] = []
    build_file_lines: List[str] = []

    for relative in files:
        ref_id = _oid("fileref", relative)
        build_id = _oid("buildfile", relative)
        file_refs.append(ref_id)
        build_files.append(build_id)
        file_ref_lines.append(
            '\t\t%s /* %s */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; '
            'path = "%s"; sourceTree = "<group>"; };' % (ref_id, relative, relative)
        )
        build_file_lines.append(
            "\t\t%s /* %s in Sources */ = {isa = PBXBuildFile; fileRef = %s /* %s */; };"
            % (build_id, relative, ref_id, relative)
        )

    info_ref = _oid("fileref", "Info.plist")
    assets_ref = _oid("fileref", "Assets.xcassets")
    file_refs.extend([info_ref, assets_ref])
    file_ref_lines.append(
        '\t\t%s /* Info.plist */ = {isa = PBXFileReference; lastKnownFileType = text.plist.xml; '
        'path = Info.plist; sourceTree = "<group>"; };' % info_ref
    )
    file_ref_lines.append(
        '\t\t%s /* Assets.xcassets */ = {isa = PBXFileReference; lastKnownFileType = folder.assetcatalog; '
        'path = Assets.xcassets; sourceTree = "<group>"; };' % assets_ref
    )
    assets_build = _oid("buildfile", "Assets.xcassets")
    build_file_lines.append(
        "\t\t%s /* Assets.xcassets in Resources */ = {isa = PBXBuildFile; fileRef = %s /* Assets.xcassets */; };"
        % (assets_build, assets_ref)
    )

    source_children = ",\n".join(
        "\t\t\t\t%s /* %s */" % (_oid("fileref", name), name) for name in files
    )
    source_children += ",\n\t\t\t\t%s /* Info.plist */,\n\t\t\t\t%s /* Assets.xcassets */" % (
        info_ref,
        assets_ref,
    )
    source_build_children = ",\n".join(
        "\t\t\t\t%s /* %s in Sources */" % (_oid("buildfile", name), name) for name in files
    )

    return """// !$*UTF8*$!
{
	archiveVersion = 1;
	classes = {
	};
	objectVersion = 56;
	objects = {

/* Begin PBXBuildFile section */
%(build_files)s
		%(assets_build)s /* Assets.xcassets in Resources */ = {isa = PBXBuildFile; fileRef = %(assets_ref)s /* Assets.xcassets */; };
/* End PBXBuildFile section */

/* Begin PBXFileReference section */
%(file_refs)s
		%(product_id)s /* %(module)s.app */ = {isa = PBXFileReference; explicitFileType = wrapper.application; includeInIndex = 0; path = %(module)s.app; sourceTree = BUILT_PRODUCTS_DIR; };
/* End PBXFileReference section */

/* Begin PBXFrameworksBuildPhase section */
		%(frameworks_phase)s /* Frameworks */ = {
			isa = PBXFrameworksBuildPhase;
			buildActionMask = 2147483647;
			files = (
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
/* End PBXFrameworksBuildPhase section */

/* Begin PBXGroup section */
		%(main_group)s = {
			isa = PBXGroup;
			children = (
				%(source_group)s /* %(module)s */,
				%(products_group)s /* Products */,
			);
			sourceTree = "<group>";
		};
		%(source_group)s /* %(module)s */ = {
			isa = PBXGroup;
			children = (
%(source_children)s
			);
			path = %(module)s;
			sourceTree = "<group>";
		};
		%(products_group)s /* Products */ = {
			isa = PBXGroup;
			children = (
				%(product_id)s /* %(module)s.app */,
			);
			name = Products;
			sourceTree = "<group>";
		};
/* End PBXGroup section */

/* Begin PBXNativeTarget section */
		%(target_id)s /* %(module)s */ = {
			isa = PBXNativeTarget;
			buildConfigurationList = %(target_config_list)s /* Build configuration list for PBXNativeTarget "%(module)s" */;
			buildPhases = (
				%(sources_phase)s /* Sources */,
				%(frameworks_phase)s /* Frameworks */,
				%(resources_phase)s /* Resources */,
			);
			buildRules = (
			);
			dependencies = (
			);
			name = %(module)s;
			productName = %(module)s;
			productReference = %(product_id)s /* %(module)s.app */;
			productType = "com.apple.product-type.application";
		};
/* End PBXNativeTarget section */

/* Begin PBXProject section */
		%(project_id)s /* Project object */ = {
			isa = PBXProject;
			attributes = {
				BuildIndependentTargetsInParallel = 1;
				LastSwiftUpdateCheck = 1500;
				LastUpgradeCheck = 1500;
				TargetAttributes = {
					%(target_id)s = {
						CreatedOnToolsVersion = 15.0;
					};
				};
			};
			buildConfigurationList = %(project_config_list)s /* Build configuration list for PBXProject "%(module)s" */;
			compatibilityVersion = "Xcode 14.0";
			developmentRegion = en;
			hasScannedForEncodings = 0;
			knownRegions = (
				en,
				Base,
			);
			mainGroup = %(main_group)s;
			productRefGroup = %(products_group)s /* Products */;
			projectDirPath = "";
			projectRoot = "";
			targets = (
				%(target_id)s /* %(module)s */,
			);
		};
/* End PBXProject section */

/* Begin PBXResourcesBuildPhase section */
		%(resources_phase)s /* Resources */ = {
			isa = PBXResourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
				%(assets_build)s /* Assets.xcassets in Resources */,
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
/* End PBXResourcesBuildPhase section */

/* Begin PBXSourcesBuildPhase section */
		%(sources_phase)s /* Sources */ = {
			isa = PBXSourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
%(source_build_children)s
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
/* End PBXSourcesBuildPhase section */

/* Begin XCBuildConfiguration section */
		%(project_debug)s /* Debug */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				ALWAYS_SEARCH_USER_PATHS = NO;
				CLANG_ENABLE_MODULES = YES;
				ENABLE_STRICT_OBJC_MSGSEND = YES;
				IPHONEOS_DEPLOYMENT_TARGET = %(minimum_ios)s;
				SDKROOT = iphoneos;
				SWIFT_OPTIMIZATION_LEVEL = "-Onone";
				SWIFT_VERSION = 5.0;
				TARGETED_DEVICE_FAMILY = "1,2";
			};
			name = Debug;
		};
		%(project_release)s /* Release */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				ALWAYS_SEARCH_USER_PATHS = NO;
				CLANG_ENABLE_MODULES = YES;
				ENABLE_STRICT_OBJC_MSGSEND = YES;
				IPHONEOS_DEPLOYMENT_TARGET = %(minimum_ios)s;
				SDKROOT = iphoneos;
				SWIFT_COMPILATION_MODE = wholemodule;
				SWIFT_OPTIMIZATION_LEVEL = "-O";
				SWIFT_VERSION = 5.0;
				TARGETED_DEVICE_FAMILY = "1,2";
			};
			name = Release;
		};
		%(target_debug)s /* Debug */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon;
				CODE_SIGN_STYLE = Automatic;
				CURRENT_PROJECT_VERSION = 1;
				ENABLE_PREVIEWS = YES;
				GENERATE_INFOPLIST_FILE = NO;
				INFOPLIST_FILE = "%(module)s/Info.plist";
				MARKETING_VERSION = 1.0;
				PRODUCT_BUNDLE_IDENTIFIER = %(bundle_id)s;
				PRODUCT_NAME = "$(TARGET_NAME)";
				SWIFT_EMIT_LOC_STRINGS = YES;
				SWIFT_VERSION = 5.0;
			};
			name = Debug;
		};
		%(target_release)s /* Release */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon;
				CODE_SIGN_STYLE = Automatic;
				CURRENT_PROJECT_VERSION = 1;
				ENABLE_PREVIEWS = YES;
				GENERATE_INFOPLIST_FILE = NO;
				INFOPLIST_FILE = "%(module)s/Info.plist";
				MARKETING_VERSION = 1.0;
				PRODUCT_BUNDLE_IDENTIFIER = %(bundle_id)s;
				PRODUCT_NAME = "$(TARGET_NAME)";
				SWIFT_EMIT_LOC_STRINGS = YES;
				SWIFT_VERSION = 5.0;
			};
			name = Release;
		};
/* End XCBuildConfiguration section */

/* Begin XCConfigurationList section */
		%(project_config_list)s /* Build configuration list for PBXProject "%(module)s" */ = {
			isa = XCConfigurationList;
			buildConfigurations = (
				%(project_debug)s /* Debug */,
				%(project_release)s /* Release */,
			);
			defaultConfigurationIsVisible = 0;
			defaultConfigurationName = Release;
		};
		%(target_config_list)s /* Build configuration list for PBXNativeTarget "%(module)s" */ = {
			isa = XCConfigurationList;
			buildConfigurations = (
				%(target_debug)s /* Debug */,
				%(target_release)s /* Release */,
			);
			defaultConfigurationIsVisible = 0;
			defaultConfigurationName = Release;
		};
/* End XCConfigurationList section */
	};
	rootObject = %(project_id)s /* Project object */;
}
""" % {
        "build_files": "\n".join(build_file_lines),
        "assets_build": assets_build,
        "assets_ref": assets_ref,
        "file_refs": "\n".join(file_ref_lines),
        "product_id": product_id,
        "module": module,
        "frameworks_phase": frameworks_phase,
        "main_group": main_group,
        "source_group": source_group,
        "products_group": products_group,
        "source_children": source_children,
        "target_id": target_id,
        "target_config_list": target_config_list,
        "sources_phase": sources_phase,
        "resources_phase": resources_phase,
        "project_id": project_id,
        "project_config_list": project_config_list,
        "source_build_children": source_build_children,
        "project_debug": project_debug,
        "project_release": project_release,
        "target_debug": target_debug,
        "target_release": target_release,
        "minimum_ios": spec.minimum_ios,
        "bundle_id": spec.bundle_id,
    }


# ---------------------------------------------------------------------------
# Generation and validation
# ---------------------------------------------------------------------------


def _reconstruction_md(spec: Spec) -> str:
    observed = (
        "\n".join("- %s: %s" % (key, value) for key, value in spec.observed.items() if value)
        or "- No metadata was supplied."
    )
    notes = "\n".join("- %s" % note for note in spec.notes) or "- None."
    return f"""# {spec.display} - reconstruction notes

Generated by `boone_reconstruct` {TOOL_VERSION}.

## What this is

This is a **new** SwiftUI project. It is not the original application's source
code, and the original source was not recovered. The generator reproduces the
observable structure (name, bundle identifier, screens, navigation) and writes
fresh, readable SwiftUI code.

## Observed metadata

{observed}

## Newly written by this generator

- Xcode project (`{spec.module}.xcodeproj/project.pbxproj`) with one app target.
- `App.swift`, `RootView.swift`, `Theme.swift`, `Components.swift`.
- {len(spec.screens)} screen file(s) under `Screens/`.
- `Info.plist` and an asset catalogue.

## Notes and limitations

{notes}

## Building

```sh
xcodebuild -project {spec.module}.xcodeproj -scheme {spec.module} \\
  -configuration Debug -destination 'generic/platform=iOS Simulator' build
```

Signing requires your own certificate and provisioning profile. An unsigned
simulator build needs neither.
"""


def _scheme(spec: Spec, target_id: str) -> str:
    """A shared scheme so `xcodebuild -scheme` works without opening Xcode."""
    reference = (
        '            <BuildableReference\n'
        '               BuildableIdentifier="primary"\n'
        '               BlueprintIdentifier="%s"\n'
        '               BuildableName="%s.app"\n'
        '               BlueprintName="%s"\n'
        '               ReferencedContainer="container:%s.xcodeproj">\n'
        '            </BuildableReference>\n' % (target_id, spec.module, spec.module, spec.module)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Scheme LastUpgradeVersion="1600" version="1.7">\n'
        '   <BuildAction parallelizeBuildables="YES" buildImplicitDependencies="YES">\n'
        '      <BuildActionEntries>\n'
        '         <BuildActionEntry buildForTesting="YES" buildForRunning="YES" '
        'buildForProfiling="YES" buildForArchiving="YES" buildForAnalyzing="YES">\n'
        + reference +
        '         </BuildActionEntry>\n'
        '      </BuildActionEntries>\n'
        '   </BuildAction>\n'
        '   <TestAction buildConfiguration="Debug" '
        'selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" '
        'selectedLauncherIdentifier="Xcode.DebuggerFoundation.Launcher.LLDB" '
        'shouldUseLaunchSchemeArgsEnv="YES">\n'
        '      <Testables/>\n'
        '   </TestAction>\n'
        '   <LaunchAction buildConfiguration="Debug" '
        'selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" '
        'selectedLauncherIdentifier="Xcode.DebuggerFoundation.Launcher.LLDB" '
        'launchStyle="0" useCustomWorkingDirectory="NO" '
        'ignoresPersistentStateOnLaunch="NO" debugDocumentVersioning="YES" '
        'debugServiceExtension="internal" allowLocationSimulation="YES">\n'
        '      <BuildableProductRunnable runnableDebuggingMode="0">\n'
        + reference +
        '      </BuildableProductRunnable>\n'
        '   </LaunchAction>\n'
        '   <ProfileAction buildConfiguration="Release" shouldUseLaunchSchemeArgsEnv="YES" '
        'savedToolIdentifier="" useCustomWorkingDirectory="NO" '
        'debugDocumentVersioning="YES">\n'
        '   </ProfileAction>\n'
        '   <AnalyzeAction buildConfiguration="Debug"/>\n'
        '   <ArchiveAction buildConfiguration="Release" revealArchiveInOrganizer="YES"/>\n'
        '</Scheme>\n'
    )


def generate(spec: Spec, out_dir: str) -> Dict[str, Any]:
    """Write the generated project and return a manifest."""
    module = spec.module
    project_dir = os.path.join(out_dir, module)
    sources = swift_files(spec)
    written: List[str] = []

    def write(relative: str, content: str | bytes) -> None:
        target = os.path.join(project_dir, relative)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        with open(target, mode) as handle:
            handle.write(content)
        written.append(os.path.join(module, relative))

    for relative, content in sources.items():
        write(relative, content)
    write("Info.plist", _info_plist(spec))
    for relative, content in _assets().items():
        write(relative, content)

    relative_sources = list(sources.keys())
    project_path = os.path.join(out_dir, "%s.xcodeproj" % module)
    os.makedirs(project_path, exist_ok=True)
    with open(os.path.join(project_path, "project.pbxproj"), "w") as handle:
        handle.write(pbxproj(spec, relative_sources))
    written.append("%s.xcodeproj/project.pbxproj" % module)

    # A shared scheme makes the project buildable from CI without Xcode ever
    # opening it (xcodebuild otherwise guesses autocreated schemes).
    scheme_dir = os.path.join(project_path, "xcshareddata", "xcschemes")
    os.makedirs(scheme_dir, exist_ok=True)
    with open(os.path.join(scheme_dir, module + ".xcscheme"), "w") as handle:
        handle.write(_scheme(spec, _oid("target")))
    written.append("%s.xcodeproj/xcshareddata/xcschemes/%s.xcscheme" % (module, module))

    with open(os.path.join(out_dir, "project.yml"), "w") as handle:
        handle.write(project_yml(spec))
    written.append("project.yml")

    with open(os.path.join(out_dir, "RECONSTRUCTION.md"), "w") as handle:
        handle.write(_reconstruction_md(spec))
    written.append("RECONSTRUCTION.md")

    return {
        "tool": "boone_reconstruct",
        "version": TOOL_VERSION,
        "module": module,
        "bundle_id": spec.bundle_id,
        "minimum_ios": spec.minimum_ios,
        "screens": [screen.name for screen in spec.screens],
        "files": written,
        "disclaimer": "Newly generated code. The original source was not recovered.",
    }


def _case_collisions(out_dir: str) -> List[str]:
    """Two paths that differ only by case are one file on a macOS volume."""
    problems: List[str] = []
    seen: Dict[str, str] = {}
    for root, directories, files in os.walk(out_dir):
        for name in directories + files:
            relative = os.path.relpath(os.path.join(root, name), out_dir)
            key = relative.casefold()
            if key in seen:
                problems.append(
                    "filename collision: %s and %s" % (seen[key], relative)
                )
            else:
                seen[key] = relative
    return problems


def validate_project(out_dir: str) -> List[str]:
    """Return a list of problems; empty means the project looks structurally valid."""
    problems: List[str] = []
    projects = [name for name in os.listdir(out_dir) if name.endswith(".xcodeproj")]
    if not projects:
        return ["no .xcodeproj directory found in %s" % out_dir]
    project_dir = os.path.join(out_dir, projects[0])
    pbx = os.path.join(project_dir, "project.pbxproj")
    if not os.path.isfile(pbx):
        return ["project.pbxproj is missing"]
    with open(pbx, encoding="utf-8") as handle:
        text = handle.read()

    if text.count("{") != text.count("}"):
        problems.append("project.pbxproj has unbalanced braces")
    for marker in ("PBXProject", "PBXNativeTarget", "PBXSourcesBuildPhase", "rootObject"):
        if marker not in text:
            problems.append("project.pbxproj is missing %s" % marker)

    problems.extend(_case_collisions(out_dir))

    identifiers = re.findall(r"PRODUCT_BUNDLE_IDENTIFIER = ([^;]*);", text)
    if not identifiers:
        problems.append("project.pbxproj sets no PRODUCT_BUNDLE_IDENTIFIER")
    for value in identifiers:
        if not BUNDLE_ID_RE.match(value.strip()) or len(value.strip()) > 155:
            problems.append("project.pbxproj has an invalid bundle identifier: %r" % value)

    module = projects[0][: -len(".xcodeproj")]
    scheme = os.path.join(project_dir, "xcshareddata", "xcschemes", module + ".xcscheme")
    if not os.path.isfile(scheme):
        problems.append("shared scheme %s.xcscheme is missing" % module)
    else:
        try:
            scheme_root = ET.parse(scheme).getroot()
        except ET.ParseError as error:
            problems.append("shared scheme does not parse: %s" % error)
        else:
            if scheme_root.tag != "Scheme":
                problems.append("shared scheme root is not <Scheme>")
            if not scheme_root.findall(".//BuildableReference"):
                problems.append("shared scheme has no BuildableReference")

    source_root = os.path.join(out_dir, module)
    if not os.path.isdir(source_root):
        problems.append("source directory %s is missing" % module)
        return problems

    swift_files_found = []
    for root, _dirs, files in os.walk(source_root):
        for name in files:
            if name.endswith(".swift"):
                swift_files_found.append(os.path.relpath(os.path.join(root, name), source_root))
    if not swift_files_found:
        problems.append("no Swift files were generated")
    for relative in swift_files_found:
        if relative not in text:
            problems.append("Swift file %s is not referenced by project.pbxproj" % relative)
    # The reverse direction matters too: a project that still lists a deleted
    # file fails to compile, so validation must catch it here rather than on CI.
    for relative in sorted(set(re.findall(r'path = "([^"]+\.swift)"', text))):
        if relative not in swift_files_found:
            problems.append(
                "Swift file %s is referenced by project.pbxproj but missing on disk" % relative
            )

    info = os.path.join(source_root, "Info.plist")
    if not os.path.isfile(info):
        problems.append("Info.plist is missing")
    else:
        try:
            with open(info, "rb") as handle:
                plist = plistlib.loads(handle.read())
        except Exception as error:  # noqa: BLE001 - report the parse failure
            problems.append("Info.plist does not parse: %s" % error)
        else:
            identifier = plist.get("CFBundleIdentifier") if isinstance(plist, dict) else None
            if not identifier:
                problems.append("Info.plist is missing CFBundleIdentifier")
            elif identifier != "$(PRODUCT_BUNDLE_IDENTIFIER)":
                problems.append(
                    "Info.plist CFBundleIdentifier is not $(PRODUCT_BUNDLE_IDENTIFIER): %r"
                    % identifier
                )

    for relative in swift_files_found:
        path = os.path.join(source_root, relative)
        with open(path, encoding="utf-8") as handle:
            body = handle.read()
        if body.count("{") != body.count("}"):
            problems.append("%s has unbalanced braces" % relative)
        if "TODO" in body:
            problems.append("%s contains a TODO marker" % relative)

    return problems


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="boone_reconstruct", description=__doc__)
    parser.add_argument("--spec", help="JSON design spec")
    parser.add_argument("--from-report", help="boone_analyzer JSON report")
    parser.add_argument("--out", help="output directory")
    parser.add_argument("--validate", help="validate an existing generated project")
    args = parser.parse_args(argv)

    if args.validate:
        problems = validate_project(args.validate)
        if problems:
            for problem in problems:
                print("PROBLEM: %s" % problem)
            return 3
        print("OK: generated project is structurally valid")
        return 0

    if not args.out:
        print("error: --out is required when generating", file=sys.stderr)
        return 2

    if args.spec:
        try:
            with open(args.spec, encoding="utf-8") as handle:
                data = json.loads(handle.read())
        except (OSError, json.JSONDecodeError) as error:
            print("error: cannot read spec: %s" % error, file=sys.stderr)
            return 2
        spec = spec_from_dict(data)
    elif args.from_report:
        try:
            with open(args.from_report, encoding="utf-8") as handle:
                data = json.loads(handle.read())
        except (OSError, json.JSONDecodeError) as error:
            print("error: cannot read report: %s" % error, file=sys.stderr)
            return 2
        spec = spec_from_report(data)
    else:
        print("error: pass --spec or --from-report", file=sys.stderr)
        return 2

    manifest = generate(spec, args.out)
    problems = validate_project(args.out)
    if problems:
        for problem in problems:
            print("PROBLEM: %s" % problem, file=sys.stderr)
        return 3
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
