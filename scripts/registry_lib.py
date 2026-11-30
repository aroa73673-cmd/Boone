"""Shared registry reading, normalising and resolution for Boone.

The registry exists in two shapes:

  v2 (flat):   {"slug": ..., "source_mode": ..., "project": ..., "scheme": ...}
  v3 (nested): {"slug": ..., "source": {...}, "toolchain": {...}, "identity": {...}}

Everything downstream reads the flat view produced by ``normalise``, so a v2
entry keeps working unchanged while new apps use v3. Nothing here writes: the
registry is the single source of truth and is only ever read.
"""

import json
import os
import re

BUILD_TYPES = ("xcode", "spm", "cocoapods", "flutter", "godot", "unity", "unreal")
ALLOWED_RUNNERS = ("macos-26", "macos-26-intel", "macos-15", "macos-15-intel")
EXPORT_METHODS = ("ad-hoc", "development", "app-store-connect", "enterprise")
STATUSES = ("registered", "active", "blocked", "archived")
LICENCE_STATUSES = ("verified", "pending-review", "rejected")

ALLOWED_LICENCES = (
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "ISC",
    "MPL-2.0",
    "Unlicense",
    "0BSD",
    "Zlib",
)

# The only commands a registry entry may ask the pipeline to run. A free-form
# command field would turn the registry into arbitrary code execution.
DEPENDENCY_PREFIXES = (
    "pod install",
    "bundle exec pod install",
    "swift package resolve",
    "flutter pub get",
    "xcodebuild -resolvePackageDependencies",
    "carthage bootstrap",
)

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
BUNDLE_ID_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9_-]+)+$")
PATCH_RE = re.compile(r"^[0-9]{3}-[a-z0-9][a-z0-9._-]*\.patch$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.ipa$")

# Apple has required iOS 13+ as the App Store Connect deployment target since
# 2026-09-09. A lower floor builds but cannot be distributed.
MIN_IOS_FLOOR = 13.0

UNREAL_MESSAGE = (
    "build_type 'unreal' is not supported. Unreal Engine source requires an "
    "Epic-linked GitHub account and EULA acceptance, and a source build does "
    "not fit a standard 14 GB runner. This system will not bypass that "
    "requirement. See docs/ENGINES.md#unreal."
)


class RegistryError(Exception):
    """A registry problem that must stop the build, with an actionable message."""


def load(path="apps/registry.json"):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def apps(registry):
    value = registry.get("apps")
    return value if isinstance(value, list) else []


def find(registry, slug):
    return next((app for app in apps(registry) if app.get("slug") == slug), None)


def slugs(registry):
    return sorted(app.get("slug", "") for app in apps(registry))


def all_slugs_are_active(registry):
    return {app.get("slug") for app in apps(registry) if app.get("status") == "active"}


