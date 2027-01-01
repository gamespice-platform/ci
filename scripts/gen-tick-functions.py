"""Write scripts/data/tick-functions.tsv, the rust-*.txt lists from a call-graph trace and gs-sim.

    python3 scripts/gen-tick-functions.py <trace.tsv> <gs-sim dir> [repos dir, default the parent of gs-sim]

The trace is the tick-trace.tsv of trace-tick.py: a TSV with the header columns category, kind, repo, file, function (others are ignored).
Category `a` runs every tick or frame (kind tick) or is a job spread over frames (kind background);
only those are written. Regenerate after every trace, so functions that left the tick drop out.
An empty list is the goal: no traced script is left in the tick.
The slots are the `*_fn`, `*_cb` and `*_hook` names in gs-sim's Rust strings.
The calls are the names gs-sim calls script by: string literals passed to `call` and friends, and names it
caches (the identifiers given to a macro that `stringify!`s them, `StringName::from("x")`, `"x".into()`,
`&str` constants). A name built at run time (`format!`, joined strings, data) is not seen.
The hooks are the (script, method) pairs of `Stock::new` and `Stock::inner`: Rust runs its own code unless a subclass
overrides one. The hook classes map each addon class to the hooked or traced scripts it is or extends,
so that the gate can tell an override in a repository that does not track the addon.
"""
import csv
import os
import re
import sys
import effgate
import gd_hot_entries

CALL = re.compile(r'(\w+)!?\s*\(\s*(?:[^()"]*?,\s*)?&?c?"([A-Za-z_]\w*)"')
CALLERS = ("ask", "tell", "hook", "invoke", "send", "run", "own_call", "script", "from_object_method")


def sources(gs_sim):
    """The text of every Rust source of gs-sim outside target/, vendor/ and tests/, comment lines left out."""
    for d, dirs, files in os.walk(os.path.join(gs_sim, "rust", "crates")):
        dirs[:] = [x for x in dirs if x not in ("target", "vendor", "tests")]
        for f in files:
            if f.endswith(".rs"):
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    yield "".join(ln for ln in fh if not ln.lstrip().startswith("//"))


MACRO = re.compile(r"\bmacro_rules!\s*(\w+)\s*(?=[({\[])")
CACHED = re.compile(r'StringName::from\(\s*c?"([A-Za-z_]\w*)"|(?<![\w\\])"([A-Za-z_]\w*)"\s*\.into\(\)')
CONSTANT = re.compile(r"\b(?:const|static)\s+\w+\s*:[^=;]*\bstr\b[^=;]*=([^;]*);")
STOCK = re.compile(r"\bStock::(?:new\(\s*([^,()]+?)|inner\(\s*\"[^\"]*?(\w+\.gd)\"\s*,\s*\"\w+\")\s*,\s*(&\[[^\]]*\]|(?:\w+::)*[A-Z_0-9]+\b)")
LIST = re.compile(r"\b(?:const|static)\s+([A-Z_0-9]+)\s*:[^=;]*\bstr\b[^=;]*=([^;]*);")
LITERAL = re.compile(r'"([A-Za-z_]\w*)"')


def group(text, i):
    """The text inside the bracket that opens at text[i]."""
    depth = 0
    for j in range(i, len(text)):
        if text[j] in "({[":
            depth += 1
        elif text[j] in ")}]":
            depth -= 1
            if not depth:
                return text[i + 1:j]
    return text[i + 1:]


def cached_names(texts):
    """The names gs-sim keeps to call script by later."""
    macros = {m.group(1) for t in texts for m in MACRO.finditer(t) if "stringify!" in group(t, m.end())}
    invoke = re.compile(r"\b(?:%s)!\s*(?=[({\[])" % "|".join(sorted(macros))) if macros else None
    names = set()
    for t in texts:
        for m in invoke.finditer(t) if invoke else ():
            body = re.sub(r'//.*|"[^"\n]*"', "", group(t, m.end()))
            names.update(re.findall(r"(?<![$\w])(?:r#)?([a-z_]\w*)", body))
            names.update(LITERAL.findall(group(t, m.end())))
        names.update(a or b for a, b in CACHED.findall(t))
        for m in CONSTANT.finditer(t):
            names.update(LITERAL.findall(m.group(1)))
    return names


