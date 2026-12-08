#!/usr/bin/env bash
# The release gate on a bundle: does it open in Godot with nothing else installed?
#
#   GODOT=<runtime> scripts/check-bundle.sh <name>-<version>-bundle.zip
#
# Unzips into an empty directory (outside any git checkout and beside no other project, so
# nothing can be linked in) and runs check.sh's import and parse passes on the game's own
# scripts: every .gd except the copied addons/<x> REQUIRED_ADDONS.md lists, which are the
# addons' business and are compiled anyway wherever the game uses them. Exit 0 = it parses;
# 1 = a script fails, a symlink is present or the layout is wrong; 2 = usage.
set -uo pipefail

[ $# -eq 1 ] && [ -f "$1" ] || { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
ZIP=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
HERE=$(cd "$(dirname "$0")" && pwd)

WORK=$(mktemp -d) || exit 1
trap 'rm -rf "$WORK"' EXIT
unzip -q "$ZIP" -d "$WORK" < /dev/null || { printf 'cannot unzip %s\n' "$ZIP" >&2; exit 1; }
tops=$(find "$WORK" -mindepth 1 -maxdepth 1)
if [ "$(printf '%s\n' "$tops" | wc -l)" -ne 1 ] || [ ! -f "$tops/project.godot" ]; then
    printf '%s must hold one folder with project.godot in it\n' "${ZIP##*/}" >&2
    exit 1
fi
for f in README-FIRST.txt REQUIRED_ADDONS.md; do
    [ -f "$tops/$f" ] || { printf '%s has no %s\n' "${ZIP##*/}" "$f" >&2; exit 1; }
done
links=$(find "$tops" -type l)
[ -z "$links" ] || { printf 'symlinks in the bundle:\n%s\n' "$links" >&2; exit 1; }

# A .gitignore'd addon that is not in the bundle is the plain-clone failure this exists to stop.
missing=""
if [ -f "$tops/.gitignore" ]; then
    # The rule resolve-deps.sh declares addons by, so the two cannot disagree.
    for a in $(grep -oE '^/addons/[a-z0-9_]+$' "$tops/.gitignore" | sed 's|^/addons/||' | sort -u); do
        [ -d "$tops/addons/$a" ] || missing="$missing $a"
    done
fi
[ -z "$missing" ] || { printf 'declared but not bundled:%s\n' "$missing" >&2; exit 1; }

bundled=$(sed -n 's/^| `addons\/\([^`]*\)`.*/\1/p' "$tops/REQUIRED_ADDONS.md")
list="$WORK/scripts.txt"
( cd "$tops" && find . -name '*.gd' -not -path './.godot/*' | sed 's|^\./||' ) \
    | { if [ -n "$bundled" ]; then grep -Ev "^addons/($(printf '%s\n' "$bundled" | paste -sd '|'))/"; else cat; fi; } > "$list"
printf 'bundle %s: %d addon(s), %d script(s) of its own\n' "${ZIP##*/}" "$(printf '%s' "$bundled" | grep -c .)" "$(wc -l < "$list")"
PARSE_SCRIPTS="$list" "$HERE/check.sh" "$tops" --parse
