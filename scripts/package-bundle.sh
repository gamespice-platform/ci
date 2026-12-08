#!/usr/bin/env bash
# The ready-to-open bundle of a game: the tracked tree plus every addon it declares, as real files.
#
#   scripts/package-bundle.sh <project-dir> <version> --out DIR [--name NAME] [--gs-cloud DIR]
#
# Run it after `resolve-deps.sh <project-dir>` (the addons/<x> links into .deps/) and after
# `package.sh` (which wrote <name>-<version>.tar.gz to DIR: the tracked tree with any
# source.lock.json files laid over it). Writes to DIR:
#
#   <name>-<version>-bundle.zip and .tar.gz   one <name>-<version>/ folder: the tracked tree,
#       each linked addons/<x> copied from the commit resolve-deps cloned (no .git, no symlinks),
#       REQUIRED_ADDONS.md (addon, repository, commit, licence) and README-FIRST.txt
#   SHA256SUMS   rewritten over every file in DIR
#
# What it leaves out: '# bootstrap-link' content (map repositories) and content.lock.json packs.
# Both are downloaded later or played without; README-FIRST.txt says so. A tracked link to a
# bundled file becomes a copy. Refuses (exit 1) any other symlink, an addon copied from a
# *-source or zed* repository, and a Valve-origin file (gs-cloud's
# tools/check_valve_files.py, from --gs-cloud or $GS_CLOUD).
set -uo pipefail

usage() { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 2 ] || usage
PROJECT=$1 VERSION=$2; shift 2
OUT="" NAME="" GSC="${GS_CLOUD:-}"
while [ $# -gt 0 ]; do
    case $1 in
        --out) OUT=$2; shift 2 ;;
        --name) NAME=$2; shift 2 ;;
        --gs-cloud) GSC=$2; shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$OUT" ] || usage
PROJECT=$(cd "$PROJECT" && pwd) || exit 2
OUT=$(cd "$OUT" && pwd) || exit 2
NAME=${NAME:-$(basename "$PROJECT")}
TOP="${NAME}-${VERSION}"
TARBALL="$OUT/$TOP.tar.gz"
[ -f "$TARBALL" ] || { printf 'no %s: run package.sh first\n' "$TARBALL" >&2; exit 2; }
if [ -z "$GSC" ] || [ ! -f "$GSC/tools/check_valve_files.py" ]; then
    printf 'no gs-cloud checkout (--gs-cloud or GS_CLOUD): the Valve-origin guard cannot run\n' >&2
    exit 2
fi

STAGE=$(mktemp -d) || exit 1
trap 'rm -rf "$STAGE"' EXIT
tar -xzf "$TARBALL" -C "$STAGE" || exit 1
[ -f "$STAGE/$TOP/project.godot" ] || { printf '%s has no %s/project.godot\n' "$TARBALL" "$TOP" >&2; exit 1; }
mkdir -p "$STAGE/$TOP/addons" || exit 1

# The URL resolve-deps cloned carries the token; keep owner/repo only.
repo_of() { git -C "$1" remote get-url origin 2>/dev/null | sed -E 's#^https://([^@/]*@)?[^/]+/##; s#\.git$##'; }
licence_of() {
    local f
    for f in "$1"/LICENSE "$1"/LICENSE.md "$1"/LICENSE.txt "$1"/LICENCE "$1"/COPYING; do
        [ -f "$f" ] && { grep -m1 -v '^[[:space:]]*$' "$f" | sed -E 's/^[[:space:]#]+//; s/[[:space:]]+$//'; return; }
    done
    printf 'none found (see the repository)'
}

