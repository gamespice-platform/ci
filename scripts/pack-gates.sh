#!/usr/bin/env bash
#
# Build the pack release.yml would build and run its two artifact gates on it, before a tag.
#
#   scripts/pack-gates.sh <project-dir> [options]
#
#   --compat strict|advisory|off   server-compat.sh: strict fails (default), advisory warns
#                                  (a ::warning:: annotation and a step-summary line, exit 0),
#                                  off skips it
#   --deny REGEX                   release.yml's `pack-deny`
#   --exclude-dirs "A B"           release.yml's `pack-exclude-dirs`
#   --owned-addons                 release.yml's `pack-owned-addons`
#   --host-lock PATH               release.yml's `host-lock` (relative to the project)
#   --from-release-yml             read the inputs above from the project's
#                                  .github/workflows/release.yml (the job that calls release.yml)
#   --gs-cloud DIR                 a gs-cloud checkout: also boot the pack on the server
#                                  server-compat judged (check-pack-boot.sh, as release.yml does).
#                                  Runs only when server-compat is on and was satisfied; without
#                                  --gs-cloud the boot gate is skipped (strict: an error)
#   --siblings DIR                 passed to check-pack-boot.sh (tests, a dev box)
#   --no-boot                      release.yml's `pack-boot: false`
#   --no-import                    the project is already imported (validate.yml's check.sh did it)
#
# WHY. release.yml refuses a pack that fails check-pack-static.py or server-compat.sh, and
# runs only after the tag is pushed, so a red release was found an hour after tagging.
# validate.yml calls this on every push: the static gate is a real defect that always fails
# the release (hard); server-compat is `advisory` there because an addon that is not yet
# tagged is the normal state of main and only blocks at tag time. scripts/pre-tag.sh runs
# it strict. The boot gate (a script that does not compile) is hard whenever it ran and
# said the pack does not boot; "could not judge" is a warning in advisory, an error in strict.
# The pack is built by the same package.sh with the same flags release.yml
# passes; release.yml itself is unchanged and stays the final authority.
#
# Environment: GODOT (the runtime, default `godot`), DEPS_TOKEN (server-compat, private repos).
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="${1:-}"
[ -n "$PROJECT" ] && [ -d "$PROJECT" ] || { echo "usage: $0 <project-dir> [options]" >&2; exit 2; }
shift
PROJECT="$(cd "$PROJECT" && pwd)"
# A caller on an older validate.yml passes no GS_CORE: the publisher takes the project's own.
[ -n "${GS_CORE:-}" ] || export GS_CORE="$PROJECT/addons/gs_core"

COMPAT=strict DENY="" EXCLUDE="" OWNED=0 HOST_LOCK_IN="" IMPORT=1 FROM_YML=0 CLOUD="" SIBLINGS="" BOOT=1
while [ $# -gt 0 ]; do
    case "$1" in
        --compat) COMPAT="${2:-}"; shift 2 ;;
        --deny) DENY="${2:-}"; shift 2 ;;
        --exclude-dirs) EXCLUDE="${2:-}"; shift 2 ;;
        --owned-addons) OWNED=1; shift ;;
        --host-lock) HOST_LOCK_IN="${2:-}"; shift 2 ;;
        --from-release-yml) FROM_YML=1; shift ;;
        --gs-cloud) CLOUD="${2:-}"; shift 2 ;;
        --siblings) SIBLINGS="${2:-}"; shift 2 ;;
        --no-boot) BOOT=0; shift ;;
        --no-import) IMPORT=0; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
case "$COMPAT" in strict|advisory|off) ;; *) echo "--compat: strict|advisory|off" >&2; exit 2 ;; esac

if [ "$FROM_YML" = 1 ]; then
    yml="$PROJECT/.github/workflows/release.yml"
    [ -f "$yml" ] || { echo "no $yml" >&2; exit 2; }
    # One line per input: pack, deny, exclude, owned, host-lock, server-compat.
    mapfile -t got < <(python3 - "$yml" <<'PY'
import sys, yaml
doc = yaml.safe_load(open(sys.argv[1]))
w = {}
for job in (doc.get("jobs") or {}).values():
    if "release.yml" in str(job.get("uses", "")):
        w = job.get("with") or {}
for k, d in (("pack", False), ("pack-deny", ""), ("pack-exclude-dirs", ""),
             ("pack-owned-addons", False), ("host-lock", ""), ("server-compat", True), ("pack-boot", True)):
    v = w.get(k, d)
    print(str(v).lower() if isinstance(v, bool) else v)
PY
)
    [ "${got[0]:-}" = true ] || { echo "release.yml does not set pack: true: no pack, nothing to check"; exit 0; }
    DENY="${got[1]}"; EXCLUDE="${got[2]}"
    [ "${got[3]}" = true ] && OWNED=1
    HOST_LOCK_IN="${got[4]}"
    [ "${got[5]}" = false ] && COMPAT=off
    [ "${got[6]}" = false ] && BOOT=0
