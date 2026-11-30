#!/usr/bin/env python3
"""Validate apps/registry.json.

Prints one "      -> problem" line per issue (the indentation matches the other
checks in scripts/validate.sh) and exits non-zero if anything is wrong.

This is static validation: it proves the registry is coherent. It cannot prove
an app compiles.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import registry_lib


def apps_dir_for(path):
    """The apps/ directory to scan for drift, or None for a registry elsewhere.

    A registry at apps/registry.json is paired with apps/, so a stray apps/<dir>
    with no entry is an error. A temporary registry used by tests or preflight
    has no such pairing and is validated on its own.
    """
    directory = os.path.dirname(os.path.abspath(path))
    return directory if os.path.basename(directory) == "apps" else None


def main(argv):
    path = argv[0] if argv else "apps/registry.json"
    try:
        registry = registry_lib.load(path)
    except FileNotFoundError:
        print("      -> %s not found (run from the repository root)" % path)
        return 1
    except json.JSONDecodeError as error:
        print("      -> %s is not valid JSON: %s" % (path, error))
        return 1

    problems = registry_lib.validate(registry, apps_dir=apps_dir_for(path))
    if problems:
        for problem in problems:
            print("      -> %s" % problem)
        return 1

    entries = registry_lib.apps(registry)
    active = [app.get("slug") for app in entries if app.get("status") == "active"]
    print(
        "      %d app(s) validated (version %s); active: %s"
        % (len(entries), registry.get("version"), ", ".join(sorted(active)) or "none")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
