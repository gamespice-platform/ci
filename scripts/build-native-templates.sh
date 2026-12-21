#!/usr/bin/env bash
# Build the Godot 4.7.2 desktop release templates (Windows x86_64, Linux x86_64) with runtime BC compression.
#   scripts/build-native-templates.sh [--platforms "windows linux"] [--profile bc|perf] [--jobs N] [--work DIR] [--out DIR]
# gpu-offload: ok   (heavy hands it to the build box; pass --out as a path inside the checkout to get the binaries back)
# Why: the official 4.7.2 release templates have no S3TC compressor. etcpak registers
# Image::_image_compress_bc_func only under TOOLS_ENABLED, and betsy (the GPU compressor) is left out of
# templates unless betsy_export_templates=yes. So a runtime Image.compress(COMPRESS_S3TC) in an exported
# game fails ("_image_compress_bc_func is null") and every texture a game decodes at runtime (map
# materials loaded from source files) stays raw in VRAM. This build turns betsy on: Image::_image_compress_bc_rd_func, used
# first while rendering/textures/vram_compression/compress_with_gpu is true (the default), BC1/BC3/BC4/BC5
# on the GPU through a local RenderingDevice (Forward+ and Mobile, Vulkan or D3D12). Under Compatibility or
# --headless there is no RenderingDevice and the image stays raw, as it does on the stock template.
# Everything else matches the official build: production=yes (LTO), D3D12 (Mesa NIR, Agility SDK, PIX),
# ANGLE, WinRT and AccessKit, each fetched by the engine's own pinned misc/scripts/install_*.py.
# Run it on a build machine with many cores, not a shared dev box, with nice:
#   nice -n 15 scripts/build-native-templates.sh --work /fast/disk/template-build
# Needs: build-essential, pkg-config, the X11/Wayland/ALSA/Pulse/udev dev headers for Linux, and
# g++-mingw-w64-x86-64-posix for Windows (x86_64-w64-mingw32-g++ must be the posix variant).
# Output in OUT (default $WORK/out): windows_release_x86_64.exe, windows_release_x86_64_console.exe,
# linux_release.x86_64, version.txt, BUILD.txt (flags, compiler, per-target build seconds), SIZES.txt (vs the
# official templates when OFFICIAL_DIR has them), SHA256SUMS. A drop-in for fetch-export-templates.sh's cache
# directory. It never installs or publishes anything. docs/native-template.md has the measurements.
# --profile perf (default bc): the same build for x86-64-v2 (SSE4.2/POPCNT, every x86-64 CPU since about 2009; no
# AVX/FMA, so float results match the stock build) with the modules a desktop game never reaches turned off
# (PERF_DISABLED_MODULES). A release target already compiles with optimize=speed (-O3) and production=yes LTO. Its own default WORK, so the
# two object caches never rebuild each other. Whether it is faster is a per-game measurement: docs/native-template.md.
set -euo pipefail
GODOT_TAG=4.7.2-stable
GODOT_COMMIT_PREFIX=ed1daf0bf
SCONS_VERSION=4.9.1
WORK="${WORK:-}"
PROFILE="bc"
OUT=""
JOBS="$(nproc)"
PLATFORMS="windows linux"
OFFICIAL_DIR="${OFFICIAL_DIR:-$HOME/.local/share/godot/export_templates/4.7.2.stable}"
while [ $# -gt 0 ]; do
    case $1 in
        --platforms) PLATFORMS=${2:?"windows linux"}; shift 2 ;;
        --jobs) JOBS=${2:?N}; shift 2 ;;
        --profile) PROFILE=${2:?bc|perf}; shift 2 ;;
        --work) WORK=${2:?DIR}; shift 2 ;;
        --out) OUT=${2:?DIR}; shift 2 ;;
        *) echo "build-native-templates: unknown argument '$1'" >&2; exit 2 ;;
    esac
done
case $PROFILE in bc) suffix= ;; perf) suffix=-perf ;; *) echo "build-native-templates: unknown profile '$PROFILE'" >&2; exit 2 ;; esac
# A build box keeps its large disk at /mnt/fast; the home disk is the fallback.
if [ -z "$WORK" ]; then
    if [ -d /mnt/fast ] && [ -w /mnt/fast ]; then WORK=/mnt/fast/template-build$suffix; else WORK=$HOME/native-template-build$suffix; fi
fi
OUT=${OUT:-$WORK/out}
mkdir -p "$WORK" "$OUT"
OUT=$(cd "$OUT" && pwd)
cd "$WORK"

