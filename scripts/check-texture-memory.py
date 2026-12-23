#!/usr/bin/env python3
"""Asset budget: large textures imported uncompressed, and models over the triangle or surface budget.

    scripts/check-texture-memory.py [--update|--init] [--baseline F] [--top N] <project-dir>

The fleet's project.godot sets importer_defaults texture detect_3d/compress_to = 0, so the editor
never moves a material texture to VRAM compression by itself: unless its .import says
compress/mode=2 (VRAM compressed) or 4 (Basis Universal), a texture stays RGBA8/RGB8/L8 in memory,
4 to 8 times its compressed size (VRAM on a client, RAM headless). 2026-11-30: mg-look-at-me's
4096 px witch set held ~175 MB this way and perf-smoke mem_mb went 537 -> 697 MB.
Addon imports (addons/*/, tracked in the addon repos and in games that vendor one) count too: fc-weapons
kept 75 model textures lossless, 43 of them 2048 px, ~700 MB of a 64-player client's VRAM (2026-12-11).
Keys are texture paths, values their resident KiB (mipmaps included). A large UI image that has
to stay lossless goes in the baseline (ci/efficiency/texture-memory.tsv).

Fetched files (2026-12-23: zz-modern-weapons shipped 1,194 of 1,213 MB uncompressed and passed). A repository
with a source.lock.json downloads git-ignored content and Godot writes its .import with the importer defaults,
so there (1) project.godot [importer_defaults] texture must set compress/mode 2 or 4 and mipmaps/generate true,
checked without the files and never baselined, and (2) every .import on disk that git does not track is
read too, from FETCHED_MIN_SIDE up (a stale lossless .import survives a defaults change).

Models (tracked .glb): at most MAX_TRIS triangles and MAX_SURFACES surfaces (primitives summed over
the mesh nodes, one draw call each). Set 2026-12-23 from the Fatal Contact and Zombie Zone spread:
triangles p90 52k and max 59.5k (fc-weapons guns), surfaces p50 1 to 5, with grenades and sights of
28 to 61 one-part nodes as the outliers. Untracked (fetched) models are not seen. Keys are
tris:<path> and surfaces:<path>; their baseline is ci/efficiency/model-budget.tsv. See effgate.py.
"""
import json
import os
import struct
import sys
import effgate

MIN_SIDE = 2048
FETCHED_MIN_SIDE = 512
MAX_TRIS = 60000
MAX_SURFACES = 24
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


def untracked_imports(root, tracked):
    """.import files on disk that git does not track (fetched content). Linked directories are not followed."""
    skip = effgate.SKIP_DIRS - {"addons"}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in skip and not x.startswith(".")]
        for f in files:
            rel = os.path.relpath(os.path.join(d, f), root)
            if f.endswith(".import") and rel not in tracked:
                yield rel


def defaults_problem(root):
    """Why a fetching repository's texture importer defaults would ship uncompressed textures, or None."""
    project = os.path.join(root, "project.godot")
    if not (os.path.isfile(os.path.join(root, "source.lock.json")) and os.path.isfile(project)):
        return None
    with open(project, encoding="utf-8", errors="replace") as fh:
        section = fh.read().partition("[importer_defaults]")[2]
    block = section.partition("texture={")[2].partition("}")[0]
    d = {k.strip(' "'): v.strip(" ,") for k, _, v in (ln.partition(":") for ln in block.splitlines()) if v}
    if d.get("compress/mode") in COMPRESSED_MODES and d.get("mipmaps/generate") == "true":
        return None
    return ("project.godot [importer_defaults] texture needs \"compress/mode\": 2 (or 4) and "
            "\"mipmaps/generate\": true, or fetched textures ship uncompressed")


def measure(root):
    cur = {}
    tracked = set(effgate.files_with(root, ".import", effgate.SKIP_DIRS - {"addons"}))
    found = [(imp, MIN_SIDE) for imp in sorted(tracked)]
    if os.path.isfile(os.path.join(root, "source.lock.json")):
        found += [(imp, FETCHED_MIN_SIDE) for imp in untracked_imports(root, tracked)
                  if not imp.startswith(("tests/", "examples/"))]
    for imp, min_side in found:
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
        if not size or max(size[0], size[1]) < min_side:
            continue
        kib = size[0] * size[1] * max(size[2], 1) / 1024.0
        if p.get("mipmaps/generate") == "true":
            kib *= 4.0 / 3.0
        cur[src] = int(kib)
    return cur


def glb_cost(path):
    """(triangles, surfaces) a .glb draws, or None when it is not a binary glTF (an LFS pointer)."""
    with open(path, "rb") as fh:
        head = fh.read(20)
        if len(head) < 20 or head[:4] != b"glTF" or head[16:20] != b"JSON":
            return None
        doc = json.loads(fh.read(struct.unpack("<I", head[12:16])[0]))
    acc = doc.get("accessors", [])
    tris = surfaces = 0
    for node in doc.get("nodes", []):
        if "mesh" not in node:
            continue
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            surfaces += 1
            mode = prim.get("mode", 4)
            n = acc[prim["indices"] if "indices" in prim else prim["attributes"]["POSITION"]]["count"]
            tris += n // 3 if mode == 4 else max(n - 2, 0) if mode in (5, 6) else 0
    return tris, surfaces


def measure_models(root):
    """({key: count} over budget, number of models read)."""
    cur, seen = {}, 0
    for rel in effgate.files_with(root, ".glb", effgate.SKIP_DIRS - {"addons"}):
        if rel.startswith(SKIP_PREFIXES + ("examples/", "tests/")):
            continue
        cost = glb_cost(os.path.join(root, rel))
        if cost is None:
            continue
        seen += 1
        if cost[0] > MAX_TRIS:
            cur["tris:" + rel] = cost[0]
        if cost[1] > MAX_SURFACES:
            cur["surfaces:" + rel] = cost[1]
    return cur, seen


def main():
    p = effgate.make_parser(__doc__.split("\n")[0], "ci/efficiency/texture-memory.tsv")
    a = p.parse_args()
    custom = a.baseline
    rc = effgate.run_gate(a, measure(a.dir), "texture-memory", "KiB")
    problem = defaults_problem(a.dir)
    if problem:
        print("FAIL texture-memory: " + problem, file=sys.stderr)
        rc = 1
    models, seen = measure_models(a.dir)
    a._default = "ci/efficiency/model-budget.tsv"
    a.baseline = custom + ".models" if custom else None
    # A repository with no models and no model baseline gets no second file from --init.
    if seen or os.path.isfile(a.baseline or os.path.join(a.dir, a._default)):
        rc = max(rc, effgate.run_gate(a, models, "model-budget", "triangles/surfaces"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
