# The native libraries a project pins, fetched from their releases. Sourced by package-native.sh
# (release zips) and check.sh (CI suites): the one fetcher.
#
# A pin is "# bootstrap-natives: gs-sim v0.2.45 [libdir]" above its "/addons/<name>" line in
# .gitignore, as gs-bootstrap reads it. GS_NATIVES_BASE replaces https://github.com/gamespice-platform (tests).
# shellcheck shell=bash

# "<repo> <tag> <addon> <libdir>" per pin, as gs-bootstrap's natives_for reads .gitignore.
natives_pins() {   # <project-dir> [pin-file, default its .gitignore]
    local file="${2:-$1/.gitignore}"
    [ -f "$file" ] || return 0
    awk '/^# bootstrap-natives: /{r=$3; t=$4; l=($5=="" ? "bin" : $5); next}
         r!="" && /^# bootstrap-/{next}
         r!="" && /^\/addons\//{a=$0; sub("^\\/addons\\/","",a); sub("\\/$","",a); print r, t, a, l}
         {r=""}' "$file"
}

# Unpacks every pinned library for one platform at the project root; non-zero (with a FAIL line)
# when any pin cannot be had. <workdir> holds the download.
fetch_natives() {   # <project-dir> <platform-key e.g. linux-x86_64> <workdir> [pin-file]
    local project=$1 plat=$2 work=$3 pinfile=${4:-} base="${GS_NATIVES_BASE:-https://github.com/gamespice-platform}" repo tag addon libdir url sums want file got
    while read -r repo tag addon libdir; do
        [ -n "$repo" ] || continue
        url="$base/${repo#gs-}/releases/download/$tag"
        sums=$(curl -fsSL --retry 3 --retry-delay 5 "$url/SHA256SUMS.natives") \
            || { printf 'FAIL no %s %s release at %s\n' "$repo" "$tag" "$url" >&2; return 1; }
        read -r want file <<< "$(awk -v p="-$plat.zip" 'substr($2, length($2)-length(p)+1)==p {print $1, $2; exit}' <<< "$sums")"
        [ -n "$file" ] || { printf 'FAIL %s %s has no %s library\n' "$repo" "$tag" "$plat" >&2; return 1; }
        curl -fsSL --retry 3 --retry-delay 5 -o "$work/$file" "$url/$file" \
            || { printf 'FAIL could not download %s/%s\n' "$url" "$file" >&2; return 1; }
        got=$(sha256sum "$work/$file" | cut -d' ' -f1)
        [ "$got" = "$want" ] || { printf 'FAIL %s checksum mismatch (%s, release says %s)\n' "$file" "$got" "$want" >&2; return 1; }
        python3 -m zipfile -e "$work/$file" "$project" || { printf 'FAIL could not unpack %s\n' "$file" >&2; return 1; }
        rm -f "${work:?}/${file:?}"
        printf 'natives: %s %s (%s) unpacked into addons/%s (%s)\n' "$repo" "$tag" "$plat" "$addon" "$libdir" >&2
    done <<< "$(natives_pins "$project" "$pinfile")"
}
