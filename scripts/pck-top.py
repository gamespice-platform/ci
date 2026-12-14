#!/usr/bin/env python3
"""The largest paths inside a Godot 4 .pck, for the native size gate.

    scripts/pck-top.py <file.pck> [--project DIR] [--top 10] [--forbid PREFIX ...]

Reads the pck directory (format 2 and 3: header, directory at dir_offset). An imported texture
or sound is stored as .godot/imported/<name>-<md5>.ctex; with --project, each is named by the
source file whose .import points at it (and so by its folder), so the report says
"worlds_dm/caen-b07/textures/x.png" and not a hash. Prints the top files and the top
two-level folders, in MiB. Exit 2 when the file is not a pck.

--forbid PREFIX (repeatable) turns it into a gate: any file at or under PREFIX/ (res:// paths,
imports counted under their source) is listed with its size, and the exit code is 3. The native
build uses it to prove no CDN map pack is inside the pck.
"""
import argparse
import collections
import os
import re
import struct
import sys


def entries(path):
    with open(path, "rb") as f:
        head = f.read(64)
        if head[:4] != b"GDPC":
            raise ValueError("not a pck (no GDPC magic)")
        fmt = struct.unpack("<I", head[4:8])[0]
        if fmt < 2:
            raise ValueError("pck format %d is older than the one this reads" % fmt)
        dir_off = struct.unpack("<Q", head[32:40])[0]
        f.seek(dir_off)
        n = struct.unpack("<I", f.read(4))[0]
        for _ in range(n):
            length = struct.unpack("<I", f.read(4))[0]
            name = f.read(length).rstrip(b"\0").decode("utf-8", "replace")
            _off, size = struct.unpack("<QQ", f.read(16))
            f.read(16 + 4)  # md5, flags
            yield name.replace("res://", ""), size


def import_sources(project):
    """{imported path: source path} from every .import under the project (links followed)."""
    out = {}
    pat = re.compile(r'^(?:path|path\.[a-z0-9_]+)="res://(.*)"')
    for root, dirs, files in os.walk(project, followlinks=True):
        dirs[:] = [d for d in dirs if d != ".godot"]
        for fn in files:
            if not fn.endswith(".import"):
                continue
            full = os.path.join(root, fn)
            src = os.path.relpath(full, project)[: -len(".import")]
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        m = pat.match(line.strip())
                        if m:
                            out[m.group(1)] = src
            except OSError:
                pass
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pck")
    ap.add_argument("--project")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--forbid", action="append", default=[], metavar="PREFIX")
    a = ap.parse_args()
    try:
        ents = list(entries(a.pck))
    except (ValueError, OSError, struct.error) as e:
        print("pck-top: %s: %s" % (a.pck, e), file=sys.stderr)
        return 2
    src = import_sources(a.project) if a.project else {}
    files, folders = collections.Counter(), collections.Counter()
    forbid = [p.strip("/") + "/" for p in a.forbid if p.strip("/")]
    hits = collections.Counter()
    for name, size in ents:
        if name.startswith(".godot/imported/"):
            name = src.get(name, name)
        for pre in forbid:
            if name.startswith(pre):
                hits[pre.rstrip("/")] += size
        files[name] += size
        folders["/".join(name.split("/")[:2])] += size
    total = sum(files.values())
    print("pck holds %d files, %.0f MiB" % (len(ents), total / 1048576))
    print("largest %d paths:" % a.top)
    for name, size in files.most_common(a.top):
        print("  %7.1f MiB  %s" % (size / 1048576, name))
    print("largest %d folders (two levels, imports counted under their source):" % a.top)
    for name, size in folders.most_common(a.top):
        print("  %7.1f MiB  %s/" % (size / 1048576, name))
    if hits:
        for pre, size in sorted(hits.items()):
            print("FORBIDDEN %s/ is in the pck (%.1f MiB)" % (pre, size / 1048576), file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
