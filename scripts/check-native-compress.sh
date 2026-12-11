#!/usr/bin/env bash
# The native compress gate: can a release export compress an image at runtime? The official release templates cannot (no BC
# compressor outside editor builds), so every texture a game compresses at runtime ships raw; scripts/build-native-templates.sh
# builds templates that can (betsy, GPU, Forward+/Mobile). Two checks, exit 1 on a template that fails either:
#
#   check-native-compress.sh --static TEMPLATE...
#       the template carries betsy (its shader-error string is in the binary). Any platform, no Godot, no GPU; the only check
#       a Windows .exe gets on a Linux box.
#   check-native-compress.sh --run LINUX_TEMPLATE [--godot BIN] [--work DIR] [-- ENGINE_ARGS...]
#       export ci/native/compress-probe with the template as its release template, run it, and pass only on its
#       "COMPRESS_PROBE result=pass" line and exit 0. Needs a Vulkan device (a GPU box, or Mesa's lavapipe); with none the
#       probe falls back to Compatibility and fails, which is right: nothing compresses there either.
#
# Exit 0 pass, 1 fail, 2 usage or not judged (export failed, no Godot).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
probe=$here/../ci/native/compress-probe
MARK="Betsy BC1 compress shader"

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ $# -ge 2 ]] || usage
mode=$1; shift

if [[ $mode == --static ]]; then
	rc=0
	for t in "$@"; do
		[[ -s $t ]] || { echo "native-compress: $t: missing" >&2; exit 2; }
		if LC_ALL=C grep -aqF "$MARK" "$t"; then
			echo "native-compress: PASS static $(basename "$t"): betsy compressor present"
		else
			echo "native-compress: FAIL static $(basename "$t"): no BC compressor (official template?), textures would ship raw"
			rc=1
		fi
	done
	exit "$rc"
fi

[[ $mode == --run ]] || usage
template=$(readlink -f "$1"); shift
godot=${GODOT:-godot} work="" args=()
while [[ $# -gt 0 ]]; do
	case $1 in
		--godot) godot=$2; shift 2 ;;
		--work) work=$2; shift 2 ;;
		--) shift; args=("$@"); break ;;
		*) usage ;;
	esac
done
[[ -x $template ]] || { echo "native-compress: $template: not an executable template" >&2; exit 2; }
command -v "$godot" >/dev/null || { echo "native-compress: no Godot at '$godot' (set GODOT or --godot)" >&2; exit 2; }
if [[ -z $work ]]; then work=$(mktemp -d); trap 'rm -rf "$work"' EXIT; fi
mkdir -p "$work/project" "$work/out"
cp "$probe"/project.godot "$probe"/probe.gd "$probe"/probe.tscn "$work/project/"
cat > "$work/project/export_presets.cfg" <<CFG
[preset.0]

name="Linux"
platform="Linux"
runnable=true
export_filter="all_resources"
export_path=""

[preset.0.options]

custom_template/debug=""
custom_template/release="$template"
binary_format/embed_pck=false
texture_format/s3tc_bptc=true
texture_format/etc2_astc=false
binary_format/architecture="x86_64"
CFG
"$godot" --headless --path "$work/project" --import > "$work/import.log" 2>&1 < /dev/null || true
if ! timeout -k 10 600 "$godot" --headless --path "$work/project" --export-release Linux "$work/out/probe.x86_64" \
		> "$work/export.log" 2>&1 < /dev/null || [[ ! -x $work/out/probe.x86_64 ]]; then
	echo "native-compress: export failed (not judged), tail of the log:" >&2
	tail -15 "$work/export.log" >&2
	exit 2
fi
set +e
out=$(timeout -k 10 120 "$work/out/probe.x86_64" "${args[@]}" 2>&1 < /dev/null)
code=$?
set -e
grep -E '^COMPRESS_PROBE' <<<"$out" || true
if [[ $code == 0 ]] && grep -qx 'COMPRESS_PROBE result=pass' <<<"$out"; then
	echo "native-compress: PASS run $(basename "$template")"
	exit 0
fi
grep -E 'ERROR' <<<"$out" | head -5 >&2 || true
echo "native-compress: FAIL run $(basename "$template") (exit $code): the release export cannot compress"
exit 1
