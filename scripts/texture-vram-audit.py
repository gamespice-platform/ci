#!/usr/bin/env python3
"""Texture VRAM audit and conversion: which imported textures sit uncompressed in memory, and what mode 2 would save.

    scripts/texture-vram-audit.py [--min-side N] [--skip REGEX] [--apply] [--top N] <repo-dir>...

Godot keeps a texture imported with compress/mode 0 (lossless) or 1 (lossy) as RGBA8/RGB8/L8 in memory; mode 2 (VRAM
compressed, BC1/BC3/BC5 on desktop) is 4 to 8 times smaller and uploads faster. This reports, per repo, textures by mode
with their resident MiB (size limit and mipmaps counted) and the MiB mode 2 would free, largest first. It does not look
at pixels: a texture that has to stay exact (UI, icons, pixel art, data maps) is excluded with --skip or stays out by the
--min-side cut. --apply rewrites the matching .import files to mode 2 (normal_map=1 for names with normal/nor_gl) in
the form Godot itself writes; the next import regenerates the .s3tc.ctex. Always render before and after.
It only sees .import files that are in the checkout: a pack whose content is fetched (content.lock.json) is converted in
its content source, not here. check-texture-memory.py is the CI gate for the 2048 px case; this is the one-off measure.
"""
import argparse
import importlib.util
import os
import re
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _here)
_spec = importlib.util.spec_from_file_location("ctm", os.path.join(_here, "check-texture-memory.py"))
ctm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ctm)

NORMAL = re.compile(r"normal|nor_gl", re.I)


def resident_mib(w, h, ch, params, mode2):
    lim = int(params.get("process/size_limit", "0") or 0)
    if lim and max(w, h) > lim:
        s = lim / max(w, h)
        w, h = int(w * s), int(h * s)
    mip = 4 / 3 if params.get("mipmaps/generate") == "true" else 1
    if mode2:
        return w * h * (0.5 if ch < 4 else 1) * mip / 2**20
    return w * h * (4 if ch in (2, 3, 4) else 1) * mip / 2**20


def scan(root, min_side, skip):
    rows = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in (".git", ".godot", "node_modules", "reports", "screenshots")]
        for f in fn:
            if not f.endswith(".import"):
                continue
            imp = os.path.join(dp, f)
            p = ctm.import_params(imp)
            if p.get("importer") != '"texture"':
                continue
            md = p.get("compress/mode", "0")
            src = imp[: -len(".import")]
            rel = os.path.relpath(src, root)
            try:
                sz = ctm.image_size(src)
            except OSError:
                sz = None
            if not sz or max(sz[0], sz[1]) < min_side or (skip and skip.search(rel)):
                continue
            now = resident_mib(*sz, p, md in ("2", "4"))
            rows.append((rel, imp, md, sz, now, now - resident_mib(*sz, p, True) if md in ("0", "1") else 0.0))
    return rows


def apply(imp):
    t = open(imp, encoding="utf-8").read()
    t = re.sub(r"^compress/mode=[01]$", "compress/mode=2", t, flags=re.M)
    if NORMAL.search(os.path.basename(imp)):
        t = t.replace("compress/normal_map=0", "compress/normal_map=1")
    t = re.sub(r'^path="(.*)\.ctex"', r'path.s3tc="\1.s3tc.ctex"', t, flags=re.M)
    t = t.replace('metadata={\n"vram_texture": false', 'metadata={\n"imported_formats": ["s3tc_bptc"],\n"vram_texture": true')
    t = re.sub(r'(dest_files=\[".*)\.ctex"\]', r'\1.s3tc.ctex"]', t)
    open(imp, "w", encoding="utf-8").write(t)


def main():
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("repos", nargs="+")
    a.add_argument("--min-side", type=int, default=512)
    a.add_argument("--skip", default=r"(^|/)(icons?|ui|branding)/")
    a.add_argument("--apply", action="store_true")
    a.add_argument("--top", type=int, default=10)
    a = a.parse_args()
    skip = re.compile(a.skip) if a.skip else None
    for root in a.repos:
        rows = scan(root, a.min_side, skip)
        by = {}
        for r in rows:
            e = by.setdefault(r[2], [0, 0.0, 0.0])
            e[0] += 1
            e[1] += r[4]
            e[2] += r[5]
        print(f"{root}: " + ", ".join(f"mode {m}: {n} textures {mib:.0f} MiB (frees {fr:.0f})" for m, (n, mib, fr) in sorted(by.items())))
        todo = sorted((r for r in rows if r[2] in ("0", "1")), key=lambda r: -r[5])
        for r in todo[: a.top]:
            print(f"  {r[5]:7.1f} MiB  mode {r[2]}  {r[3][0]}x{r[3][1]}  {r[0]}")
        if a.apply:
            for r in todo:
                apply(r[1])
            print(f"  applied to {len(todo)} .import files")


if __name__ == "__main__":
    main()
