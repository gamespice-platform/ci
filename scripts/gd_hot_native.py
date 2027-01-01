"""The "the hot path is Rust" ratchet run by check-gd-perf.py: new GDScript in tick/frame code fails.

It is on in every repository: a missing baseline allows nothing. There is no GDScript fallback or twin
for Rust code.

Tick code is a heuristic over the text, not a call graph. It starts at
  - the functions gd_hot_entries.py finds (engine callbacks, Callables handed to Rust or a frame signal,
    functions the call-graph trace saw Rust call every tick),
  - _process, _physics_process and tick-like names (ROOT),
  - in the files the hot list names, the functions Rust calls by name (data/rust-calls.txt),
  - in any file, the overrides of hooks Rust asks a subclass for; an override of a traced function is traced,
and goes on by name to everything those reach. A function of a hot-listed file that none of this reaches
is not tick code. HUD scripts and examples/, tests/, tools/ are left out (traced functions excepted):
they stay GDScript.

Count per function is its body lines that are not blank or comments, so a new function or a longer
one fails and a shorter one passes. Two ratchets, each with its own baseline:

  gd-hot-native.tsv  reachability inside one file; a function with any marker (below) is skipped.
  gd-hot-strict.tsv  what the first one misses: calls followed into other files (a name only one
                     file defines), functions whose marker does not qualify, and the entry points
                     whatever their name: `cold:` does not excuse one, nor do one-line bodies,
                     property accessors, lambdas or a HUD path.

A marker is a comment above the function (or on its `func` line; for an accessor also above its `var`),
and it qualifies only as:
    # native-twin: GSSimClass.method   the body calls `method` and has no for/while loop
    # hot-script: hud|menu <why>       HUD or menu code
    # hot-script: rules|hook <why>     game rules or an override hook. With a for/while loop it must also
                                       say "WRITE IT IN RUST" and must not be a ROOT name, _draw, _integrate_forces,
                                       _process_modification or connected to a frame signal
A traced function is never excused by a hot-script marker: only a native-twin, or going away.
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
EVERY_FRAME = re.compile(r"^(?:_integrate_forces|_process_modification(?:_with_delta)?|_draw)$")
SKIP = re.compile(r"(?:^|/)(?:examples|tests?|tools)/|(?:^|[/_])hud(?=[_./])")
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


def reachable(lines, funcs, cold, seeds=None):
    """Names of the functions `seeds` (default: the tick roots) reach inside this file."""
    bodies = {}
    for name, a, b in funcs:
        bodies.setdefault(name, []).extend(effgate.code_of(l) for l in lines[a + 1:b + 1])
    seen = set()
    todo = [n for n in bodies if (ROOT.match(n) and not cold.match(n) if seeds is None else n in seeds)]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for code in bodies[n]:
            todo.extend(x for x in NAME.findall(code) if x in bodies and x not in seen and not cold.match(x))
    return seen


def listed(rel, lines, funcs, cold, trace, called, hot_slots):
    """(tick functions, entry points) of a hot-listed file: what the trace, Rust's calls by name, the engine
    and handed-over Callables start, and what that reaches here."""
    names = {n for n, _, _ in funcs}
    found, filled, _ = gd_hot_entries.handed_over(lines, names)
    for slot in hot_slots & set(filled):
        found |= filled[slot]
    found |= {n for n in names if gd_hot_entries.ENGINE.match(n) or (rel, n) in trace}
    seeds = found | {n for n in names if (ROOT.match(n) or n in called) and not cold.match(n)}
    return reachable(lines, funcs, cold, seeds), found


def perf_hot(rel, lines, cold, signature, over=(frozenset(), {})):
    """The functions of a hot-listed file the per-tick gd-perf kinds apply to: its tick functions less
    those a hot-script marker shows to be cold."""
    trace = {**gd_hot_entries.traced(), **over[1]}
    funcs = effgate.functions(lines, whole=True)
    called = gd_hot_entries.rust_calls() | {n for r, n in over[0] if r == rel}
    ticked = listed(rel, lines, funcs, cold, trace, called, gd_hot_entries.rust_slots())[0]
    framed = gd_hot_entries.framed(lines, {n for n, _, _ in funcs})
    for name, a, b in funcs:
        if name in ticked:
            body = lines[signature(lines, a)[2] + 1:b + 1]
            if cold_marker(header(lines, a), body, (rel, name) in trace, every_tick(name, framed)):
                ticked.discard(name)
    return ticked


def scan_file(rel, lines, cold, ticked, signature):
    funcs = effgate.functions(lines, whole=True)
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


def measure(root, globs, cold, signature, debt=()):
    """`debt` is the native baseline: a function of a hot-listed file that has an entry stays counted there
    though the trace no longer calls it tick code, or measure_strict would report recorded debt as new."""
    called, hot_slots = gd_hot_entries.rust_calls(), gd_hot_entries.rust_slots()
    hooked, over = gd_hot_entries.overrides(root)
    trace = {**gd_hot_entries.traced(), **over}
    cur = {}
    for rel in effgate.gd_files(root):
        if SKIP.search(rel):
            continue
        lines = effgate.read_lines(root, rel)
        funcs = effgate.functions(lines, whole=True)
        if any(fnmatch.fnmatch(rel, g) for g in globs):
            ticked = listed(rel, lines, funcs, cold, trace, called, hot_slots)[0]
            ticked |= {n for n, _, _ in funcs if not cold.match(n) and "%s::%s::hot_gdscript" % (rel, n) in debt}
        else:
            # Overrides start tick code whatever file they are in.
            own = {n for r, n in [*over, *hooked] if r == rel and not cold.match(n)}
            ticked = reachable(lines, funcs, cold, own | {n for n, _, _ in funcs if ROOT.match(n) and not cold.match(n)})
        cur.update(scan_file(rel, lines, cold, ticked, signature))
    return cur


def header(lines, a):
    """The `func` line and the comment/annotation block above it."""
    out = [lines[a]]
    i = a - 1
    while i >= 0 and lines[i].lstrip().startswith(("#", "@")):
        out.append(lines[i])
        i -= 1
    return out


def head_of(lines, name, a):
    """header(), and for an accessor also the block above its property's `var`."""
    out = header(lines, a)
    if name.startswith("@"):
        for i in range(a - 1, -1, -1):
            m = gd_hot_entries.MEMBER.match(gd_hot_entries.strip_comment(lines[i]))
            if m:
                return out + header(lines, i)
    return out


