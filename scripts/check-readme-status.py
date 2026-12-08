#!/usr/bin/env python3
"""A public GameSpice repository's README ends with the work-in-progress status section.

    scripts/check-readme-status.py <project-dir>

README.md must contain the heading `## Status: work in progress` and it must be the last
heading of the file (no section after it). A repository without a README.md is skipped.
Advisory in validate.yml: it prints a ::warning:: and the step never turns the run red.
"""
import os
import re
import sys

HEADING = "## Status: work in progress"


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
    if HEADING not in headings:
        return "README.md has no '%s' section" % HEADING
    if headings[-1] != HEADING:
        return "README.md: '%s' must be the last section, but '%s' follows it" % (HEADING, headings[headings.index(HEADING) + 1])
    return None


def main():
    p = problem(sys.argv[1] if len(sys.argv) > 1 else ".")
    if p:
        print("::warning::" + p, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