def normalise(app):
    """Flatten a v2 or v3 entry. Missing keys become empty strings, never raise."""
    nested = any(key in app for key in ("source", "toolchain", "identity"))
    if nested:
        source = app.get("source") or {}
        toolchain = app.get("toolchain") or {}
        identity = app.get("identity") or {}
        output = app.get("output") or {}
        signing = app.get("signing") or {}
        return {
            "schema": "v3",
            "slug": app.get("slug", ""),
            "name": app.get("name", ""),
            "status": app.get("status", ""),
            "build_type": app.get("build_type", "xcode"),
            "source_mode": source.get("mode") or "local",
            "source_url": source.get("url", ""),
            "source_ref": source.get("ref", ""),
            "source_ref_type": source.get("ref_type", ""),
            "licence": source.get("licence", ""),
            "licence_status": source.get("licence_status", ""),
            "licence_sha256": source.get("licence_sha256", ""),
            "runner": toolchain.get("runner", "macos-26"),
            "xcode_major": toolchain.get("xcode_major", "26"),
            "engine_version": toolchain.get("engine_version", ""),
            "project": toolchain.get("project") or "",
            "workspace": toolchain.get("workspace") or "",
            "scheme": toolchain.get("scheme") or "",
            "configuration": toolchain.get("configuration") or "Release",
            "min_ios": toolchain.get("min_ios", ""),
            "dependency_install": toolchain.get("dependency_install", ""),
            "export_preset": toolchain.get("export_preset", ""),
            "bundle_id": identity.get("bundle_id") or app.get("bundle_id") or "",
            "bundle_id_original": identity.get("bundle_id_original") or "",
            "entitlements": identity.get("entitlements", ""),
            "ipa_name": output.get("ipa_name", ""),
            "signing_mode": signing.get("mode") or "unsigned",
            "export_method": signing.get("export_method") or "ad-hoc",
            "secret_set": signing.get("secret_set", ""),
            "patches": app.get("patches") or [],
            "build_settings": app.get("build_settings") or {},
            "permitted_overrides": app.get("permitted_overrides") or [],
            "unity_licence_confirmed": bool(app.get("unity_licence_confirmed", False)),
        }

    return {
        "schema": "v2",
        "slug": app.get("slug", ""),
        "name": app.get("name", ""),
        "status": app.get("status", ""),
        "build_type": "xcode",
        "source_mode": app.get("source_mode") or "local",
        "source_url": app.get("source_url", ""),
        "source_ref": app.get("source_ref", ""),
        "source_ref_type": "",
        "licence": app.get("source_licence", ""),
        "licence_status": "",
        "licence_sha256": "",
        "runner": "macos-26",
        "xcode_major": "26",
        "engine_version": "",
        "project": app.get("project") or "",
        "workspace": "",
        "scheme": app.get("scheme") or "",
        "configuration": "Release",
        "min_ios": (app.get("build_settings") or {}).get("IPHONEOS_DEPLOYMENT_TARGET", ""),
        "dependency_install": "",
        "export_preset": "",
        "bundle_id": app.get("bundle_id") or "",
        "bundle_id_original": "",
        "entitlements": "",
        "ipa_name": "",
        "signing_mode": "unsigned",
        "export_method": app.get("export_method") or "ad-hoc",
        "secret_set": "",
        "patches": app.get("patches") or [],
        "build_settings": app.get("build_settings") or {},
        "permitted_overrides": app.get("permitted_overrides") or [],
        "unity_licence_confirmed": False,
    }


def resolve(registry, slug):
    """Resolve one app for a build, or raise RegistryError with the fix.

    Returns the flat view. ``ipa_name`` is derived from the scheme for v2
    entries (which have no output block) so callers never special-case them.
    """
    app = find(registry, slug)
    if app is None:
        known = ", ".join(slugs(registry)) or "(none registered)"
        raise RegistryError(
            "app '%s' is not in apps/registry.json. Registered apps: %s. "
            "Add one with ./scripts/add-app.sh (see docs/ADD-NEW-APP.md)."
            % (slug, known)
        )

    view = normalise(app)

    if view["status"] != "active":
        raise RegistryError(
            "app '%s' has status '%s'; only 'active' apps build. Set "
            'status to "active" in apps/registry.json once the project and '
            "source are in place (docs/ADD-NEW-APP.md)."
            % (slug, view["status"] or "missing")
        )

    if view["build_type"] not in BUILD_TYPES:
        raise RegistryError(
            "app '%s' has unknown build_type '%s'. Expected one of: %s."
            % (slug, view["build_type"], ", ".join(BUILD_TYPES))
        )

    if view["build_type"] == "unreal":
        raise RegistryError(UNREAL_MESSAGE)

    if view["runner"] not in ALLOWED_RUNNERS:
        raise RegistryError(
            "app '%s' requests runner '%s'. Allowed labels: %s. Never use "
            "macos-latest (it moves) or a -large/-xlarge label (charged even "
            "on public repositories)."
            % (slug, view["runner"], ", ".join(ALLOWED_RUNNERS))
        )

    if not view["bundle_id"]:
        raise RegistryError(
            "app '%s' has no bundle identifier. Set identity.bundle_id "
            "(v3) or bundle_id (v2) in apps/registry.json." % slug
        )

    if not BUNDLE_ID_RE.match(view["bundle_id"]):
        raise RegistryError(
            "app '%s' has bundle_id '%s', which is not a reverse-DNS "
            "identifier (for example com.example.myapp)." % (slug, view["bundle_id"])
        )

    if not view["scheme"]:
        raise RegistryError(
            "app '%s' has no toolchain.scheme. Set the Xcode scheme to build." % slug
        )

    build_type = view["build_type"]
    if build_type in ("xcode", "spm") and not (view["project"] or view["workspace"]):
        raise RegistryError(
            "app '%s' is build_type '%s' but has neither toolchain.project nor "
            "toolchain.workspace." % (slug, build_type)
        )
    if build_type in ("cocoapods", "flutter") and not view["workspace"]:
        raise RegistryError(
            "app '%s' is build_type '%s' and needs toolchain.workspace (the "
            ".xcworkspace that CocoaPods/Flutter generate)." % (slug, build_type)
        )
    if build_type in ("godot", "unity") and not view["engine_version"]:
        raise RegistryError(
            "app '%s' is build_type '%s' and needs toolchain.engine_version "
            "(the exact editor version, e.g. 4.5 or 2022.3.62f1)."
            % (slug, build_type)
        )
    if build_type == "godot" and not view["export_preset"]:
        raise RegistryError(
            "app '%s' is build_type 'godot' and needs toolchain.export_preset "
            "(the iOS preset name committed in export_presets.cfg)." % slug
        )

    if not view["ipa_name"]:
        view["ipa_name"] = "%s-unsigned.ipa" % view["scheme"]

    if not FILENAME_RE.match(view["ipa_name"]):
        raise RegistryError(
            "app '%s' has output.ipa_name '%s'; expected a bare *.ipa "
            "filename with no path separators." % (slug, view["ipa_name"])
        )

    return view


