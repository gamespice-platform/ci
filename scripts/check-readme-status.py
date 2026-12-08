#!/usr/bin/env python3
"""A public GameSpice repository's README has one Status section, directly above the licence.

    scripts/check-readme-status.py <project-dir>

README.md must contain exactly one `## Status` heading, and only Licence, License or Credits
sections may follow it. A repository without a README.md is skipped.
Advisory in validate.yml: it prints a ::warning:: and the step never turns the run red.
"""
import os
import re
import sys

HEADING = "## Status"
AFTER = re.compile(r"^## (Licen[cs]e|Credits)\b")


def problem(root):
    path = os.path.join(root, "README.md")
    if not os.path.isfile(path):
        return None
    fence = False
    headings = []
    for line in open(path, encoding="utf-8", errors="replace").read().splitlines():
        if re.match(r"^\s*(```|~~~)", line):
            fence = not fence
        elif not fence and re.match(r"^#{1,6}\s", line):
            headings.append(line.strip())
    if headings.count(HEADING) != 1:
        return "README.md needs exactly one '%s' section (found %d)" % (HEADING, headings.count(HEADING))
    for h in headings[headings.index(HEADING) + 1:]:
        if not AFTER.match(h):
            return "README.md: '%s' follows '%s'; only Licence or Credits may" % (h, HEADING)
    return None


def main():
    p = problem(sys.argv[1] if len(sys.argv) > 1 else ".")
    if p:
        print("::warning::" + p, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
