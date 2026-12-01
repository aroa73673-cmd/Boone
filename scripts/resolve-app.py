#!/usr/bin/env python3
"""Resolve an app from apps/registry.json into GitHub Actions outputs.

Usage:
    python3 scripts/resolve-app.py <slug> [--registry PATH] [--list] [--matrix]

Every job needs the same facts about exactly one app; this is the only place
that turns a registry entry into them. It fails with an actionable message for
an unknown slug, an app that is not active, or a build type this system cannot
build (Unreal), instead of failing later inside xcodebuild.

Writes key=value lines to $GITHUB_OUTPUT when it is set (GitHub Actions), and
always prints a human-readable summary.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import registry_lib


def emit(pairs, output_path=None):
    """Write outputs both to the log and (when available) to GITHUB_OUTPUT."""
    output_path = output_path or os.environ.get("GITHUB_OUTPUT")
    lines = ["%s=%s" % (key, value) for key, value in pairs]
    for line in lines:
        print(line)
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slug", nargs="?", help="app slug from apps/registry.json")
    parser.add_argument("--registry", default="apps/registry.json")
    parser.add_argument("--list", action="store_true", help="print registered slugs")
    parser.add_argument("--matrix", action="store_true", help="print a GitHub matrix JSON")
    parser.add_argument("--output-file", default=None, help="defaults to $GITHUB_OUTPUT")
    args = parser.parse_args(argv)

    try:
        registry = registry_lib.load(args.registry)
    except FileNotFoundError:
        print("::error::%s not found. Run this from the repository root." % args.registry)
        return 1
    except json.JSONDecodeError as error:
        print("::error::%s is not valid JSON: %s" % (args.registry, error))
        return 1

    if args.list:
        for slug in registry_lib.slugs(registry):
            print(slug)
        return 0

    if args.matrix:
        active = [
            {"slug": app.get("slug")}
            for app in registry_lib.apps(registry)
            if app.get("status") == "active"
        ]
        print(json.dumps({"include": active}))
        return 0

    # An empty slug means "the registry's default_app", which is how push and
    # pull_request runs pick the app without any YAML edit.
    slug = args.slug or (registry.get("default_app") or "")
    if not slug:
        print(
            "::error::No app given and the registry has no default_app. "
            "Registered apps: %s" % (", ".join(registry_lib.slugs(registry)) or "(none)")
        )
        return 2

    try:
        view = registry_lib.resolve(registry, slug)
    except registry_lib.RegistryError as error:
        print("::error::%s" % error)
        return 1

    # The repository variable MACOS_RUNNER moves the macOS jobs onto the other
    # supported image (macos-26-intel) when GitHub cannot allocate the arm64
    # pool. It only changes the label; everything else comes from the app.
    runner_override = os.environ.get("MACOS_RUNNER", "").strip()
    if runner_override:
        if runner_override not in registry_lib.ALLOWED_RUNNERS:
            print(
                "::error::MACOS_RUNNER=%s is not a supported runner. Choose one of: %s"
                % (runner_override, ", ".join(registry_lib.ALLOWED_RUNNERS))
            )
            return 1
        view = dict(view, runner=runner_override)

    pairs = [
        ("app_slug", view["slug"]),
        ("name", view["name"]),
        ("build_type", view["build_type"]),
        ("source_mode", view["source_mode"]),
        ("source_url", view["source_url"]),
        ("source_ref", view["source_ref"]),
        ("source_licence", view["licence"]),
        ("licence_status", view["licence_status"]),
        ("runner", view["runner"]),
        ("xcode_major", view["xcode_major"]),
        ("project", view["project"]),
        ("workspace", view["workspace"]),
        ("scheme", view["scheme"]),
        ("configuration", view["configuration"]),
        ("bundle_id", view["bundle_id"]),
        ("bundle_id_original", view["bundle_id_original"]),
        ("ipa_name", view["ipa_name"]),
        ("engine_version", view["engine_version"]),
        ("export_preset", view["export_preset"]),
        ("dependency_install", view["dependency_install"]),
        ("signing_mode", view["signing_mode"]),
        ("export_method", view["export_method"]),
        ("secret_set", view["secret_set"]),
    ]
    emit(pairs, args.output_file)

    print(
        "App: %s (%s) - build_type %s, scheme %s, runner %s, source %s"
        % (
            view["name"],
            view["bundle_id"],
            view["build_type"],
            view["scheme"],
            view["runner"],
            view["source_mode"],
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
