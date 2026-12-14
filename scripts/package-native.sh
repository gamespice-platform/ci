#!/usr/bin/env bash
# The native desktop builds of a game: <name>-<version>-windows-x86_64.zip and -linux-x86_64.zip.
#
#   scripts/package-native.sh <project-dir> <version> --out DIR --godot BIN [--name NAME]
#                             [--platforms "windows linux"] [--presets FILE] [--allow-split] [--templates-cache DIR]
#
# Run it after `resolve-deps.sh <project-dir>` (the addons are linked in). Per platform it:
#   1. unpacks the native libraries the project pins ("# bootstrap-natives: gs-sim v0.2.45 [libdir]"
#      in .gitignore, as gs-bootstrap reads it) for THAT platform from the pinned release
#      (SHA256SUMS.natives, checksum-checked) at the project root, so each .gdextension names the
#      library of the platform being exported;
#   2. imports, then `--export-release`s the preset of that platform. Presets come from the game's
#      export_presets.cfg, else its export_presets.example.cfg, else ci/native/export_presets.cfg here;
#      the file is installed as export_presets.cfg for the run and the original put back after;
#   3. gates the output: the exe and the pck exist; every .gdextension in the project has its library
#      for the platform beside the executable; every runtime-loaded native (addons/*/native/*.cfg,
#      gs_net's) is bundled in <name>/ beside it. A library the project cannot supply is a failure,
#      not a quiet GDScript fallback;
#   4. Linux only: boots the build headless (--quit-after) and fails on a script error, a library
#      that does not load, or a timeout. Windows cannot run here, so its zip is checked to hold the
#      exe, the pck and every dll;
#   5. zips <name>-<version>-<platform>/ into DIR and rewrites DIR/SHA256SUMS over every file in it.
# No map pack is ever in the pck: maps, worlds and courses come from the CDN at runtime (a dropped or
# uploaded map file loads from its own path, not res://). The folders are the ones the game's .gitignore
# links from a *-maps repository ("# bootstrap-link: <x>-maps/..." above "/path") plus maps/custom,
# maps/imported[_dm] and worlds[_dm]. They are appended to the preset's exclude_filter, and the pck
# is read after the export: a file under any of them fails the build, naming the folder.
# The cfg/*.yml include filter is checked first (check-export-filter.sh). Export templates come from
# fetch-export-templates.sh. A zip over 2000000000 bytes (GS_NATIVE_MAX_ASSET_BYTES) fails, naming the ten
# largest paths in the pck (pck-top.py), unless --allow-split (or GS_NATIVE_ALLOW_SPLIT=1) splits it into parts. GS_NATIVES_BASE replaces https://github.com/gamespice-platform (tests).
set -uo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
usage() { sed -n '2,31p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 2 ] || usage
PROJECT=$1 VERSION=$2; shift 2
OUT="" NAME="" GODOT_BIN="${GODOT:-}" PLATFORMS="windows linux" PRESETS="" ALLOW_SPLIT="${GS_NATIVE_ALLOW_SPLIT:-0}" TCACHE="$HOME/.godot-ci"
while [ $# -gt 0 ]; do
    case $1 in
        --out) OUT=$2; shift 2 ;;
        --name) NAME=$2; shift 2 ;;
        --godot) GODOT_BIN=$2; shift 2 ;;
        --platforms) PLATFORMS=$2; shift 2 ;;
        --presets) PRESETS=$2; shift 2 ;;
        --allow-split) ALLOW_SPLIT=1; shift ;;
        --templates-cache) TCACHE=$2; shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$OUT" ] && [ -x "${GODOT_BIN:-/nonexistent}" ] || { printf 'need --out and a --godot that runs\n' >&2; usage; }
PROJECT=$(cd "$PROJECT" && pwd) || exit 2
mkdir -p "$OUT" && OUT=$(cd "$OUT" && pwd) || exit 2
NAME=${NAME:-$(basename "$PROJECT")}
BASE="${GS_NATIVES_BASE:-https://github.com/gamespice-platform}"
TIMEOUT_EXPORT="${GS_NATIVE_EXPORT_TIMEOUT:-3600}"
BOOT_FRAMES="${GS_NATIVE_BOOT_FRAMES:-30}"
MAX_ASSET="${GS_NATIVE_MAX_ASSET_BYTES:-2000000000}"
WORK=$(mktemp -d) || exit 1

