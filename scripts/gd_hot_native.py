"""The "the hot path is Rust" ratchet run by check-gd-perf.py: new GDScript in tick/frame code fails.

Tick code is a heuristic over the text, not a call graph:
  - every function not matched by `cold:` in a file the hot list names, and
  - in every other tracked script, the functions reachable by name, inside the same file, from
    _process, _physics_process or a tick-like name (ROOT); cold names are not followed.
HUD scripts and examples/, tests/, tools/ are left out: they stay GDScript.

Count per function (key `path::func::hot_gdscript`) is its body lines that are not blank or
comments, so a new function or a longer one fails and a shorter one passes. A function is exempt
when the comment block above it (or its `func` line) says where the Rust is or why there is none:
    # native-twin: GSSimClass.method
    # hot-script: <reason, two words or more>
"""
import fnmatch
import re
import effgate

BASELINE = "ci/efficiency/gd-hot-native.tsv"
LABEL = "gd-native"
ROOT = re.compile(r"^(?:_process|_physics_process|_?(?:tick|step|simulate)(?:_\w+)?|\w+_(?:tick|step))$")
SKIP = re.compile(r"(?:^|/)(?:examples|tests?|tools)/|(?:^|[/_])hud(?=[_./])")
MARKER = re.compile(r"#\s*(?:native-twin:\s*[\w.]*\w|hot-script:\s*\S+\s+\S+)")
NAME = re.compile(r"(?<![\w.])(?:self\.)?([A-Za-z_]\w*)")
HINT = ("gd-native: the hot path is Rust. Write it in gs-sim, with no GDScript fallback or twin; mark the function "
        "that calls into it `# native-twin: GSSimClass.method`, or say why not: `# hot-script: <reason>` (comment above the func).")


def marked(lines, a):
    if MARKER.search(lines[a]):
        return True
    i = a - 1
    while i >= 0 and lines[i].lstrip().startswith(("#", "@")):
        if MARKER.search(lines[i]):
            return True
        i -= 1
    return False


def reachable(lines, funcs, cold):
    """Names of the functions a tick root in this file reaches."""
    bodies = {}
    for name, a, b in funcs:
        bodies.setdefault(name, []).extend(effgate.code_of(l) for l in lines[a + 1:b + 1])
    seen = set()
    todo = [n for n in bodies if ROOT.match(n) and not cold.match(n)]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for code in bodies[n]:
            todo.extend(x for x in NAME.findall(code) if x in bodies and x not in seen and not cold.match(x))
    return seen


def scan_file(rel, lines, cold, hot, signature):
    funcs = effgate.functions(lines)
    ticked = {n for n, _, _ in funcs if not cold.match(n)} if hot else reachable(lines, funcs, cold)
    cur = {}
    for name, a, b in funcs:
        if name not in ticked or marked(lines, a):
            continue
        body = lines[signature(lines, a)[2] + 1:b + 1]
        n = sum(1 for l in body if effgate.code_of(l).strip() not in ("", "pass"))
        if n:
            k = "%s::%s::hot_gdscript" % (rel, name)
            cur[k] = cur.get(k, 0) + n
    return cur


def measure(root, globs, cold, signature):
    cur = {}
    for rel in effgate.gd_files(root):
        if SKIP.search(rel):
            continue
        hot = any(fnmatch.fnmatch(rel, g) for g in globs)
        cur.update(scan_file(rel, effgate.read_lines(root, rel), cold, hot, signature))
    return cur
