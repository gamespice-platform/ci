<p align="right"><a href="../README.md">← Back to README</a></p>

# Custom native release templates (runtime BC compression)

The official Godot 4.7.2 Windows and Linux release templates cannot compress an image at runtime. etcpak, the CPU BC compressor, registers `Image::_image_compress_bc_func` only in editor builds (`TOOLS_ENABLED`), and betsy, the GPU compressor, is left out of templates unless the build sets `betsy_export_templates=yes`. A game that builds textures at runtime and calls `Image.compress(COMPRESS_S3TC)` gets `_image_compress_bc_func is null` and keeps the texture raw in VRAM. A raw RGBA8 texture is 4 times the size of BC3 (DXT5) and 8 times the size of BC1.

`scripts/build-native-templates.sh` builds both templates from the pinned tag with the stock `betsy_export_templates=yes` option and no engine patch. Everything else matches the official build: `production=yes` (LTO), D3D12 with Mesa NIR, the Agility SDK and PIX, ANGLE, WinRT and AccessKit. Each dependency is fetched by the engine's own pinned `misc/scripts/install_*.py`. Windows is cross-compiled with mingw-w64 (the posix thread model).

    nice -n 15 scripts/build-native-templates.sh --work /fast/disk/template-build --jobs 24

The output goes to `$WORK/out`: `windows_release_x86_64.exe`, `windows_release_x86_64_console.exe`, `linux_release.x86_64`, `version.txt`, `BUILD.txt` (flags, compilers, seconds per target), `SIZES.txt` and `SHA256SUMS`. Copy `out/` into a template directory and it works as a drop-in. The script never installs or publishes anything. `$WORK/godot` is the cache: a second run on the same work directory rebuilds only what changed.

## What works where

- betsy runs on a local `RenderingDevice`, so a game gets compressed textures under Forward+ or Mobile (Vulkan, or D3D12 on Windows). It compresses to BC1 (RGB), BC3 (RGBA), BC4 and BC5.
- Under Compatibility (OpenGL) and `--headless` there is no RenderingDevice, so the image stays raw, exactly as on the stock template. Covering those would need an engine patch that registers etcpak outside `TOOLS_ENABLED`. This build does not do that.
- The Linux template links against the glibc of the build machine. The build was done on Debian 13 (glibc 2.41), which is a newer floor than the official template's.

## The gate

`scripts/check-native-compress.sh` fails a template that cannot compress:

- `--static TEMPLATE...` greps for betsy's shader string in the binary. It works for any platform with no Godot and no GPU, and it is the only check a Windows `.exe` gets on a Linux box.
- `--run LINUX_TEMPLATE` exports `ci/native/compress-probe` with that template, runs it, and passes only on exit 0 plus a `COMPRESS_PROBE result=pass` line. The probe is one scene that compresses a 4x4 RGB image and a 4x4 RGBA image with `COMPRESS_S3TC`. It needs a Vulkan device.

## Measurements (2026-12-11, 24 jobs on a 40-core build VM)

| | official 4.7.2 | custom | change |
|---|---|---|---|
| `linux_release.x86_64` | 73,519,416 | 80,910,376 | +7.4 MB (+10.1%) |
| `windows_release_x86_64.exe` | 109,268,480 | 107,121,664 | -2.1 MB (-2.0%; Debian mingw-w64 GCC 14, cause not investigated) |
| build time, cold | | Windows 611 s, Linux 443 s | about 18 min plus about 1 min of dependency fetch; a no-change rebuild is about 1 min |

Gate, exported probe on an RTX 2070 (Vulkan, Forward+):

| template | `--static` | probe |
|---|---|---|
| official | FAIL (both) | `s3tc_rgb err=Unavailable compressed=false`, `s3tc_rgba err=Unavailable compressed=false`, `result=fail`, exit 1 |
| custom | PASS (both) | `s3tc_rgb err=OK compressed=true format=17`, `s3tc_rgba err=OK compressed=true format=19`, `result=pass`, exit 0 |

## The perf profile

`--profile perf` builds the same templates for `-march=x86-64-v2` (SSE4.2 and POPCNT; no AVX or FMA, so float results match the official build, which matters for lockstep netcode) and with the modules that register no engine class turned off (`PERF_DISABLED_MODULES`: mono, camera, xatlas_unwrap, objectdb_profiler). It has its own default work directory (`template-build-perf`). A release target already builds with `optimize=speed` (`-O3`) and `production=yes` (LTO), so the profile has no other levers.

The script carries a `# gpu-offload: ok` marker, so `hv <checkout> local bash scripts/build-native-templates.sh ... --out out-perf` runs it on the build box and copies `out-perf/` back. An LTO link of the Linux template peaks at about 9 GB, more than the 6 GB a suite job gets (it is killed with rc 143), so raise the cap and pin the box: `env GPU_BOX=<build box> GPU_SUITE_MAX_GB=24`. Without the pin, a killed job falls back to the local queue.

Do not turn off a module that registers classes, even one the game never uses (openxr, webxr, mobile_vr, theora, upnp, jsonrpc, fbx, interactive_music). A Rust GDExtension built with godot-rust looks up every class of the engine API when it loads and panics on the first one missing (`Failed to load class method OpenXRExtensionWrapper::get_openxr_api`). The game still starts, on its script fallbacks, so a benchmark compares two different programs. Before trusting a measurement, check that the log has no `Failed to load class method` line.

Not done here: a runtime gate for the Windows template (it needs a Windows box), publishing the templates, and switching `fetch-export-templates.sh` to them.
