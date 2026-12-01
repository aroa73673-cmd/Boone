#!/usr/bin/env python3
"""One-off: make validate_project catch a referenced Swift file that is gone.

validate_project already walked the files on disk and checked that each one is
referenced by the project. It never checked the other direction, so deleting
App.swift produced an empty problem list even though the project then refers
to a file that does not exist and cannot compile.

Anchored replacement, so the script fails loudly instead of writing a file it
did not understand.
"""

import sys

PATH = "tools/boone_reconstruct.py"

ANCHOR = '''    for relative in swift_files_found:
        if relative not in text:
            problems.append("Swift file %s is not referenced by project.pbxproj" % relative)
'''

ADDITION = '''    # The reverse direction matters too: a project that still lists a deleted
    # file fails to compile, so validation must catch it here rather than on CI.
    for relative in sorted(set(re.findall(r'path = "([^"]+\\.swift)"', text))):
        if relative not in swift_files_found:
            problems.append(
                "Swift file %s is referenced by project.pbxproj but missing on disk" % relative
            )
'''


def main() -> int:
    with open(PATH, encoding="utf-8") as handle:
        text = handle.read()
    if ADDITION in text:
        print("already applied")
        return 0
    if ANCHOR not in text:
        print("error: anchor not found in %s" % PATH, file=sys.stderr)
        return 1
    with open(PATH, "w", encoding="utf-8") as handle:
        handle.write(text.replace(ANCHOR, ANCHOR + ADDITION, 1))
    print("patched %s" % PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
