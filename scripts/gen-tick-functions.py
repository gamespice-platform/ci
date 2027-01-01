"""Write scripts/data/tick-functions.tsv and rust-slots.txt from a call-graph trace and gs-sim.

    python3 scripts/gen-tick-functions.py <trace.tsv> <gs-sim dir>

The trace is a TSV with the header columns category, kind, repo, file, function (others are ignored).
Category `a` runs every tick or frame (kind tick) or is a job spread over frames (kind background);
only those are written. Regenerate after every trace, so functions that left the tick drop out.
The slots are the `*_fn`, `*_cb` and `*_hook` names in gs-sim's Rust strings.
"""
import csv
import os
import re
import sys
import gd_hot_entries


def main():
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    rows = {}
    with open(sys.argv[1], encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
            if r["category"] == "a":
                rows[(r["file"], r["function"])] = r["kind"]
    with open(gd_hot_entries.DATA, "w", encoding="utf-8") as fh:
        fh.write("# GDScript the call-graph trace found running per tick or frame: path, function, kind.\n"
                 "# Each one fails check-gd-perf.py until it is gone or its marker qualifies. Not a baseline.\n"
                 "# Written by gen-tick-functions.py.\n")
        for (rel, name), why in sorted(rows.items()):
            fh.write("%s\t%s\t%s\n" % (rel, name, why))
    slots = set()
    for d, dirs, files in os.walk(os.path.join(sys.argv[2], "rust", "crates")):
        dirs[:] = [x for x in dirs if x not in ("target", "vendor", "tests")]
        for f in files:
            if f.endswith(".rs"):
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    slots.update(re.findall(r'"(\w+_(?:fn|cb|hook))"', fh.read()))
    with open(gd_hot_entries.SLOTS, "w", encoding="utf-8") as fh:
        fh.write("# Callable slots gs-sim reads. Written by gen-tick-functions.py.\n")
        fh.writelines(s + "\n" for s in sorted(slots))
    print("wrote %d functions, %d slots" % (len(rows), len(slots)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
