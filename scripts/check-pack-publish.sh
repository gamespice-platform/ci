#!/usr/bin/env bash
#
# Refuse a pack the publisher would refuse: run gs-cloud's publish_pack.sh --dry-run on the built zip.
#
#   scripts/check-pack-publish.sh <pack.zip> --gs-cloud DIR
#
# WHY EVERY PACK, NOT ONLY A GAME PACK
#
# check-pack-boot.sh dry-runs the publisher too, but only for a game pack (a zip with game.yml) and only
# once server-compat is satisfied. A weapon or map pack never reached the publisher before its tag: a
# groups.json rule that matched nothing (a rebake renamed the files) passed CI and the release, and the
# publish to the CDN was refused ("Group rule ... matches nothing in the pack"). The CDN stayed on the
# old version while locks and floors moved on. This is the same dry-run build (manifest and objects,
# nothing sent, no token), on every pack, whatever server-compat said.
#
# Exit 0 the publisher accepts the pack, 1 it refuses it (a CODE_INVALID refusal in the log), 2 could
# not judge (no publisher, the build died for another reason: the tail of the log says why), 3 the publisher
# itself does not compile (a CI setup or gs-cloud defect, so it fails even where "not judged" only warns).
#
# Environment: GODOT (the runtime publish_pack.sh runs); GS_CORE (the caller's addons/gs_core, linked into the
# gs-cloud checkout when that has none: see scripts/lib-gs-core.sh; the pack's own addons/gs_core otherwise).
set -uo pipefail
PACK="${1:-}"; shift || true
CLOUD=""
while [ $# -gt 0 ]; do
    case "$1" in
        --gs-cloud) CLOUD="${2:-}"; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
[ -f "$PACK" ] && [ -f "$CLOUD/tools/publish_pack.sh" ] \
    || { echo "usage: $0 <pack.zip> --gs-cloud DIR (with tools/publish_pack.sh)" >&2; exit 2; }

. "$(dirname "$0")/lib-gs-core.sh"
W="$(mktemp -d)"; GS_CORE_LINK=""; trap 'rm -rf "$W"; [ -z "$GS_CORE_LINK" ] || rm -f "$GS_CORE_LINK"' EXIT
mkdir "$W/src"; unzip -q "$PACK" -d "$W/src" </dev/null || { echo "  FAIL  could not unzip $(basename "$PACK")" >&2; exit 2; }
link_gs_core "$CLOUD" "$W/src" "${GS_CORE:-}" || exit 2
rc=0
bash "$CLOUD/tools/publish_pack.sh" --dry-run --no-import --source "$W/src" --id pack-gate --version 0.0.0 --out "$W/out" >"$W/dry.log" 2>&1 || rc=$?
if [ "$rc" = 0 ]; then
    echo "  ok   the publisher accepts $(basename "$PACK") (dry run)"
    exit 0
fi
tail -15 "$W/dry.log" >&2
if grep -q 'SCRIPT ERROR: Parse Error' "$W/dry.log"; then
    grep -m3 'SCRIPT ERROR: Parse Error' "$W/dry.log" >&2
    echo "  FAIL  the publisher does not compile (above): the pack was not judged" >&2
    exit 3
fi
# A refusal of the pack itself is CODE_INVALID (groups.json, sides.json, a path that is not a pack path).
if grep -qE 'CODE_INVALID|matches nothing|is not a pack path|[Rr]efus' "$W/dry.log"; then
    echo "  FAIL  the publisher refuses $(basename "$PACK") (above): the publish after the tag would fail" >&2
    exit 1
fi
echo "  FAIL  the publisher dry run died (exit $rc, above); the pack was not judged" >&2
exit 2
