"""The "the hot path is Rust" ratchet run by check-gd-perf.py: new GDScript in tick/frame code fails.

It is on in every repository: a missing baseline allows nothing. There is no GDScript fallback or twin
for Rust code.

Tick code is a heuristic over the text, not a call graph:
  - every function not matched by `cold:` in a file the hot list names, and
  - in every other tracked script, the functions reachable by name from _process, _physics_process
    or a tick-like name (ROOT); cold names are not followed.
HUD scripts and examples/, tests/, tools/, qa/ are left out: they stay GDScript.

Count per function is its body lines that are not blank or comments, so a new function or a longer
one fails and a shorter one passes. Two ratchets, each with its own baseline:

  gd-hot-native.tsv  reachability inside one file; a function with any marker (below) is skipped.
  gd-hot-strict.tsv  what the first one misses: calls followed into other files (a name only one
                     file defines), functions whose marker does not qualify, and the entry points
                     gd_hot_entries.py finds (engine callbacks, Callables handed to Rust or a frame
                     signal, functions the call-graph trace saw Rust call every tick) whatever their
                     name: `cold:` does not excuse an entry point, nor do one-line bodies, property
                     accessors, lambdas or a HUD path.

A marker is a comment above the function (or on its `func` line), and it qualifies only as:
    # native-twin: GSSimClass.method   the body calls `method` and has no for/while loop
    # hot-script: hud|menu <why>       HUD or menu code
    # hot-script: rules|hook <why>     game rules or an override hook, with no for/while loop
A _process or _physics_process that stays only to call Rust is a native-twin whose comment also says
"WRITE IT IN RUST", and its body is nothing but guards and that call.
"""
import fnmatch
import re
import effgate
import gd_hot_entries

BASELINE = "ci/efficiency/gd-hot-native.tsv"
LABEL = "gd-native"
STRICT_BASELINE = "ci/efficiency/gd-hot-strict.tsv"
STRICT_LABEL = "gd-native-strict"
ROOT = re.compile(r"^(?:_process|_physics_process|_?(?:tick|step|simulate)(?:_\w+)?|\w+_(?:tick|step))$")
SKIP = re.compile(r"(?:^|/)(?:examples|tests?|tools|qa)/|(?:^|[/_])hud(?=[_./])")
MARKER = re.compile(r"#\s*(?:native-twin:\s*[\w.]*\w|hot-script:\s*\S+\s+\S+)")
NAME = re.compile(r"(?<![\w.])(?:self\.)?([A-Za-z_]\w*)")
HINT = ("gd-native: the hot path is Rust. Write it in gs-sim, with no GDScript fallback or twin. The function that "
        "calls into it is marked `# native-twin: GSSimClass.method` (it calls that method and has no loop). HUD, menu, "
        "game rule and override hook code is marked `# hot-script: hud|menu|rules|hook <why>`. Never raise or "
        "re-create a baseline.")
TWIN = re.compile(r"#\s*native-twin:\s*([\w.]*\w)")
REASON = re.compile(r"#\s*hot-script:\s*(hud|menu|rules|hook)\b[:,]?\s+\S+")
TICK_CALLBACK = re.compile(r"^\s*func\s+(?:_process|_physics_process)\b")
WARNING = re.compile(r"#.*\bWRITE IT IN RUST\b", re.I)
GUARD = re.compile(r"^(?:pass|super\b.*|return|(?:if|elif)\b.*:(?:\s*return)?|else:)$")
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
    funcs = effgate.functions(lines, whole=True)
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
                return not TICK_CALLBACK.match(lines[a]) or forwards(lines, a, body, method)
    return False


def forwards(lines, a, body, method):
    """Whether a tick callback warns readers off and does nothing but guards and the call of `method`."""
    code = [effgate.code_of(l).strip() for l in body]
    return (any(WARNING.search(l) for l in header(lines, a))
            and all(not c or GUARD.match(c) or method.search(c) for c in code))


def count(lines, a, body, inline):
    """Code lines of a body; with `inline`, one written on the `func` line counts as one."""
    n = sum(1 for l in body if effgate.code_of(l).strip() not in ("", "pass"))
    return n or int(inline and gd_hot_entries.inline_body(lines[a]) not in ("", "pass"))


def measure_strict(root, globs, cold, signature, counted):
    """{key: lines} for tick code measure() lets through: `counted` is its result."""
    trace, hot_slots = gd_hot_entries.traced(), gd_hot_entries.rust_slots()
    files, owner, bodies, entries, slots, todo = {}, {}, {}, set(), {}, []
    for rel in effgate.gd_files(root):
        lines = effgate.read_lines(root, rel)
        funcs = effgate.functions(lines, whole=True)
        units = funcs + gd_hot_entries.accessors(lines)
        if SKIP.search(rel):
            units = [u for u in units if (rel, u[0]) in trace]  # the rest of the file is left out
        else:
            found, filled, lambdas = gd_hot_entries.handed_over(lines, {n for n, _, _ in funcs})
            units += lambdas
            entries.update((rel, n) for n in found)
            entries.update((rel, n) for n, _, _ in funcs if gd_hot_entries.ENGINE.match(n))
            for slot, names in filled.items():
                slots.setdefault(slot, set()).update((rel, n) for n in names)
            hot = any(fnmatch.fnmatch(rel, g) for g in globs)
            todo.extend((rel, n) for n, _, _ in funcs if (hot or ROOT.match(n)) and not cold.match(n))
        entries.update((rel, n) for n, _, _ in units if (rel, n) in trace)
        files[rel] = (lines, units)
        for name, a, b in units:
            owner.setdefault(name, set()).add(rel)
            bodies.setdefault((rel, name), [gd_hot_entries.inline_body(lines[a])]).extend(
                effgate.code_of(l) for l in lines[a + 1:b + 1])
    for slot in hot_slots & set(slots):
        entries |= slots[slot]
    todo.extend(entries)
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
            for slot in gd_hot_entries.SLOT_USE.findall(code):
                entries |= slots.get(slot, set())
                todo.extend(slots.get(slot, ()))
    cur = {}
    for rel, (lines, units) in files.items():
        for name, a, b in units:
            if (rel, name) not in seen or "%s::%s::hot_gdscript" % (rel, name) in counted:
                continue
            body = lines[(signature(lines, a)[2] if name.isidentifier() else a) + 1:b + 1]
            n = 0 if qualified(lines, a, body) else count(lines, a, body, (rel, name) in entries)
            if n:
                k = "%s::%s::unported_gdscript" % (rel, name)
                cur[k] = cur.get(k, 0) + n
    return cur