# bc: the one switch that differs from the official build.
COMMON=(target=template_release production=yes debug_symbols=no betsy_export_templates=yes)
# perf: modules no desktop game here reaches at runtime (editor-only bakers, XR, video, camera, UPnP, JSON-RPC, FBX
# import, C#, interactive music). WebRTC and VisualShader stay: games probe for the first and may ship the second.
PERF_DISABLED_MODULES="mono openxr webxr mobile_vr camera theora upnp jsonrpc xatlas_unwrap lightmapper_rd objectdb_profiler fbx interactive_music"
if [ "$PROFILE" = perf ]; then
    COMMON+=("ccflags=-march=x86-64-v2" "linkflags=-march=x86-64-v2")
    for m in $PERF_DISABLED_MODULES; do COMMON+=("module_${m}_enabled=no"); done
fi

[ -d venv ] || python3 -m venv venv
venv/bin/pip install -q "scons==$SCONS_VERSION"
export PATH="$WORK/venv/bin:$PATH"

[ -d godot ] || git clone -q --branch "$GODOT_TAG" --depth 1 https://github.com/godotengine/godot.git godot
head=$(git -C godot rev-parse HEAD)
case $head in "$GODOT_COMMIT_PREFIX"*) ;; *) echo "build-native-templates: godot is at $head, expected $GODOT_COMMIT_PREFIX*" >&2; exit 3 ;; esac
[ -z "$(git -C godot status --porcelain --untracked-files=no)" ] || { echo "build-native-templates: the godot tree has local changes" >&2; exit 3; }

{
    echo "godot $GODOT_TAG ($head) scons $SCONS_VERSION jobs $JOBS profile $PROFILE"
    echo "flags: ${COMMON[*]}"
} > "$OUT/BUILD.txt"

build() {    # <platform> <scons args...>
    local p=$1 t0; shift
    t0=$(date +%s)
    (cd godot && scons platform="$p" arch=x86_64 "${COMMON[@]}" "$@" -j"$JOBS")
    echo "$p: $(( $(date +%s) - t0 )) s  ($*)" >> "$OUT/BUILD.txt"
}

dep() {    # <dir under bin/build_deps> <misc/scripts/install_*.py>: the engine's own pinned dependency fetch, once
    if [ ! -d "godot/bin/build_deps/$1" ]; then (cd godot && python3 "misc/scripts/$2"); fi
}

for p in $PLATFORMS; do
    case $p in
        windows)
            cxx=$(readlink -f "$(command -v x86_64-w64-mingw32-g++)")
            case $cxx in *posix*) ;; *) echo "build-native-templates: x86_64-w64-mingw32-g++ is $cxx; Godot needs the posix thread model (update-alternatives)" >&2; exit 4 ;; esac
            echo "windows compiler: $(x86_64-w64-mingw32-g++ --version | head -1)" >> "$OUT/BUILD.txt"
            dep mesa-x86_64-gcc install_d3d12_sdk_windows.py
            dep accesskit install_accesskit.py
            dep angle-x86_64-gcc install_angle.py
            dep winrt_mingw install_winrt.py
            build windows use_mingw=yes d3d12=yes   # angle_libs/mesa_libs: the absolute bin/build_deps defaults (a relative path resolves against the SConscript dir)
            cp godot/bin/godot.windows.template_release.x86_64.exe "$OUT/windows_release_x86_64.exe"
            cp godot/bin/godot.windows.template_release.x86_64.console.exe "$OUT/windows_release_x86_64_console.exe"
            ;;
        linux)
            echo "linux compiler: $(g++ --version | head -1), glibc $(ldd --version | head -1 | awk '{print $NF}')" >> "$OUT/BUILD.txt"
            dep accesskit install_accesskit.py
            build linuxbsd
            cp godot/bin/godot.linuxbsd.template_release.x86_64 "$OUT/linux_release.x86_64"
            ;;
        *) echo "build-native-templates: unknown platform '$p'" >&2; exit 2 ;;
    esac
done
echo "${GODOT_TAG/-/.}" > "$OUT/version.txt"

{
    printf '%-38s %12s %12s\n' file official custom
    for f in windows_release_x86_64.exe windows_release_x86_64_console.exe linux_release.x86_64; do
        [ -f "$OUT/$f" ] || continue
        o=-; [ -f "$OFFICIAL_DIR/$f" ] && o=$(stat -L -c %s "$OFFICIAL_DIR/$f")
        printf '%-38s %12s %12s\n' "$f" "$o" "$(stat -c %s "$OUT/$f")"
    done
} | tee "$OUT/SIZES.txt"
cat "$OUT/BUILD.txt"
(cd "$OUT" && sha256sum ./*release* version.txt > SHA256SUMS && cat SHA256SUMS)
