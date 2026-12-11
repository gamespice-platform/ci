#!/usr/bin/env bash
#
# Refuse a game pack that does not boot mounted on the server that would run it.
#
#   scripts/check-pack-boot.sh <pack.zip> --compat-out DIR --gs-cloud DIR [--siblings DIR]
#
# WHY A RELEASE HAS TO BOOT THE PACK
#
# game-airdrift 0.1.46 went out through this workflow with a script that did not compile
# (a class_name the host already owns). check-pack-static.py reads text and server-compat.sh
# reads requires.json; neither compiles a script. gs-cloud's publish_pack.sh has a boot gate,
# but a release zip does not pass through it. This runs the same probe (gs-cloud
# tools/pack_boot_test.sh) on the zip: every script compiles on a host built at the addons.lock
# tags of the server release the pack will meet, game.yml's module and scenes load.
#
# --compat-out DIR   the directory server-compat.sh wrote (SERVER_COMPAT_OUT): <DIR>/ref and
#                    <DIR>/addons.lock. Without an addons.lock there is no server to judge
#                    against (server-compat was off): the step says so and passes.
# --gs-cloud DIR     a gs-cloud checkout (tools/publish_pack.sh, tools/pack_boot_test.sh)
# --siblings DIR     clone the addons and the server from DIR/<repo> instead of GitHub (tests, a dev box)
#
# A pack with no game.yml is not a game pack: nothing to boot, it passes. Exit 0 boots or nothing to
# boot, 1 does not boot, 2 could not judge (a release does not go out unjudged either).
#
# Environment: GODOT (the runtime), DEPS_TOKEN (private clones, never printed), SERVER_REPO,
# GS_OWNER, GAME_OWNER as for server-compat.sh.
set -uo pipefail
PACK="${1:-}"; shift || true
COMPAT=""; CLOUD=""; SIBLINGS=""
while [ $# -gt 0 ]; do
    case "$1" in
        --compat-out) COMPAT="${2:-}"; shift 2 ;;
        --gs-cloud) CLOUD="${2:-}"; shift 2 ;;
        --siblings) SIBLINGS="${2:-}"; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
[ -f "$PACK" ] && [ -n "$COMPAT" ] && [ -d "$CLOUD/tools" ] \
    || { echo "usage: $0 <pack.zip> --compat-out DIR --gs-cloud DIR [--siblings DIR]" >&2; exit 2; }
if [ ! -f "$COMPAT/addons.lock" ]; then
    echo "  --   no server addons.lock ($COMPAT): server-compat did not run, so there is no server to boot the pack on"
    exit 0
fi
# Listed first: grep -q ending the pipe early would fail it under pipefail.
LISTING="$(unzip -Z1 "$PACK")"
grep -qx 'game.yml' <<<"$LISTING" \
    || { echo "  --   $(basename "$PACK") has no game.yml; not a game pack, nothing to boot"; exit 0; }

SERVER_REPO="${SERVER_REPO:-gamespice-platform/server-deploy}"
GS_OWNER="${GS_OWNER:-gamespice-platform}"
GAME_OWNER="${GAME_OWNER:-zees-games}"
REF="$(tr -d '[:space:]' < "$COMPAT/ref")"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
SIB="$W/sib"; mkdir -p "$SIB"

# clone NAME OWNER/REPO REF: depth 1 at a tag, which keeps the tag ref check-pinned.sh looks up.
clone() {
    local name="$1" remote="$2" ref="$3" url
    if [ -n "$SIBLINGS" ]; then url="$SIBLINGS/$name"
    else url="https://${DEPS_TOKEN:+x-access-token:$DEPS_TOKEN@}github.com/$remote.git"; fi
    git clone --quiet --depth 1 --branch "$ref" "$url" "$SIB/$name" >/dev/null 2>"$W/err" \
        || { echo "  FAIL  could not clone $name at $ref" >&2; sed "s#${DEPS_TOKEN:-@@no-token@@}#***#g" "$W/err" | tail -3 >&2; return 1; }
}

clone gs-server-deploy "$SERVER_REPO" "$REF" || exit 2
cp "$COMPAT/addons.lock" "$SIB/gs-server-deploy/addons.lock"
bad=0
while IFS=$'\t' read -r repo tag; do
    case "$repo" in ''|\#*) continue ;; esac
    case "$repo" in gs-*) remote="$GS_OWNER/${repo#gs-}" ;; *) remote="$GAME_OWNER/$repo" ;; esac
    # gs-<name> addons live at $GS_OWNER/<name>, but some keep the gs- prefix and live under the
    # game owner (gs-radio, gs-trail): try the second path before failing.
    clone "$repo" "$remote" "$tag" 2>/dev/null || { rm -rf "${SIB:?}/$repo"; clone "$repo" "$GAME_OWNER/$repo" "$tag"; } || bad=1
done < "$COMPAT/addons.lock"
[ $bad -eq 0 ] || exit 2

mkdir "$W/src"; unzip -q "$PACK" -d "$W/src"
. "$(dirname "$0")/lib-gs-core.sh"
link_gs_core "$CLOUD" "$W/src" "${GS_CORE:-}" || exit 2
trap 'rm -rf "$W"; [ -z "$GS_CORE_LINK" ] || rm -f "$GS_CORE_LINK"' EXIT
export GS_PACK_BOOT_CACHE="$W/cache"
# The same dry-run build publish_pack.sh boots (manifest and objects, nothing sent), then the same probe.
bash "$CLOUD/tools/publish_pack.sh" --dry-run --no-import --source "$W/src" --id pack-boot --version 0.0.0 --out "$W/out" >"$W/dry.log" 2>&1 \
    || { tail -15 "$W/dry.log" >&2; echo "  FAIL  the dry-run build of the pack failed (above); the pack was not judged" >&2; exit 2; }
rc=0
bash "$CLOUD/tools/pack_boot_test.sh" "$W/out" "$SIB/gs-server-deploy/addons.lock" || rc=$?
case $rc in
    0) echo "  ok    $(basename "$PACK") boots mounted on gs-server-deploy $REF" ;;
    1) echo "  FAIL  $(basename "$PACK") does not boot mounted on gs-server-deploy $REF (above)" ;;
    *) echo "  FAIL  the boot gate could not judge $(basename "$PACK") (exit $rc, above); a release does not go out unjudged" ;;
esac
exit $rc