fi

GODOT="${GODOT:-godot}"
if [ "$IMPORT" = 1 ]; then
    echo "importing $PROJECT" >&2
    timeout 600 "$GODOT" --headless --path "$PROJECT" --import >/dev/null 2>&1 || true
fi

OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
args=(--pack)
for d in $EXCLUDE; do args+=(--exclude-dir "$d"); done
[ "$OWNED" = 1 ] && args+=(--pack-owned-addons)
[ -n "$HOST_LOCK_IN" ] && args+=(--host-lock "$PROJECT/$HOST_LOCK_IN")
"$HERE/package.sh" "$PROJECT" 0.0.0-pregate --out "$OUT/dist" --name "$(basename "$PROJECT")" "${args[@]}" >/dev/null \
    || { echo "::error::the pack did not build (package.sh --pack failed)"; exit 1; }

shopt -s nullglob
zips=("$OUT"/dist/*-pack.zip)
[ "${#zips[@]}" -gt 0 ] || { echo "::error::package.sh --pack made no pack zip"; exit 1; }

rc=0
sargs=()
[ -n "$DENY" ] && sargs+=(--deny "$DENY")
python3 "$HERE/check-pack-static.py" "${sargs[@]}" "${zips[@]}" || { echo "::error::pack-static gate failed: release.yml would refuse this pack"; rc=1; }

note() { [ -n "${GITHUB_STEP_SUMMARY:-}" ] && printf '%s\n' "$1" >> "$GITHUB_STEP_SUMMARY"; return 0; }
# The publisher's own refusal (a dead groups.json rule, a bad sides.json), on every pack and whatever
# server-compat says: release.yml runs the same dry run before the release exists.
if [ -n "$CLOUD" ]; then
    for z in "${zips[@]}"; do
        prc=0
        "$HERE/check-pack-publish.sh" "$z" --gs-cloud "$CLOUD" || prc=$?
        if [ "$prc" = 1 ]; then
            echo "::error::publisher gate failed: the publisher would refuse this pack after the tag"; rc=1
        elif [ "$prc" = 3 ]; then
            echo "::error::publisher gate failed: the publisher does not compile (parse error above)"; rc=1
        elif [ "$prc" != 0 ]; then
            if [ "$COMPAT" = strict ]; then
                echo "::error::publisher gate could not judge the pack: release.yml would refuse it"; rc=1
            else
                echo "::warning::publisher gate could not judge the pack (exit $prc); it blocks at tag time"
                note "**publisher dry run (advisory):** not judged (exit $prc)."
            fi
        fi
    done
elif [ "$COMPAT" = strict ]; then
    echo "::error::the publisher dry run release.yml runs cannot be judged without --gs-cloud"; rc=1
fi
if [ "$COMPAT" != off ]; then
    log="$OUT/compat.log"
    export SERVER_COMPAT_OUT="$OUT/server-compat"
    crc=0
    for z in "${zips[@]}"; do "$HERE/server-compat.sh" "$z" >>"$log" 2>&1 || crc=1; done
    cat "$log"
    if [ "$crc" = 1 ]; then
        reason="$(grep -v '^\s*$' "$log" | tail -1 | sed 's/^ *//')"
        if [ "$COMPAT" = strict ]; then
            echo "::error::server-compat gate failed: the newest released server cannot run this pack"
            rc=1
        else
            echo "::warning::server-compat: no released server can run this pack yet ($reason). Normal on main; it blocks at tag time (scripts/pre-tag.sh, release.yml)."
            note "**server-compat (advisory):** not satisfied: $reason. Tag the addon, bump and release the server first."
        fi
    else
        note "server-compat: ok"
        if [ "$BOOT" = 1 ]; then
            if [ -z "$CLOUD" ]; then
                echo "::warning::pack boot gate skipped: no --gs-cloud checkout given"
                [ "$COMPAT" = strict ] && { echo "::error::the boot gate release.yml runs cannot be judged without --gs-cloud (or pack-boot: false)"; rc=1; }
            else
                bargs=(--compat-out "$SERVER_COMPAT_OUT" --gs-cloud "$CLOUD")
                [ -n "$SIBLINGS" ] && bargs+=(--siblings "$SIBLINGS")
                for z in "${zips[@]}"; do
                    brc=0
                    "$HERE/check-pack-boot.sh" "$z" "${bargs[@]}" || brc=$?
                    if [ "$brc" = 1 ]; then
                        echo "::error::pack boot gate failed: release.yml would refuse this pack"; rc=1
                    elif [ "$brc" != 0 ]; then
                        if [ "$COMPAT" = strict ]; then
                            echo "::error::pack boot gate could not judge the pack: release.yml would refuse it"; rc=1
                        else
                            echo "::warning::pack boot gate could not judge the pack (exit $brc); it blocks at tag time"
                            note "**pack boot (advisory):** not judged (exit $brc)."
                        fi
                    fi
                done
            fi
        fi
    fi
fi
exit $rc