fails=0 n=0 rows=""
for link in "$PROJECT"/addons/*; do
    [ -L "$link" ] || continue   # a tracked addon is already in the tarball
    addon=${link##*/}
    if ! src=$(readlink -e "$link"); then
        printf '  FAIL  addons/%s dangles\n' "$addon" >&2; fails=$((fails + 1)); continue
    fi
    clone=${src%/addons/*}
    case $clone in "$PROJECT/.deps/"*) ;; *)
        printf '  FAIL  addons/%s -> %s is not a resolve-deps clone (.deps/)\n' "$addon" "$src" >&2
        fails=$((fails + 1)); continue ;;
    esac
    repo=$(repo_of "$clone")
    case ${repo##*/} in *-source|zed|zed[-_]*)
        printf '  FAIL  addons/%s comes from %s: source and zed repositories are never published\n' "$addon" "$repo" >&2
        fails=$((fails + 1)); continue ;;
    esac
    sha=$(git -C "$clone" rev-parse HEAD 2>/dev/null) || sha="unknown"
    dir=${clone##*/}
    ref="default branch"; [ "$dir" != "${dir#*@}" ] && ref=${dir#*@}
    # -L: a link inside an addon becomes the file it names; a dangling one fails the copy.
    if ! cp -RL "$src" "$STAGE/$TOP/addons/$addon" 2>"$STAGE/cp.err"; then
        printf '  FAIL  could not copy addons/%s: %s\n' "$addon" "$(tr '\n' ' ' < "$STAGE/cp.err")" >&2
        fails=$((fails + 1)); continue
    fi
    rows+="| \`addons/$addon\` | [$repo](https://github.com/$repo) | $ref | \`${sha:0:12}\` | $(licence_of "$clone") |"$'\n'
    n=$((n + 1))
done
[ "$fails" -eq 0 ] || { printf '%d addon(s) could not be bundled\n' "$fails" >&2; exit 1; }
[ "$n" -gt 0 ] || printf 'note: %s links no addons; the bundle is the tracked tree only\n' "$PROJECT" >&2

# A tracked link into a bundled addon (tools/x.sh -> ../addons/y/tools/x.sh) becomes a copy of the
# file it points at; a link that dangles or leaves the bundle is refused below.
while IFS= read -r link; do
    target=$(readlink -e "$link") || continue
    case $target in "$STAGE/$TOP"/*) [ -f "$target" ] && cp --remove-destination "$target" "$link" ;; esac
done < <(find "$STAGE/$TOP" -type l)

left=$(find "$STAGE/$TOP" -type l | sed "s|^$STAGE/$TOP/||")
if [ -n "$left" ]; then
    printf 'the bundle would carry symlinks, which a zip on Windows does not keep:\n%s\n' "$left" >&2
    exit 1
fi

python3 "$GSC/tools/check_valve_files.py" "$STAGE/$TOP" || { printf 'Valve-origin files in the bundle\n' >&2; exit 1; }

{
    printf '# Required addons\n\n'
    printf 'The addons %s %s needs, as copied into this bundle. Each is its own repository; the commit is the exact one bundled.\n\n' "$NAME" "$VERSION"
    printf '| Addon | Repository | Ref | Commit | Licence |\n| --- | --- | --- | --- | --- |\n'
    printf '%s' "$rows" | sort
} > "$STAGE/$TOP/REQUIRED_ADDONS.md"

content_note=""
[ -f "$STAGE/$TOP/content.lock.json" ] && content_note="Large content (the map, model and sound packs content.lock.json lists) is not in this
download. It stays on the content server; the game starts without it on its built-in maps."
launch=""
[ -f "$STAGE/$TOP/game.sh" ] && launch+="On Linux or macOS you can also run ./game.sh in this folder (./game.sh help lists the options)."$'\n'
[ -f "$STAGE/$TOP/game.bat" ] && launch+="On Windows you can also run game.bat."$'\n'
cat > "$STAGE/$TOP/README-FIRST.txt" <<EOF
$NAME $VERSION: ready to open

1. Install Godot 4.7 (https://godotengine.org/download).
2. Unzip this archive anywhere.
3. Start Godot, choose Import, and pick project.godot in this folder.
4. Press Play (F5). The first open imports every asset, which takes a few minutes.

${launch}
Every addon the game needs is already in addons/, copied at the commits listed in
REQUIRED_ADDONS.md. Nothing else has to be cloned or linked.
$content_note

Developers who want the addons as live git checkouts use gs-bootstrap instead:
https://github.com/gamespice-platform/bootstrap
EOF

zip_path="$OUT/$TOP-bundle.zip"
tgz_path="$OUT/$TOP-bundle.tar.gz"
rm -f "$zip_path" "$tgz_path"
( cd "$STAGE" && zip -q -r -X "$zip_path" "$TOP" ) || exit 1
tar -czf "$tgz_path" -C "$STAGE" "$TOP" || exit 1
printf 'bundled %d addon(s) -> %s (%s)\n' "$n" "${zip_path##*/}" "$(du -h "$zip_path" | cut -f1)" >&2

( cd "$OUT" && find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%f\n' | sort | xargs -d '\n' sha256sum > SHA256SUMS ) || exit 1
printf '%s\n%s\n%s\n' "$zip_path" "$tgz_path" "$OUT/SHA256SUMS"
