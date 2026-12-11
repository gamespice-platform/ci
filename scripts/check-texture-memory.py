#!/usr/bin/env python3
"""Texture memory: a texture of 2048 px or more imported uncompressed (lossless, lossy or VRAM uncompressed).

    scripts/check-texture-memory.py [--update|--init] [--baseline F] [--top N] <project-dir>

The fleet's project.godot sets importer_defaults texture detect_3d/compress_to = 0, so the editor
never moves a material texture to VRAM compression by itself: unless its .import says
compress/mode=2 (VRAM compressed) or 4 (Basis Universal), a texture stays RGBA8/RGB8/L8 in memory,
4 to 8 times its compressed size (VRAM on a client, RAM headless). 2026-11-30: mg-look-at-me's
4096 px witch set held ~175 MB this way and perf-smoke mem_mb went 537 -> 697 MB.
Addon imports (addons/*/, tracked in the addon repos and in games that vendor one) count too: fc-weapons
kept 75 model textures lossless, 43 of them 2048 px, ~700 MB of a 64-player client's VRAM (2026-12-11).
Keys are texture paths, values their resident KiB (mipmaps included). A large UI image that has
to stay lossless goes in the baseline (ci/efficiency/texture-memory.tsv). See effgate.py.
"""
import os
import struct
import sys
import effgate

MIN_SIDE = 2048
COMPRESSED_MODES = ("2", "4")
SKIP_PREFIXES = (".godot/", "screenshots/", "docs/", "branding/", "reports/")
PNG_CHANNELS = {0: 1, 2: 3, 3: 3, 4: 2, 6: 4}


def _png(fh, head):
    w, h = struct.unpack(">II", head[16:24])
    return w, h, PNG_CHANNELS.get(head[25], 4)


def _webp(fh):
    fh.seek(12)
    d = fh.read(30)
    if d[:4] == b"VP8X":
        return int.from_bytes(d[12:15], "little") + 1, int.from_bytes(d[15:18], "little") + 1, 4
    if d[:4] == b"VP8L":
        b = int.from_bytes(d[9:13], "little")
        return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1, 4
    if d[:4] == b"VP8 ":
        w, h = struct.unpack("<HH", d[14:18])
        return w & 0x3FFF, h & 0x3FFF, 3
    return None


def _jpeg(fh):
    fh.seek(2)
    while True:
        m = fh.read(4)
        if len(m) < 4 or m[0] != 0xFF:
            return None
        if m[1] in (0xC0, 0xC1, 0xC2):
            d = fh.read(6)
            h, w = struct.unpack(">HH", d[1:5])
            return w, h, d[5]
        fh.seek(struct.unpack(">H", m[2:4])[0] - 2, 1)


def image_size(path):
    """(width, height, channels) from a PNG, WebP or JPEG header, or None."""
    with open(path, "rb") as fh:
        head = fh.read(32)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return _png(fh, head)
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return _webp(fh)
        if head[:2] == b"\xff\xd8":
            return _jpeg(fh)
    return None


def import_params(path):
    out = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            k, sep, v = ln.partition("=")
            if sep:
                out[k.strip()] = v.strip()
    return out


def measure(root):
    cur = {}
    for imp in effgate.files_with(root, ".import", effgate.SKIP_DIRS - {"addons"}):
        if imp.startswith(SKIP_PREFIXES):
            continue
        p = import_params(os.path.join(root, imp))
        if p.get("importer") != '"texture"' or p.get("compress/mode", "0") in COMPRESSED_MODES:
            continue
        src = imp[: -len(".import")]
        try:
            size = image_size(os.path.join(root, src))
        except OSError:
            size = None
        if not size or max(size[0], size[1]) < MIN_SIDE:
            continue
        kib = size[0] * size[1] * max(size[2], 1) / 1024.0
        if p.get("mipmaps/generate") == "true":
            kib *= 4.0 / 3.0
        cur[src] = int(kib)
    return cur


def main():
    p = effgate.make_parser(__doc__.split("\n")[0], "ci/efficiency/texture-memory.tsv")
    a = p.parse_args()
    return effgate.run_gate(a, measure(a.dir), "texture-memory", "KiB")


if __name__ == "__main__":
    sys.exit(main())