def hook_pairs(texts):
    """{(script file, method)} of the Stock lists. A macro's `$file` stands for every .gd literal of its file,
    a list held in a constant for that constant (the file's own one, else every one of that name)."""
    anywhere = {}
    for t in texts:
        for name, body in LIST.findall(t):
            anywhere.setdefault(name, set()).update(LITERAL.findall(body))
    pairs = set()
    for t in texts:
        own = {name: LITERAL.findall(body) for name, body in LIST.findall(t)}
        for m in STOCK.finditer(t):
            arg = m.group(1) or '"%s"' % m.group(2)
            scripts = re.findall(r'"(\w+\.gd)"', arg if arg.startswith('"') else t)
            listed = m.group(3)
            name = listed.split("::")[-1]
            hooks = LITERAL.findall(listed) if listed.startswith("&") else own.get(name, anywhere.get(name, ()))
            pairs.update((s, h) for s in scripts for h in hooks)
    return pairs


def addon_classes(repos, wanted):
    """{class name or script file: the `wanted` script files it is or extends}, over the addon repositories."""
    scripts, named = {}, {}
    for repo in sorted(os.listdir(repos)):
        root = os.path.join(repos, repo)
        if repo.startswith(("game-", "mg-")) or not os.path.exists(os.path.join(root, ".git")):
            continue
        for rel in effgate.gd_files(root):
            if rel.startswith("addons/"):
                name, base = gd_hot_entries.declares(effgate.read_lines(root, rel))
                scripts[os.path.basename(rel)] = name, base
                if name:
                    named[name] = os.path.basename(rel)
    out = {}
    for script, (name, base) in scripts.items():
        chain, at = [], script
        while at and at not in chain:
            chain.append(at)
            base = scripts.get(at, (None, None))[1]
            at = os.path.basename(base) if base and base.endswith(".gd") else named.get(base)
        hit = sorted(set(chain) & wanted)
        if hit:
            for key in filter(None, (script, name)):
                out[key] = sorted(set(out.get(key, [])) | set(hit))
    return out


def write_hooks(gs_sim, repos, trace):
    pairs = hook_pairs(list(sources(gs_sim)))
    classes = addon_classes(repos, {s for s, _ in pairs} | {os.path.basename(rel) for rel, _ in trace})
    with open(gd_hot_entries.HOOKS, "w", encoding="utf-8") as fh:
        fh.write("# Script hooks gs-sim asks a subclass's override of. Written by gen-tick-functions.py.\n")
        fh.writelines("%s\t%s\n" % p for p in sorted(pairs))
    with open(gd_hot_entries.CLASSES, "w", encoding="utf-8") as fh:
        fh.write("# Addon classes and the hooked or traced scripts each is or extends. Written by gen-tick-functions.py.\n")
        fh.writelines("%s\t%s\n" % (k, " ".join(v)) for k, v in sorted(classes.items()))
    return len(pairs), len(classes)


def write_calls(gs_sim):
    texts = list(sources(gs_sim))
    names = cached_names(texts) | {hook for _, hook in hook_pairs(texts)}
    for text in texts:
        names.update(name for callee, name in CALL.findall(text) if "call" in callee or callee in CALLERS)
    with open(gd_hot_entries.CALLS, "w", encoding="utf-8") as fh:
        fh.write("# Names gs-sim calls script by. Written by gen-tick-functions.py.\n")
        fh.writelines(s + "\n" for s in sorted(names))
    return len(names)


def main():
    if len(sys.argv) not in (3, 4):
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
    for text in sources(sys.argv[2]):
        slots.update(re.findall(r'"(\w+_(?:fn|cb|hook))"', text))
    with open(gd_hot_entries.SLOTS, "w", encoding="utf-8") as fh:
        fh.write("# Callable slots gs-sim reads. Written by gen-tick-functions.py.\n")
        fh.writelines(s + "\n" for s in sorted(slots))
    repos = sys.argv[3] if len(sys.argv) == 4 else os.path.dirname(os.path.abspath(sys.argv[2]))
    hooks, classes = write_hooks(sys.argv[2], repos, rows)
    print("wrote %d functions, %d slots, %d calls, %d hooks, %d classes"
          % (len(rows), len(slots), write_calls(sys.argv[2]), hooks, classes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
