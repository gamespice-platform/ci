#!/usr/bin/env bash
# shellcheck disable=SC2034  # GS_CORE_LINK is read by the sourcing script
# Sourced by check-pack-publish.sh and check-pack-boot.sh.
#
# gs-cloud's publisher runs from the gs-cloud checkout's own Godot project, and its scripts use gs_core classes
# (GSPaths, ...). gs-cloud does not track addons/gs_core (a separate repository, git-ignored; a dev box symlinks it),
# so a CI checkout of gs-cloud has none and the CLI died on "Identifier GSPaths not declared" before it judged
# anything (FC v0.1.114, ZZ v0.1.55, 2026-12-11). It is not a --no-import problem: publish_pack.sh imports gs-cloud's
# own project whatever --no-import says; the import just had no gs_core to find.
#
# link_gs_core CLOUD PACK_SRC [GS_CORE_DIR]: give CLOUD an addons/gs_core when it has none, from GS_CORE_DIR (the
# caller's resolved addons/gs_core), else from the unzipped pack. Sets GS_CORE_LINK to the link made (empty if none)
# so the caller can remove it. With nowhere to take gs_core from it warns and links nothing: a real publisher then
# fails loudly (exit 2, "not judged"), a stub publisher does not care.
link_gs_core() {
    local cloud="$1" src="$2" core="${3:-}"
    GS_CORE_LINK=""
    [ -d "$cloud/addons/gs_core" ] && return 0
    [ -n "$core" ] && [ -d "$core" ] || core="$src/addons/gs_core"
    [ -d "$core" ] || { echo "  warn  $cloud has no addons/gs_core and none was given (GS_CORE=DIR) or packed: a real publisher cannot run" >&2; return 0; }
    mkdir -p "$cloud/addons" && ln -s "$(cd "$core" && pwd)" "$cloud/addons/gs_core" || return 2
    GS_CORE_LINK="$cloud/addons/gs_core"
}