def every_tick(name, framed):
    """Whether the name or a frame signal alone says the function runs every tick or frame."""
    return bool(ROOT.match(name) or EVERY_FRAME.match(name)) or name in framed


def cold_marker(head, body, traced, ticks):
    """Whether a hot-script marker shows the function to be cold. Never for a traced one; one with a loop
    needs the "WRITE IT IN RUST" sentence and may not be one every_tick() names, unless hud|menu."""
    if traced:
        return False
    loops = any(LOOP.match(l) for l in body)
    warned = any(WARNING.search(l) for l in head)
    for raw in head:
        m = REASON.search(raw)
        if m and (m.group(1) in ("hud", "menu") or not loops or warned and not ticks):
            return True
    return False


def qualified(lines, a, body, head, traced, ticks):
    """Whether the function's marker is one the strict ratchet accepts."""
    if cold_marker(head, body, traced, ticks):
        return True
    if any(LOOP.match(l) for l in body):
        return False
    for raw in head:
        m = TWIN.search(raw)
        if m:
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
    called, hot_slots = gd_hot_entries.rust_calls(), gd_hot_entries.rust_slots()
    hooked, over = gd_hot_entries.overrides(root)
    trace = {**gd_hot_entries.traced(), **over}
    files, owner, bodies, entries, slots, todo = {}, {}, {}, set(), {}, []
    frames = {}
    for rel in effgate.gd_files(root):
        lines = effgate.read_lines(root, rel)
        funcs = effgate.functions(lines, whole=True)
        units = funcs + gd_hot_entries.accessors(lines)
        if SKIP.search(rel):
            units = [u for u in units if (rel, u[0]) in trace]  # the rest of the file is left out
        else:
            found, filled, lambdas = gd_hot_entries.handed_over(lines, {n for n, _, _ in funcs})
            frames[rel] = gd_hot_entries.framed(lines, {n for n, _, _ in funcs})
            units += lambdas
            entries.update((rel, n) for n in found)
            entries.update((rel, n) for n, _, _ in funcs if gd_hot_entries.ENGINE.match(n))
            for slot, names in filled.items():
                slots.setdefault(slot, set()).update((rel, n) for n in names)
            hot = any(fnmatch.fnmatch(rel, g) for g in globs)
            todo.extend((rel, n) for n, _, _ in funcs
                        if (ROOT.match(n) or hot and n in called or (rel, n) in hooked) and not cold.match(n))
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
            key = (rel, name)
            ok = qualified(lines, a, body, head_of(lines, name, a), key in trace,
                           every_tick(name, frames.get(rel, ())))
            n = 0 if ok else count(lines, a, body, key in entries)
            if n:
                k = "%s::%s::unported_gdscript" % (rel, name)
                cur[k] = cur.get(k, 0) + n
    return cur
