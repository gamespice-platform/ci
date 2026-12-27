"""The "the hot path is Rust" ratchet run by check-gd-perf.py: new GDScript in tick/frame code fails.

It is on in every repository: a missing baseline allows nothing. There is no GDScript fallback or twin
for Rust code.

Tick code is a heuristic over the text, not a call graph:
  - every function not matched by `cold:` in a file the hot list names, and
  - in every other tracked script, the functions reachable by name from _process, _physics_process
    or a tick-like name (ROOT); cold names are not followed.
HUD scripts and examples/, tests/, tools/ are left out: they stay GDScript.

Count per function is its body lines that are not blank or comments, so a new function or a longer
one fails and a shorter one passes. Two ratchets, each with its own baseline:

  gd-hot-native.tsv  reachability inside one file; a function with any marker (below) is skipped.
  gd-hot-strict.tsv  what the first one misses: calls followed into other files (a name only one
                     file defines), and functions whose marker does not qualify.

A marker is a comment above the function (or on its `func` line), and it qualifies only as:
    # native-twin: GSSimClass.method   the body calls `method` and has no for/while loop
    # hot-script: hud|menu <why>       HUD or menu code
    # hot-script: rules|hook <why>     game rules or an override hook, with no for/while loop
"""
import fnmatch
import re
import effgate

BASELINE = "ci/efficiency/gd-hot-native.tsv"
LABEL = "gd-native"
STRICT_BASELINE = "ci/efficiency/gd-hot-strict.tsv"
STRICT_LABEL = "gd-native-strict"
ROOT = re.compile(r"^(?:_process|_physics_process|_?(?:tick|step|simulate)(?:_\w+)?|\w+_(?:tick|step))$")
SKIP = re.compile(r"(?:^|/)(?:examples|tests?|tools)/|(?:^|[/_])hud(?=[_./])")
MARKER = re.compile(r"#\s*(?:native-twin:\s*[\w.]*\w|hot-script:\s*\S+\s+\S+)")
NAME = re.compile(r"(?<![\w.])(?:self\.)?([A-Za-z_]\w*)")
HINT = ("gd-native: the hot path is Rust. Write it in gs-sim, with no GDScript fallback or twin. The function that "
        "calls into it is marked `# native-twin: GSSimClass.method` (it calls that method and has no loop). HUD, menu, "
        "game rule and override hook code is marked `# hot-script: hud|menu|rules|hook <why>`. Never raise or "
        "re-create a baseline.")
TWIN = re.compile(r"#\s*native-twin:\s*([\w.]*\w)")
REASON = re.compile(r"#\s*hot-script:\s*(hud|menu|rules|hook)\b[:,]?\s+\S+")
LOOP = re.compile(r"^\s*(?:for|while)\b")
DOTTED = re.compile(r"\.([A-Za-z_]\w*)\s*\(")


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


def header(lines, a):
    """The `func` line and the comment/annotation block above it."""
    out = [lines[a]]
    i = a - 1
    while i >= 0 and lines[i].lstrip().startswith(("#", "@")):
        out.append(lines[i])
        i -= 1
    return out


def qualified(lines, a, body):
    """Whether the function's marker is one the strict ratchet accepts."""
    loops = any(LOOP.match(l) for l in body)
    for raw in header(lines, a):
        m = REASON.search(raw)
        if m and (m.group(1) in ("hud", "menu") or not loops):
            return True
        m = TWIN.search(raw)
        if m and not loops:
            method = re.compile(r"\b%s\b" % re.escape(m.group(1).split(".")[-1]))
            if any(method.search(l.split("#", 1)[0]) for l in body):
                return True
    return False


def measure_strict(root, globs, cold, signature, counted):
    """{key: lines} for tick code measure() lets through: `counted` is its result."""
    files = {}
    for rel in effgate.gd_files(root):
        if not SKIP.search(rel):
            lines = effgate.read_lines(root, rel)
            files[rel] = (lines, effgate.functions(lines))
    owner = {}
    for rel, (lines, funcs) in files.items():
        for name, _, _ in funcs:
            owner.setdefault(name, set()).add(rel)
    bodies = {}
    for rel, (lines, funcs) in files.items():
        for name, a, b in funcs:
            bodies.setdefault((rel, name), []).extend(effgate.code_of(l) for l in lines[a + 1:b + 1])
    todo = []
    for rel, (lines, funcs) in files.items():
        hot = any(fnmatch.fnmatch(rel, g) for g in globs)
        todo.extend((rel, n) for n, _, _ in funcs if (hot or ROOT.match(n)) and not cold.match(n))
    seen = set()
    while todo:
        key = todo.pop()
        if key in seen:
            continue
        seen.add(key)
        rel = key[0]
        for code in bodies[key]:
            for n in NAME.findall(code):
                if (rel, n) in bodies and not cold.match(n):
                    todo.append((rel, n))
            for n in NAME.findall(code) + DOTTED.findall(code):
                if len(owner.get(n, ())) == 1 and not cold.match(n):
                    todo.append((next(iter(owner[n])), n))
    cur = {}
    for rel, (lines, funcs) in files.items():
        for name, a, b in funcs:
            if (rel, name) not in seen or "%s::%s::hot_gdscript" % (rel, name) in counted:
                continue
            body = lines[signature(lines, a)[2] + 1:b + 1]
            if qualified(lines, a, body):
                continue
            n = sum(1 for l in body if effgate.code_of(l).strip() not in ("", "pass"))
            if n:
                k = "%s::%s::unported_gdscript" % (rel, name)
                cur[k] = cur.get(k, 0) + n
    return cur
