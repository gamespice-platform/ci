#!/usr/bin/env python3
"""Fails a repository with a `const` typed Array[Packed...Array] written as nested literals.

    scripts/check-packed-literals.py <project-dir>      # files from git ls-files

Godot 4.7.2 never converts the inner literals of `const X: Array[PackedStringArray] = [["a"], ["b"]]`:
they stay plain Arrays, a read of one returns a garbage size, and a release export crashes with nothing
logged (Zombie Zone, 2026-12-27: `% size()` divided by zero). `var` and Dictionary forms convert properly.
Write `Array[Array]`, or build each element (`PackedStringArray(["a"])`).
"""
import re
import subprocess
import sys

DECL = re.compile(r"^[ \t]*const[ \t]+\w+[ \t]*:[ \t]*Array\[[ \t]*Packed\w+Array[ \t]*\][ \t]*=[ \t]*\[", re.M)
SKIP = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|#[^\n]*")


def nested(text, start):
    """Whether the list opened just before `start` holds a list literal as an element."""
    depth, last = 1, "["
    for ch in text[start:]:
        if ch == "[" and depth == 1 and last in "[,":
            return True
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return False
        if not ch.isspace() and ch != "\\":
            last = ch
    return False


def problems(path, text):
    # Strings and comments go first, each keeping its newlines' places.
    bare = SKIP.sub(lambda m: "" if m.group(0).startswith("#") else "0", text)
    return [f"{path}:{bare.count(chr(10), 0, m.start()) + 1}: nested literal in a const typed Array[Packed...Array]"
            for m in DECL.finditer(bare) if nested(bare, m.end())]


def main(argv):
    root = argv[1] if len(argv) > 1 else "."
    tracked = subprocess.run(["git", "-C", root, "ls-files", "*.gd"], capture_output=True, text=True,
                             check=True).stdout.splitlines()
    bad = []
    for rel in tracked:
        try:
            with open(f"{root}/{rel}", encoding="utf-8") as f:
                bad += problems(rel, f.read())
        except (OSError, UnicodeDecodeError):
            continue
    for b in bad:
        print(b)
    if bad:
        print(f"{len(bad)} constant(s) whose release build reads garbage. Use Array[Array] or build each element.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
