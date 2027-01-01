"""Where hot script starts that no tick name shows: used by gd_hot_native.measure_strict.

Most ticks are Rust nodes now, and Rust calls back into script by name or through a Callable, so the
script it runs has no _process above it and often a cold-looking name (`_build_pose`, `_on_step`).
Three sources, each {name: why} or {(path, name): why}:

  engine callbacks  _process, _input, _gui_input, _draw, _integrate_forces, _process_modification ...
  handed over       a function (or lambda, or Callable(obj, "name")) connected to process_frame / physics_frame / frame_pre_draw /
                    frame_post_draw, passed to a GSSim object, or put in a `*_fn`, `*_cb` or `*_hook`
                    slot that gs-sim reads (data/rust-slots.txt) or that hot script calls
  traced            scripts/data/tick-functions.tsv: what the call-graph trace of every repository and
                    gs-sim found running per tick or frame, which one repository's text cannot show
                    (gen-tick-functions.py writes it). It is a list of what must be Rust, not a baseline:
                    a function on it fails until it is gone or its marker qualifies.
"""
import os
import re
import effgate

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DATA = os.path.join(HERE, "tick-functions.tsv")
SLOTS = os.path.join(HERE, "rust-slots.txt")
ENGINE = re.compile(r"^(?:_process|_physics_process|_input|_unhandled_input|_unhandled_key_input|_shortcut_input"
                    r"|_gui_input|_draw|_integrate_forces|_process_modification(?:_with_delta)?)$")
FRAME = r"(?:process_frame|physics_frame|frame_pre_draw|frame_post_draw)"
CONNECT = re.compile(r"\b%s\s*\.\s*connect\s*\(\s*$|\bconnect\w*\s*\(\s*&?[\"']%s[\"']\s*,\s*$" % (FRAME, FRAME))
NAMED = re.compile(r"\bCallable\s*\(\s*[\w.]+\s*,\s*&?[\"'](\w+)[\"']")
SLOT = re.compile(r"(\w+(?:_fn|_cb|_hook))\b[\"']?\s*\]?\s*(?::\s*Callable\s*)?(?::?=|:)\s*$")
SLOT_USE = re.compile(r"\b\w+(?:_fn|_cb|_hook)\b")
NATIVE_VAR = re.compile(r"\b(?:var|const)\s+(\w+)\s*(?::\s*GSSim\w+|:?=\s*GSSim\w+\.new\b|.*\bClassDB\.instantiate\(\s*&?[\"']GSSim)")
NATIVE_CALL = re.compile(r"(?:^|[^\w.])(?:self\.)?(\w+)\s*\.\s*\w+\s*\(")
VALUE = re.compile(r"(?<![\w.])(?:self\.)?([A-Za-z_]\w*)\b(?!\s*[(\w:=\[])(?!\.(?!bind\b|unbind\b))")
LAMBDA = re.compile(r"\bfunc\s*\w*\s*\(")
ACCESSOR = re.compile(r"^(\s*)(get|set)\b\s*(?:\([^)]*\))?\s*:")
MEMBER = re.compile(r"^(\s*)(?:@\w+(?:\([^)]*\))?\s+)*(?:static\s+)?var\s+(\w+)\b.*:\s*$")


def traced(path=DATA):
    """{(script path, function): why} from the trace list."""
    out = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                if ln.strip() and not ln.startswith("#"):
                    rel, name, why = ln.rstrip("\n").split("\t")
                    out[(rel, name)] = why
    return out


def rust_slots(path=SLOTS):
    """The names of the Callable slots gs-sim reads."""
    if not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8") as fh:
        return {ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")}


def strip_comment(raw):
    """The line without its comment; strings stay, unlike effgate.code_of."""
    quote = ""
    i = 0
    while i < len(raw):
        c = raw[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif c == "#":
            return raw[:i]
        i += 1
    return raw


def block_end(lines, i):
    """The last line of the block line i opens."""
    base, end = effgate.indent_of(lines[i]), i
    for j in range(i + 1, len(lines)):
        if lines[j].strip():
            if effgate.indent_of(lines[j]) <= base:
                break
            end = j
    return end


def handed_over(lines, names):
    """(entries, {slot: units}, [(label, first line, last line)] of the lambdas) this file hands over:
    an entry is always hot, a slot's units are once something hot calls the slot."""
    native = {m.group(1) for m in map(NATIVE_VAR.search, lines) if m}
    entries, slots, lambdas = set(), {}, []
    for i, raw in enumerate(lines):
        code = strip_comment(raw)
        takes = any(m.group(1) in native or m.group(1).startswith("GSSim") for m in NATIVE_CALL.finditer(code))
        found = [(m.start(), m.group(1)) for m in VALUE.finditer(code) if m.group(1) in names]
        found += [(m.start(), m.group(1)) for m in NAMED.finditer(code) if m.group(1) in names]
        found += [(m.start(), None) for m in LAMBDA.finditer(code) if not code.lstrip().startswith(("func", "static"))]
        for at, name in found:
            before = code[:at]
            slot = SLOT.search(before)
            frame = CONNECT.search(before)
            if before.count('"') % 2 or not (slot or frame or takes and re.search(r"[(,\[]\s*$", before)):
                continue
            if name is None:
                name = "%s=lambda" % (slot.group(1) if slot else "frame" if frame else "native")
                lambdas.append((name, i, block_end(lines, i)))
            if slot:
                slots.setdefault(slot.group(1), set()).add(name)
            else:
                entries.add(name)
    return entries, slots, lambdas


def accessors(lines):
    """[("@member.get", first, last)] for property accessors, which are not functions to effgate."""
    out = []
    member = None
    for i, raw in enumerate(lines):
        m = MEMBER.match(strip_comment(raw))
        if m:
            member = m.group(2), i, block_end(lines, i)
            continue
        m = ACCESSOR.match(raw)
        if m and member and i <= member[2]:
            out.append(("@%s.%s" % (member[0], m.group(2)), i, block_end(lines, i)))
    return out


def inline_body(line):
    """The code after the colon of a one-line `func f() -> T: body`, or an accessor or lambda; else ""."""
    code, depth = effgate.code_of(line), 0
    start = LAMBDA.search(code) or re.search(r"\b(?:get|set)\b", code)
    for i in range(start.end() - 1 if start else 0, len(code)):
        if code[i] in "([{":
            depth += 1
        elif code[i] in ")]}":
            depth -= 1
        elif code[i] == ":" and depth == 0 and start:
            return code[i + 1:].strip()
    return ""