# Presets: ours is only the last resort.
if [ -z "$PRESETS" ]; then
    for f in "$PROJECT/export_presets.cfg" "$PROJECT/export_presets.example.cfg" "$SELF_DIR/../ci/native/export_presets.cfg"; do
        [ -f "$f" ] && { PRESETS=$f; break; }
    done
fi
[ -f "$PRESETS" ] || { printf 'no export presets\n' >&2; exit 2; }
BACKUP=""
if [ -f "$PROJECT/export_presets.cfg" ]; then BACKUP="$WORK/export_presets.orig"; cp "$PROJECT/export_presets.cfg" "$BACKUP"; fi
restore() {
    if [ -n "$BACKUP" ]; then cp "$BACKUP" "$PROJECT/export_presets.cfg"; else rm -f "${PROJECT:?}/export_presets.cfg"; fi
    rm -rf "${WORK:?}"
}
trap restore EXIT

"$SELF_DIR/check-export-filter.sh" "$PROJECT" >&2 || exit 1

# Folders (no slashes at the ends) that belong to a CDN map pack and so never go in a native build.
map_paths() {
    printf '%s\n' maps/custom maps/imported maps/imported_dm worlds worlds_dm
    [ -f "$PROJECT/.gitignore" ] || return 0
    # link=1: a maps link is waiting for its path; link=2: paths printed, more consecutive ones follow.
    awk '/^# bootstrap-link: [^ ]*maps[^ \/]*\// { link=1; next }
         /^#/ { if (link == 2) link=0; else if ($0 ~ /^# bootstrap-link:/) link=0; next }
         link && /^\/[^*!]/ { p=$0; sub(/^\//,"",p); sub(/\/$/,"",p); print p; link=2; next }
         { link=0 }' "$PROJECT/.gitignore"
}
MAP_PATHS=$(map_paths | sort -u)

# Append "<folder>/*" for every map folder to each preset's exclude_filter.
add_map_excludes() {
    local extra="" p
    while read -r p; do [ -n "$p" ] && extra="$extra, $p/*"; done <<< "$MAP_PATHS"
    sed -i -E "/^exclude_filter=/ s#\"\$#${extra}\"#" "$PROJECT/export_presets.cfg"
}

[ "$PRESETS" = "$PROJECT/export_presets.cfg" ] || cp "$PRESETS" "$PROJECT/export_presets.cfg" || exit 1
add_map_excludes

# The name of the preset for a Godot platform string.
preset_name() {
    awk -v want="$1" '
        /^\[preset\.[0-9]+\]/ { name=""; plat="" }
        /^name=/ { name=$0; sub(/^name="/, "", name); sub(/".*$/, "", name) }
        /^platform=/ { plat=$0; sub(/^platform="/, "", plat); sub(/".*$/, "", plat) }
        name != "" && plat == want && !found { print name; found=1 }' "$PROJECT/export_presets.cfg"
}

# "<repo> <tag> <addon> <libdir>" per pin, as gs-bootstrap's natives_for reads .gitignore.
pins() {
    [ -f "$PROJECT/.gitignore" ] || return 0
    awk '/^# bootstrap-natives: /{r=$3; t=$4; l=($5=="" ? "bin" : $5); next}
         r!="" && /^# bootstrap-/{next}
         r!="" && /^\/addons\//{a=$0; sub("^\\/addons\\/","",a); sub("\\/$","",a); print r, t, a, l}
         {r=""}' "$PROJECT/.gitignore"
}

fetch_natives() {   # <platform-key e.g. linux-x86_64>
    local plat=$1 repo tag addon libdir url sums want file got
    while read -r repo tag addon libdir; do
        [ -n "$repo" ] || continue
        url="$BASE/${repo#gs-}/releases/download/$tag"
        sums=$(curl -fsSL --retry 3 --retry-delay 5 "$url/SHA256SUMS.natives") \
            || { printf 'FAIL no %s %s release at %s\n' "$repo" "$tag" "$url" >&2; return 1; }
        read -r want file <<< "$(awk -v p="-$plat.zip" 'substr($2, length($2)-length(p)+1)==p {print $1, $2; exit}' <<< "$sums")"
        [ -n "$file" ] || { printf 'FAIL %s %s has no %s library\n' "$repo" "$tag" "$plat" >&2; return 1; }
        curl -fsSL --retry 3 --retry-delay 5 -o "$WORK/$file" "$url/$file" \
            || { printf 'FAIL could not download %s/%s\n' "$url" "$file" >&2; return 1; }
        got=$(sha256sum "$WORK/$file" | cut -d' ' -f1)
        [ "$got" = "$want" ] || { printf 'FAIL %s checksum mismatch (%s, release says %s)\n' "$file" "$got" "$want" >&2; return 1; }
        python3 -m zipfile -e "$WORK/$file" "$PROJECT" || { printf 'FAIL could not unpack %s\n' "$file" >&2; return 1; }
        rm -f "${WORK:?}/${file:?}"
        printf 'natives: %s %s (%s) unpacked into addons/%s (%s)\n' "$repo" "$tag" "$plat" "$addon" "$libdir" >&2
    done <<< "$(pins)"
}

# "<extension>\t<library file>" per .gdextension, for the platform's feature keys.
ext_libs() {   # <os>
    local ext
    while read -r ext; do
        [ -n "$ext" ] || continue
        awk -F= -v os="$1" -v ext="$ext" '
            /^[[:space:]]*[#;]/ { next }
            { k=$1; gsub(/[[:space:]]/,"",k) }
            (k==os ".release.x86_64" || k==os ".x86_64" || k==os ".release" || k==os) && !lib {
                lib=$0; sub(/^[^"]*"/,"",lib); sub(/".*$/,"",lib); sub(/^.*\//,"",lib) }
            END { print ext "\t" lib }' "$ext"
    done <<< "$(find -L "$PROJECT/addons" -maxdepth 3 -name '*.gdextension' 2>/dev/null | sort)"
}

# "<cfg>\t<library path relative to the cfg>" per runtime-loaded native.
rt_libs() {   # <os>
    local cfg
    for cfg in "$PROJECT"/addons/*/native/*.cfg; do
        [ -f "$cfg" ] && grep -q '^[[:space:]]*entry_symbol' "$cfg" || continue
        awk -F= -v os="$1" -v cfg="$cfg" '
            /^[[:space:]]*[#;]/ { next }
            { k=$1; gsub(/[[:space:]]/,"",k) }
            (k==os ".release.x86_64" || k==os ".x86_64" || k==os ".release" || k==os) && !lib {
                lib=$0; sub(/^[^"]*"/,"",lib); sub(/".*$/,"",lib) }
            END { print cfg "\t" lib }' "$cfg"
    done
}

# When no `# bootstrap-natives:` pin covers the cfg's addon, nothing fetched its library: name the line to add.
unpinned_hint() {   # <cfg>
    local addon
    addon=$(basename "$(dirname "$(dirname "$1")")")
    if pins | awk -v a="$addon" '$3==a {f=1} END {exit !f}'; then return 0; fi
    printf '; addons/%s has no pin, so nothing fetched its library: add "# bootstrap-natives: gs-%s <release tag> native/bin" above its /addons/%s line in .gitignore' \
        "$addon" "${addon#gs_}" "$addon"
}

fail() { printf 'FAIL %s\n' "$*" >&2; FAILED=1; }

build_platform() {   # <windows|linux>
    local os=$1 plat="$1-x86_64" gplat exe pck preset stage top log ext lib cfg n rc f listing
    case $os in
        windows) gplat="Windows Desktop"; exe="$NAME.exe" ;;
        linux) gplat="Linux"; exe="$NAME.x86_64" ;;
        *) printf 'unknown platform %s\n' "$os" >&2; return 1 ;;
    esac
    pck="$NAME.pck"
    preset=$(preset_name "$gplat")
    [ -n "$preset" ] || { printf 'FAIL %s has no %s preset\n' "$PRESETS" "$gplat" >&2; return 1; }
    top="$NAME-$VERSION-$plat"; stage="$WORK/$plat/$top"; log="$WORK/$plat.log"
    rm -rf "${WORK:?}/${plat:?}"; mkdir -p "$stage"
    printf '== %s: preset "%s"\n' "$plat" "$preset" >&2

    fetch_natives "$plat" || return 1
    timeout 1800 "$GODOT_BIN" --headless --path "$PROJECT" --import >"$WORK/import.log" 2>&1 \
        || printf 'note: the import pass exited non-zero; exporting anyway (the files are the evidence)\n' >&2
    timeout "$TIMEOUT_EXPORT" "$GODOT_BIN" --headless --path "$PROJECT" --export-release "$preset" "$stage/$exe" >"$log" 2>&1
    grep -aE '^(ERROR|SCRIPT ERROR)' "$log" | head -5 >&2 || true
    # An export can print an error and exit 0, or write nothing and exit 0: the files decide.
    [ -s "$stage/$exe" ] || { printf 'FAIL no %s was written; the end of the export log:\n' "$exe" >&2; tail -n 15 "$log" >&2; return 1; }
    [ -s "$stage/$pck" ] || { printf 'FAIL no %s beside %s (the preset must not embed the pck: binary_format/embed_pck=false)\n' "$pck" "$exe" >&2; return 1; }
    chmod +x "$stage/$exe"
    # The hard gate: the pck holds no CDN map pack, whatever the preset's filters said.
    local forbid=() p
    while read -r p; do [ -n "$p" ] && forbid+=(--forbid "$p"); done <<< "$MAP_PATHS"
    python3 "$SELF_DIR/pck-top.py" "$stage/$pck" --project "$PROJECT" --top 5 "${forbid[@]}" >"$WORK/pck.txt" 2>"$WORK/pck.err"
    rc=$?
    if [ "$rc" -eq 3 ]; then
        cat "$WORK/pck.err" >&2
        printf 'FAIL %s holds CDN map content (listed above): native builds download maps at runtime; add the folder to exclude_filter in the preset\n' "$pck" >&2
        return 1
    fi
    [ "$rc" -eq 0 ] || { printf 'FAIL could not read %s (pck-top exit %s)\n' "$pck" "$rc" >&2; cat "$WORK/pck.err" >&2; return 1; }
    head -1 "$WORK/pck.txt" | sed 's/^/ok    /' >&2

    FAILED=0
    while IFS=$'\t' read -r ext lib; do
        [ -n "$ext" ] || continue
        if [ -z "$lib" ]; then fail "${ext#"$PROJECT"/} lists no $plat library: the build would run without it"
        elif [ ! -s "$stage/$lib" ]; then
            # The export puts a .gdextension's library beside the exe; copy it when the export did not.
            f=$(find -L "$PROJECT/addons" -name "$lib" -type f 2>/dev/null | head -1)
            if [ -n "$f" ]; then cp "$f" "$stage/$lib" && printf 'ok    %s copied beside %s\n' "$lib" "$exe" >&2
            else fail "$lib (${ext#"$PROJECT"/}) is not in the project: the $plat natives were not unpacked"; fi
        else printf 'ok    %s beside %s\n' "$lib" "$exe" >&2; fi
    done <<< "$(ext_libs "$os")"
    while IFS=$'\t' read -r cfg lib; do
        [ -n "$cfg" ] || continue
        n=$(basename "$cfg" .cfg)
        if [ -z "$lib" ] || [ ! -s "$(dirname "$cfg")/$lib" ]; then
            fail "$n has no $plat library${lib:+ ($lib)}: the build would run its GDScript fallback$(unpinned_hint "$cfg")"; continue; fi
        mkdir -p "$stage/$n/$(dirname "$lib")" && cp "$cfg" "$stage/$n/" && cp "$(dirname "$cfg")/$lib" "$stage/$n/$lib" \
            && printf 'ok    %s/%s bundled\n' "$n" "$lib" >&2
    done <<< "$(rt_libs "$os")"
    [ "$FAILED" = 0 ] || return 1

    if [ "$os" = linux ]; then
        mkdir -p "$WORK/home"
        # No window, no GPU: the release template runs headless. --quit-after ends it after N frames;
        # a build that never gets that far is killed and fails.
        ( cd "$stage" && HOME="$WORK/home" XDG_DATA_HOME="$WORK/home/.local/share" timeout 180 "./$exe" --headless --quit-after "$BOOT_FRAMES" ) >"$WORK/boot.log" 2>&1
        rc=$?
        if [ "$rc" -ne 0 ] || grep -aqE 'SCRIPT ERROR|Parse Error|Failed to load script|Can.t open dynamic library|Failed to (load|open) (GDExtension|extension)|Error loading extension' "$WORK/boot.log"; then
            printf 'FAIL the Linux build did not boot cleanly (exit %s); the log:\n' "$rc" >&2
            grep -aE 'SCRIPT ERROR|Parse Error|Failed to load|dynamic library|extension|ERROR' "$WORK/boot.log" | head -20 >&2
            tail -n 5 "$WORK/boot.log" >&2
            return 1
        fi
        printf 'ok    %s booted headless (%s frames, exit 0)\n' "$exe" "$BOOT_FRAMES" >&2
    fi

    rm -f "${OUT:?}/${top:?}.zip"
    ( cd "$WORK/$plat" && zip -q -r -X "$OUT/$top.zip" "$top" ) || return 1
    # The zip is the artifact, so the gate reads the zip.
    listing=$(unzip -Z1 "$OUT/$top.zip")
    for f in "$exe" "$pck"; do
        grep -qxF "$top/$f" <<< "$listing" || { printf 'FAIL %s is missing from %s\n' "$f" "$top.zip" >&2; return 1; }
    done
    while IFS=$'\t' read -r ext lib; do
        [ -n "$lib" ] || continue
        grep -qxF "$top/$lib" <<< "$listing" || { printf 'FAIL %s is missing from %s\n' "$lib" "$top.zip" >&2; return 1; }
    done <<< "$(ext_libs "$os")"
    STAGE_KEEP="$stage"   # the size gate below reads the pck; the stage is removed after it
    printf 'built %s (%s)\n' "$top.zip" "$(du -h "$OUT/$top.zip" | cut -f1)" >&2
    # A GitHub release asset is capped at 2 GiB, and the CDN delivers maps, weapon packs and
    # avatars: a native zip over the cap means something the CDN serves is inside it. That is a
    # failure, with the biggest paths named, unless --allow-split says to ship numbered parts.
    if [ "$(stat -c %s "$OUT/$top.zip")" -gt "$MAX_ASSET" ]; then
        if [ "$ALLOW_SPLIT" != 1 ]; then
            printf 'FAIL %s is %s bytes, over %s: nothing the CDN delivers belongs in a native build.\n' \
                "$top.zip" "$(stat -c %s "$OUT/$top.zip")" "$MAX_ASSET" >&2
            printf 'Add the folders below to exclude_filter in the preset (export_presets.example.cfg), or pass --allow-split.\n' >&2
            python3 "$SELF_DIR/pck-top.py" "$STAGE_KEEP/$pck" --project "$PROJECT" --top 10 >&2 \
                || unzip -Zl "$OUT/$top.zip" | sort -k4 -n -r | head -10 >&2
            rm -f "${OUT:?}/${top:?}.zip"
            return 1
        fi
        split -b "$MAX_ASSET" -d -a 2 --numeric-suffixes=1 "$OUT/$top.zip" "$OUT/$top.zip.0" || return 1
        rm -f "${OUT:?}/${top:?}.zip"
        printf 'split %s into %s part(s) (over %s bytes); cat %s.0* > %s joins them\n' \
            "$top.zip" "$(ls "$OUT/$top.zip".0* | wc -l)" "$MAX_ASSET" "$top.zip" "$top.zip" >&2
    fi
    rm -rf "${WORK:?}/${plat:?}"   # the zip is kept; a 4 GB stage tree per platform is not
}

"$SELF_DIR/fetch-export-templates.sh" --cache "$TCACHE" >/dev/null || { printf 'FAIL the export templates could not be installed\n' >&2; exit 1; }

for os in $PLATFORMS; do
    build_platform "$os" || exit 1
done
( cd "$OUT" && find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%f\n' | sort | xargs -d '\n' sha256sum > SHA256SUMS ) || exit 1
for os in $PLATFORMS; do printf '%s\n' "$OUT/$NAME-$VERSION-$os-x86_64.zip"*; done