def validate(registry, apps_dir="apps"):
    """Return a list of human-readable problems; empty means the registry is valid.

    ``apps_dir`` is scanned for drift (a directory with no registry entry).
    Pass None to validate the payload alone, which is what tests want.
    """
    problems = []

    version = registry.get("version")
    if version not in (2, 3):
        problems.append("version must be 2 or 3 (found %r)" % (version,))

    entries = apps(registry)
    if not entries:
        problems.append("apps must be a non-empty list")

    default = registry.get("default_app")
    if not default:
        problems.append("default_app is missing")
    elif not any(app.get("slug") == default for app in entries):
        problems.append("default_app '%s' is not registered" % default)

    seen_slugs = set()
    seen_bundles = {}

    for index, app in enumerate(entries):
        view = normalise(app)
        where = view["slug"] or "apps[%d]" % index

        for key in ("slug", "name", "status", "build_settings", "permitted_overrides", "patches"):
            if key not in app:
                problems.append("%s: missing key '%s'" % (where, key))

        if view["schema"] == "v3":
            for key in ("source", "toolchain", "identity", "output", "signing"):
                if key not in app:
                    problems.append("%s: v3 entry is missing '%s'" % (where, key))

        slug = view["slug"]
        if not SLUG_RE.match(slug or ""):
            problems.append("%s: slug must be lowercase letters, digits and dashes" % where)
        if slug in seen_slugs:
            problems.append("%s: duplicate slug" % where)
        seen_slugs.add(slug)

        if view["status"] not in STATUSES:
            problems.append(
                "%s: status must be one of %s" % (where, ", ".join(STATUSES))
            )

        build_type = view["build_type"]
        if build_type not in BUILD_TYPES:
            problems.append(
                "%s: build_type '%s' is not one of %s"
                % (where, build_type, ", ".join(BUILD_TYPES))
            )
            continue

        if build_type == "unreal" and view["status"] == "active":
            problems.append("%s: %s" % (where, UNREAL_MESSAGE))

        if (
            build_type == "unity"
            and view["status"] == "active"
            and not view["unity_licence_confirmed"]
        ):
            problems.append(
                "%s: Unity is experimental; set \"unity_licence_confirmed\": true "
                "in the registry only after scripts/lanes/unity.sh --check has "
                "proved the editor fits the runner (docs/ENGINES.md)." % where
            )

        if view["runner"] not in ALLOWED_RUNNERS:
            problems.append(
                "%s: runner '%s' is not allowed (%s)"
                % (where, view["runner"], ", ".join(ALLOWED_RUNNERS))
            )

        if view["export_method"] not in EXPORT_METHODS:
            problems.append(
                "%s: export_method '%s' is not one of %s"
                % (where, view["export_method"], ", ".join(EXPORT_METHODS))
            )

        if not isinstance(view["patches"], list):
            problems.append("%s: patches must be a list" % where)
        else:
            for name in view["patches"]:
                if not PATCH_RE.match(str(name)):
                    problems.append("%s: patch name '%s' is not NNN-name.patch" % (where, name))

        if not isinstance(view["build_settings"], dict):
            problems.append("%s: build_settings must be an object" % where)
        if not isinstance(view["permitted_overrides"], list):
            problems.append("%s: permitted_overrides must be a list" % where)

        if not view["scheme"] and view["status"] == "active":
            problems.append("%s: active app needs a scheme" % where)

        bundle = view["bundle_id"]
        if bundle:
            if bundle in seen_bundles:
                problems.append(
                    "%s: duplicate bundle_id %s (also used by %s)"
                    % (where, bundle, seen_bundles[bundle])
                )
            seen_bundles[bundle] = where
            if not BUNDLE_ID_RE.match(bundle):
                problems.append("%s: bundle_id '%s' is not reverse-DNS" % (where, bundle))
        elif view["status"] == "active":
            problems.append("%s: active app needs a bundle_id" % where)

        original = view["bundle_id_original"]
        if (
            view["status"] == "active"
            and view["source_mode"] == "remote"
            and original
            and original == bundle
        ):
            problems.append(
                "%s: a fetched app must be re-identified; identity.bundle_id "
                "still equals identity.bundle_id_original (%s)" % (where, bundle)
            )

        if view["min_ios"]:
            try:
                if float(str(view["min_ios"])) < MIN_IOS_FLOOR:
                    problems.append(
                        "%s: min_ios %s is below Apple's %s floor"
                        % (where, view["min_ios"], MIN_IOS_FLOOR)
                    )
            except ValueError:
                problems.append("%s: min_ios '%s' is not a number" % (where, view["min_ios"]))

        command = view["dependency_install"]
        if command and not command.startswith(DEPENDENCY_PREFIXES):
            problems.append(
                "%s: dependency_install '%s' is not one of the allowed commands (%s)"
                % (where, command, ", ".join(DEPENDENCY_PREFIXES))
            )

        if view["ipa_name"] and not FILENAME_RE.match(view["ipa_name"]):
            problems.append(
                "%s: output.ipa_name '%s' must be a bare *.ipa filename" % (where, view["ipa_name"])
            )

        if view["source_mode"] not in ("local", "remote"):
            problems.append("%s: source_mode must be 'local' or 'remote'" % where)

        if view["source_mode"] == "remote":
            url = view["source_url"]
            if not url.startswith("https://"):
                problems.append("%s: remote app needs an https source_url" % where)
            if "@" in url:
                problems.append("%s: source_url must not embed credentials" % where)
            if not view["source_ref"]:
                problems.append("%s: remote app needs a source_ref (commit or tag)" % where)
            elif view["status"] == "active" and not COMMIT_RE.match(str(view["source_ref"])):
                problems.append(
                    "%s: an active remote app must pin a 40-character commit, "
                    "not '%s'" % (where, view["source_ref"])
                )
            if view["licence_status"] not in LICENCE_STATUSES:
                problems.append(
                    "%s: licence_status must be one of %s"
                    % (where, ", ".join(LICENCE_STATUSES))
                )
            if view["status"] == "active" and view["licence_status"] != "verified":
                problems.append(
                    "%s: licence_status is '%s'; run fetch-source.sh, review the "
                    "licence, then set it to \"verified\""
                    % (where, view["licence_status"] or "missing")
                )
            if view["licence"] and view["licence"] not in ALLOWED_LICENCES:
                problems.append(
                    "%s: licence '%s' is not on the allow-list (%s); it needs an "
                    "explicit review" % (where, view["licence"], ", ".join(ALLOWED_LICENCES))
                )
            if view["licence_sha256"] and not SHA256_RE.match(view["licence_sha256"]):
                problems.append("%s: licence_sha256 is not a 64-character hex digest" % where)

        if view["status"] == "active" and view["source_mode"] == "local":
            project = view["project"] or view["workspace"]
            if project and not os.path.exists(project):
                problems.append("%s: project '%s' does not exist on disk" % (where, project))

    if not apps_dir or not os.path.isdir(apps_dir):
        return problems

    for entry in sorted(os.listdir(apps_dir)):
        path = os.path.join(apps_dir, entry)
        if os.path.isdir(path) and entry not in seen_slugs:
            problems.append("apps/%s/ exists but '%s' is not in registry.json" % (entry, entry))

    return problems
