#!/usr/bin/env bash
#
# Fetch the export templates that match the pinned Godot, verify them, and install the
# release ones for Linux and Windows x86_64 where `godot --export-release` looks.
#
#   scripts/fetch-export-templates.sh [--cache DIR]
#
# The tarball (.tpz, ~1 GB) is checked against SHA512_export_templates in godot.pin and
# deleted; only version.txt and the four x86_64 release binaries are kept, in
# <cache>/<version>/templates (default ~/.godot-ci), which the release workflow caches
# beside the runtime. They are linked into $XDG_DATA_HOME/godot/export_templates/<tag>/.
# A mismatch is fatal and the file is deleted; there is no way around it, as in fetch-godot.sh.
# GS_TEMPLATES_URL replaces the download URL (tests); the pin still has to match.
set -uo pipefail
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PIN="$SELF_DIR/../godot.pin"
VERSION="$(grep -oE '^GODOT_VERSION=.+$' "$PIN" | head -1 | cut -d= -f2-)"
WANT="$(grep -oE '^SHA512_export_templates=[0-9a-f]+$' "$PIN" | head -1 | cut -d= -f2-)"
[ -n "$VERSION" ] && [ -n "$WANT" ] || { printf 'godot.pin lacks GODOT_VERSION or SHA512_export_templates\n' >&2; exit 2; }
CACHE="$HOME/.godot-ci"
while [ $# -gt 0 ]; do
    case "$1" in
        --cache) CACHE="${2:?--cache needs a directory}"; shift 2 ;;
        *) printf 'unknown option: %s\n' "$1" >&2; exit 2 ;;
    esac
done
TAG="${VERSION/-/.}"   # 4.7.2-stable -> 4.7.2.stable, the directory name Godot reads
DEST="$CACHE/$VERSION/templates"
KEEP=(version.txt linux_release.x86_64 windows_release_x86_64.exe windows_release_x86_64_console.exe)

if [ ! -s "$DEST/linux_release.x86_64" ] || [ ! -s "$DEST/windows_release_x86_64.exe" ]; then
    asset="Godot_v${VERSION}_export_templates.tpz"
    url="${GS_TEMPLATES_URL:-https://github.com/godotengine/godot/releases/download/${VERSION}/${asset}}"
    mkdir -p "$DEST" || exit 1
    tpz="$CACHE/$VERSION/$asset"
    printf 'fetching %s\n' "$url" >&2
    curl -fsSL --retry 3 --retry-delay 5 -o "$tpz" "$url" || { rm -f "$tpz"; printf 'could not download %s\n' "$asset" >&2; exit 1; }
    got="$(sha512sum "$tpz" | awk '{print $1}')"
    if [ "$got" != "$WANT" ]; then
        rm -f "$tpz"
        printf 'SHA512 MISMATCH for %s\n  want %s\n  got  %s\nthe file has been deleted\n' "$asset" "$WANT" "$got" >&2
        exit 1
    fi
    printf 'sha512 verified\n' >&2
    members=(); for f in "${KEEP[@]}"; do members+=("templates/$f"); done
    unzip -q -o -j "$tpz" "${members[@]}" -d "$DEST" < /dev/null || { rm -f "$tpz"; printf 'could not unpack %s\n' "$asset" >&2; exit 1; }
    rm -f "$tpz"
    chmod +x "$DEST"/*_release* 2>/dev/null
fi
for f in "${KEEP[@]}"; do [ -s "$DEST/$f" ] || { printf 'templates are missing %s\n' "$f" >&2; exit 1; }; done

LINK="${XDG_DATA_HOME:-$HOME/.local/share}/godot/export_templates/$TAG"
if [ ! -d "$LINK" ]; then
    mkdir -p "$(dirname "$LINK")" && ln -s "$DEST" "$LINK" || exit 1
fi
printf '%s\n' "$LINK"
